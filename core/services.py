import hashlib
import json
import logging
import re
import secrets
from datetime import timedelta

from django.conf import settings
from django.core import signing
from django.core.mail import send_mail
from django.urls import reverse
from django.utils import timezone

from .models import Complaint, EmailLog, EmailOTP

logger = logging.getLogger(__name__)

ATTACHMENT_SALT = "core.attachment"
ATTACHMENT_LINK_SECONDS = 60 * 60

WAITING_STATUSES = ("PENDING", "IN_REVIEW", "IN_PROGRESS", "REOPENED")

SHEET_TAB = "Sheet1"
SHEET_HEADER_ROW = [
    "Ticket ID", "Submitted At", "Student Name", "Email", "Mobile",
    "Course", "Batch", "Category", "Priority", "Subject", "Description", "Status",
]


def digest(value):
    """Return a SHA-256 hash of the supplied value."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def sync_overdue():
    """Mark waiting complaints whose SLA deadline has passed."""
    Complaint.objects.filter(
        status__in=WAITING_STATUSES, deadline__lt=timezone.now()
    ).update(status="OVERDUE")


def attachment_url(complaint):
    """Return a signed download path that expires after one hour."""
    token = signing.dumps(complaint.pk, salt=ATTACHMENT_SALT)
    return reverse("attachment-download", args=[token])


def format_file_size(size_bytes):
    if not size_bytes or size_bytes <= 0:
        return ""
    if size_bytes >= 1024 * 1024:
        return f"{size_bytes / (1024 * 1024):.2f} MB"
    if size_bytes >= 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes} B"


def send_email(to_email, subject, message, purpose="GENERAL"):
    """Send an email and log the result. Never raises."""
    error = ""
    try:
        sent = (
            send_mail(
                subject=subject,
                message=message,
                from_email=settings.DEFAULT_FROM_EMAIL or None,
                recipient_list=[to_email],
                fail_silently=False,
            )
            == 1
        )
        if not sent:
            error = "Email was not accepted."
    except Exception as exc:
        logger.exception("Email could not be sent (%s)", purpose)
        sent = False
        error = str(exc)

    try:
        EmailLog.objects.create(
            email=to_email,
            subject=subject[:200],
            purpose=purpose,
            success=sent,
            error_message=error[:250],
        )
    except Exception:
        logger.exception("Email log could not be saved")

    return sent


def notify_complaint_registered(complaint):
    target = (
        "Central Directorate (Confidential)"
        if complaint.query_type == "DIRECTOR"
        else (complaint.department.name if complaint.department else "Support Team")
    )
    return send_email(
        complaint.email,
        f"Cybrom Portal - Complaint Registered ({complaint.ticket_id})",
        (
            f"Hello {complaint.full_name},\n\n"
            f"Your complaint has been successfully registered.\n"
            f"Ticket ID: {complaint.ticket_id}\n"
            f"Routed To: {target}\n"
            f"Priority: {complaint.priority}\n\n"
            "You can track live updates anytime on the Cybrom Student Support Portal."
        ),
        "COMPLAINT_REGISTERED",
    )


def notify_student(complaint):
    return send_email(
        complaint.email,
        f"Cybrom Portal update: {complaint.ticket_id}",
        (
            f"A response has been added to your complaint {complaint.ticket_id} "
            f"(Current Status: {complaint.status}). "
            "Please track it on the portal."
        ),
        "COMPLAINT_UPDATE",
    )


def notify_reopened(complaint, reason):
    recipient = ""
    if complaint.query_type == "DIRECTOR":
        recipient = getattr(settings, "HARDCODED_SUPERUSER_EMAIL", "")
    elif complaint.department and complaint.department.email:
        recipient = complaint.department.email
    else:
        recipient = getattr(settings, "HARDCODED_SUPERUSER_EMAIL", "")

    if not recipient:
        return False

    return send_email(
        recipient,
        f"Ticket Reopened: {complaint.ticket_id}",
        (
            f"Ticket {complaint.ticket_id} ({complaint.subject}) has been reopened by the student.\n\n"
            f"Reason:\n{reason}\n\n"
            "Please review and respond within the refreshed SLA window."
        ),
        "COMPLAINT_REOPENED",
    )


def send_staff_welcome_email(user, plain_password):
    return send_email(
        user.email,
        "Cybrom Portal - Staff Account Created",
        (
            f"Hello {user.get_full_name() or user.username},\n\n"
            "An account has been created for you on the Cybrom Student Support Portal.\n\n"
            f"Email: {user.email}\n"
            f"Role: {user.role}\n"
            f"Temporary Password: {plain_password}\n\n"
            "Please sign in and change your password after logging in."
        ),
        "STAFF_WELCOME",
    )


def extract_sheet_id(value):
    """
    Accept either a raw Google Sheet ID or a full sheet URL and return just
    the ID. Returns "" for an empty/invalid value.
    """
    value = str(value or "").strip()
    if not value:
        return ""
    match = re.search(r"/spreadsheets/d/([a-zA-Z0-9_-]+)", value)
    if match:
        return match.group(1)
    # Already looks like a bare sheet ID (no slashes, no spaces).
    if re.fullmatch(r"[a-zA-Z0-9_-]+", value):
        return value
    return ""


_sheets_service_cache = {}


def _get_sheets_service():
    """
    Build (and cache) an authenticated Google Sheets API client from the
    service-account JSON in GOOGLE_SERVICE_ACCOUNT_JSON. Returns None if the
    feature isn't configured or the libraries/credentials are unusable.
    """
    raw_json = getattr(settings, "GOOGLE_SERVICE_ACCOUNT_JSON", "")
    if not raw_json:
        return None

    if "service" in _sheets_service_cache:
        return _sheets_service_cache["service"]

    try:
        from google.oauth2.service_account import Credentials
        from googleapiclient.discovery import build

        info = json.loads(raw_json)
        credentials = Credentials.from_service_account_info(
            info, scopes=["https://www.googleapis.com/auth/spreadsheets"]
        )
        service = build("sheets", "v4", credentials=credentials, cache_discovery=False)
    except Exception:
        logger.exception("Could not initialize the Google Sheets client.")
        service = None

    _sheets_service_cache["service"] = service
    return service


def append_complaint_to_sheet(complaint):
    """
    Append one row describing `complaint` to its department's Google Sheet
    (or to DIRECTOR_GOOGLE_SHEET_ID for confidential Directorate queries).
    Never raises: a Sheets outage or misconfiguration must never block a
    complaint from being saved to the database.
    """
    if complaint.query_type == "DIRECTOR":
        sheet_id = extract_sheet_id(getattr(settings, "DIRECTOR_GOOGLE_SHEET_ID", ""))
    else:
        sheet_id = extract_sheet_id(
            complaint.department.google_sheet_id if complaint.department else ""
        )

    if not sheet_id:
        return False

    try:
        service = _get_sheets_service()
        if not service:
            return False

        row = [
            complaint.ticket_id,
            timezone.localtime(complaint.created_at).strftime("%Y-%m-%d %H:%M"),
            complaint.full_name,
            complaint.email,
            complaint.mobile,
            complaint.course,
            complaint.batch,
            complaint.category,
            complaint.priority,
            complaint.subject,
            complaint.description,
            complaint.status,
        ]

        values_api = service.spreadsheets().values()

        # Write the header row once, the first time this sheet receives data.
        existing = values_api.get(spreadsheetId=sheet_id, range=f"{SHEET_TAB}!A1:A1").execute()
        if not existing.get("values"):
            values_api.update(
                spreadsheetId=sheet_id,
                range=f"{SHEET_TAB}!A1",
                valueInputOption="RAW",
                body={"values": [SHEET_HEADER_ROW]},
            ).execute()

        values_api.append(
            spreadsheetId=sheet_id,
            range=f"{SHEET_TAB}!A:L",
            valueInputOption="USER_ENTERED",
            insertDataOption="INSERT_ROWS",
            body={"values": [row]},
        ).execute()
        return True
    except Exception:
        logger.exception(
            "Could not sync complaint %s to its Google Sheet.", complaint.ticket_id
        )
        return False


def issue_otp(email):
    """Generate a six-digit OTP and send it to the student's email."""
    email = str(email).strip().lower()
    otp = f"{secrets.randbelow(1_000_000):06d}"

    EmailOTP.objects.filter(email=email).delete()

    EmailOTP.objects.create(
        email=email,
        otp_hash=digest(otp),
        expires_at=timezone.now() + timedelta(minutes=5),
    )

    message = (
        "Hello,\n\n"
        f"Your Cybrom Portal verification code is: {otp}\n\n"
        "This code expires in 5 minutes.\n"
        "Do not share this code with anyone.\n\n"
        "If you did not request this code, please ignore this email."
    )

    if not send_email(email, "Cybrom Portal - Email Verification OTP", message, "OTP"):
        EmailOTP.objects.filter(email=email).delete()
        return False

    return True
