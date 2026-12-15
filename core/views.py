import json
import os
import re
import secrets
import string
from collections.abc import Mapping
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import update_last_login
from django.contrib.auth.password_validation import validate_password
from django.core import signing
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import UploadedFile
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Count, ProtectedError, Q
from django.http import FileResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import APIException
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken

from .models import (
    DEFAULT_ADMIN_PERMISSIONS,
    DEFAULT_DEPARTMENT_PERMISSIONS,
    PORTAL_PERMISSION_KEYS,
    Complaint,
    Department,
    EmailLog,
    EmailOTP,
    Feedback,
    Reply,
)
from .permissions import (
    IsAdminUserRole,
    IsPrimarySuperuser,
    IsStaffOrAdmin,
    require_portal_permission,
)
from .serializers import (
    AdminDepartmentSerializer,
    ComplaintSerializer,
    DepartmentSerializer,
    StaffSerializer,
)
from .services import (
    ATTACHMENT_LINK_SECONDS,
    ATTACHMENT_SALT,
    append_complaint_to_sheet,
    digest,
    extract_sheet_id,
    issue_otp,
    notify_complaint_registered,
    notify_reopened,
    notify_student,
    send_staff_welcome_email,
    sync_overdue,
)
from .throttles import (
    LoginAccountThrottle,
    LoginIPThrottle,
    OTPSendEmailThrottle,
    OTPSendIPThrottle,
    OTPVerifyThrottle,
)

User = get_user_model()

DIRECTORATE_NAME = "DIRECTORATE (Private & Confidential)"
VALID_STATUSES = [value for value, _ in Complaint.STATUSES]

MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024  # 10 MB (matches frontend FileUpload.jsx)
ATTACHMENT_TYPES = {
    ".pdf": b"%PDF-",
    ".png": b"\x89PNG\r\n\x1a\n",
    ".jpg": b"\xff\xd8\xff",
    ".jpeg": b"\xff\xd8\xff",
    ".doc": b"\xd0\xcf\x11\xe0",
    ".docx": b"PK\x03\x04",
    ".txt": None,
}
INLINE_TYPES = (".pdf", ".png", ".jpg", ".jpeg")


# --------------------------------------------------
# HELPERS
# --------------------------------------------------

class ApiError(APIException):
    """An error returned to the client as {"detail": "..."}."""

    def __init__(self, message, code=400):
        self.status_code = code
        super().__init__(detail=message)


def bad(message, code=400):
    return Response({"detail": message}, status=code)


def request_data(request):
    if not isinstance(request.data, Mapping):
        raise ApiError("Send the request body as a JSON object.")
    return request.data


def get_body_value(data, *keys, default=""):
    for key in keys:
        if key in data and data.get(key) is not None:
            return data.get(key)
    return default


def text(data, *keys, label, max_length, default=""):
    """Read a text value, trimmed and length-checked."""
    value = get_body_value(data, *keys, default=default)
    if value is None:
        return ""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ApiError(f"{label} must be text.")
    value = str(value).strip()
    if "\x00" in value:
        raise ApiError(f"{label} contains invalid characters.")
    if len(value) > max_length:
        raise ApiError(f"{label} must be {max_length} characters or fewer.")
    return value


def valid_email(value):
    try:
        validate_email(value)
    except ValidationError:
        raise ApiError("Please enter a valid email address.")
    return value


def find_department(value, active_only=True):
    """Find a department by numeric id or by code."""
    value = str(value if value is not None else "").strip()
    if not value:
        return None

    queryset = Department.objects.all()
    if active_only:
        queryset = queryset.filter(is_active=True)

    if value.isascii() and value.isdigit() and len(value) <= 18:
        department = queryset.filter(id=int(value)).first()
        if department:
            return department

    return queryset.filter(code__iexact=value).first()


def toggle_value(data, current):
    value = get_body_value(data, "is_active", "isActive", default=not current)
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes", "on")
    return bool(value)


def sanitize_permissions(raw_perms, role):
    defaults = dict(
        DEFAULT_ADMIN_PERMISSIONS if role == "ADMIN" else DEFAULT_DEPARTMENT_PERMISSIONS
    )
    if not isinstance(raw_perms, Mapping):
        return defaults
    cleaned = dict(defaults)
    for key in PORTAL_PERMISSION_KEYS:
        if key in raw_perms:
            cleaned[key] = bool(raw_perms[key])
    return cleaned


def generate_strong_password():
    upper = secrets.choice(string.ascii_uppercase)
    lower = secrets.choice(string.ascii_lowercase)
    digit = secrets.choice(string.digits)
    symbol = secrets.choice("!@#$%&*")
    rest_pool = string.ascii_letters + string.digits + "!@#$%&*"
    rest = [secrets.choice(rest_pool) for _ in range(10)]
    chars = [upper, lower, digit, symbol] + rest
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def check_attachment(upload):
    if upload.size > MAX_ATTACHMENT_BYTES:
        raise ApiError("Attachment must be 10 MB or smaller.")

    extension = os.path.splitext(upload.name)[1].lower()
    if extension not in ATTACHMENT_TYPES:
        raise ApiError("This attachment file type is not allowed.")

    head = upload.read(4096)
    upload.seek(0)
    signature = ATTACHMENT_TYPES[extension]
    matches = b"\x00" not in head if signature is None else head.startswith(signature)
    if not matches:
        raise ApiError("The attachment content does not match its file type.")


def find_complaint(ticket_id, not_found="Complaint not found.", **filters):
    complaint = Complaint.objects.filter(ticket_id__iexact=ticket_id, **filters).first()
    if not complaint:
        raise ApiError(not_found, 404)
    return complaint


def complaint_list(**filters):
    return (
        Complaint.objects.filter(**filters)
        .select_related("department", "feedback")
        .prefetch_related("replies")
        .order_by("-created_at")
    )


def apply_filters(queryset, params, search_fields):
    status_filter = params.get("status")
    priority = params.get("priority")
    query_type = params.get("type")
    department_param = params.get("department_id") or params.get("department")
    search = params.get("search", "").strip()

    if query_type and query_type != "ALL":
        queryset = queryset.filter(query_type=query_type.upper())

    if department_param and department_param != "ALL":
        dept = find_department(department_param, active_only=False)
        if dept:
            queryset = queryset.filter(department=dept)
        else:
            queryset = queryset.filter(department__name__iexact=department_param)

    if status_filter and status_filter != "ALL":
        queryset = queryset.filter(status=status_filter.upper())

    if priority and priority != "ALL":
        queryset = queryset.filter(priority=priority.upper())

    if search:
        condition = Q()
        for field in search_fields:
            condition |= Q(**{f"{field}__icontains": search})
        queryset = queryset.filter(condition)

    return queryset


def complaint_payload(obj, request=None, strip_private=False):
    data = ComplaintSerializer(obj, context={"request": request}).data

    if strip_private:
        for key in ["full_name", "email", "mobile", "course", "batch", "studentDetails"]:
            data.pop(key, None)

    if obj.query_type == "DIRECTOR":
        department_name = DIRECTORATE_NAME
    else:
        department_name = obj.department.name if obj.department else ""

    data["department_name"] = department_name
    data["departmentName"] = department_name
    data["sla_deadline"] = obj.deadline

    return data


def user_data(user):
    perms = user.get_effective_permissions()
    return {
        "id": user.id,
        "name": user.get_full_name() or user.username or user.email.split("@")[0],
        "email": user.email,
        "role": user.role,
        "isSuperuser": user.is_primary_superuser,
        "is_superuser": user.is_primary_superuser,
        "permissions": perms,
        "effectivePermissions": perms,
        "departmentId": user.department_id,
        "department_id": user.department_id,
        "departmentName": user.department.name if user.department else "",
        "allowedDepartmentIds": sorted(user.get_accessible_department_ids()),
        "isActive": user.is_active,
        "lastLogin": user.last_login,
    }


class PublicAPIView(APIView):
    """
    Endpoints usable without login. Authentication is switched off so that an
    old or expired token sent by the browser does not cause a 401 error.
    """

    authentication_classes = []
    permission_classes = [AllowAny]


# --------------------------------------------------
# PUBLIC DEPARTMENTS AND ATTACHMENTS
# --------------------------------------------------

class PublicDepartments(PublicAPIView):
    def get(self, request):
        departments = Department.objects.filter(is_active=True).order_by("name")
        return Response(DepartmentSerializer(departments, many=True).data)


class AttachmentDownload(PublicAPIView):
    def get(self, request, token):
        try:
            pk = signing.loads(token, salt=ATTACHMENT_SALT, max_age=ATTACHMENT_LINK_SECONDS)
        except signing.BadSignature:
            return bad("This download link is invalid or has expired.", 404)

        complaint = Complaint.objects.filter(pk=pk).first()
        if not complaint or not complaint.attachment:
            return bad("File not found.", 404)

        try:
            handle = complaint.attachment.open("rb")
        except OSError:
            return bad("File not found.", 404)

        name = os.path.basename(complaint.attachment.name)
        inline = os.path.splitext(name)[1].lower() in INLINE_TYPES
        return FileResponse(handle, as_attachment=not inline, filename=name)


# --------------------------------------------------
# STUDENT EMAIL OTP
# --------------------------------------------------

class SendOTP(PublicAPIView):
    throttle_classes = [OTPSendIPThrottle, OTPSendEmailThrottle]

    def post(self, request):
        data = request_data(request)
        email = valid_email(str(data.get("email", "")).strip().lower())

        if not issue_otp(email):
            return bad(
                "OTP email could not be sent. Check server email settings and try again.",
                503,
            )

        return Response({"message": "OTP sent. Please check your email.", "expires_in": 300})


class VerifyOTP(PublicAPIView):
    throttle_classes = [OTPVerifyThrottle]

    @transaction.atomic
    def post(self, request):
        data = request_data(request)
        email = str(data.get("email", "")).strip().lower()
        otp = str(data.get("otp", "")).strip()

        if not email or not otp:
            return bad("Email and OTP are required.")

        valid_email(email)

        record = (
            EmailOTP.objects.select_for_update()
            .filter(email=email)
            .order_by("-created_at")
            .first()
        )

        if not record:
            return bad("OTP not found. Please request a new OTP.")

        if record.verified_at:
            if record.token_expires_at and record.token_expires_at > timezone.now():
                return bad(
                    "This email has already been verified. Use the verification token "
                    "returned by the successful verification request. If you lost it, "
                    "request a new OTP."
                )
            return bad("Email verification has expired. Please request a new OTP.")

        if record.expires_at <= timezone.now():
            return bad("OTP expired. Please request a new OTP.")

        if record.attempts >= 5:
            return bad("Too many incorrect attempts. Request a new OTP.", 429)

        record.attempts += 1

        if not secrets.compare_digest(record.otp_hash, digest(otp)):
            record.save(update_fields=["attempts"])
            return bad("Incorrect OTP.")

        token = secrets.token_urlsafe(32)
        record.verified_at = timezone.now()
        record.verification_token_hash = digest(token)
        record.token_expires_at = timezone.now() + timedelta(minutes=30)
        record.save(
            update_fields=[
                "attempts", "verified_at", "verification_token_hash", "token_expires_at",
            ]
        )

        return Response(
            {
                "message": "Email verified successfully.",
                "verification_token": token,
                "expires_in": 1800,
            }
        )


# --------------------------------------------------
# SUBMIT A COMPLAINT
# --------------------------------------------------

class QueryCollection(PublicAPIView):
    def post(self, request):
        data = request_data(request)

        student = data.get("studentDetails", {})
        if isinstance(student, str):
            try:
                student = json.loads(student)
            except ValueError:
                student = {}
        if not isinstance(student, dict):
            student = {}
        merged = {**{key: data.get(key) for key in data}, **student}

        email = str(get_body_value(merged, "email")).strip().lower()
        verification_token = str(
            request.headers.get("X-Email-Verification-Token", "")
            or get_body_value(data, "verification_token", "verificationToken")
        ).strip()

        not_verified = "Please verify this email before submitting a complaint."
        if not email or not verification_token:
            return bad(not_verified, 403)

        valid_email(email)

        proof = (
            EmailOTP.objects.filter(
                email=email,
                verified_at__isnull=False,
                token_expires_at__gt=timezone.now(),
            )
            .order_by("-created_at")
            .first()
        )

        if (
            not proof
            or not proof.verification_token_hash
            or not secrets.compare_digest(
                proof.verification_token_hash, digest(verification_token)
            )
        ):
            return bad(not_verified, 403)

        fields = {
            "full_name": text(merged, "fullName", "full_name", label="Full name", max_length=150),
            "mobile": text(merged, "mobile", label="Mobile", max_length=25),
            "course": text(merged, "course", label="Course", max_length=150),
            "batch": text(merged, "batch", label="Batch", max_length=50),
            "category": text(data, "category", label="Category", max_length=150),
            "subject": text(data, "subject", label="Subject", max_length=200),
            "description": text(data, "description", label="Description", max_length=10000),
        }

        query_type = str(
            get_body_value(data, "queryType", "query_type", default="NORMAL")
        ).upper().strip()

        if query_type not in ("NORMAL", "DIRECTOR"):
            return bad("Invalid complaint type.")

        department = None
        if query_type == "NORMAL":
            dept_id = get_body_value(data, "departmentId", "department_id")
            if not str(dept_id).strip():
                return bad("Please select a department.")
            department = find_department(dept_id)
            if not department:
                return bad("Please select a valid active department.")

        if not all(fields.values()):
            return bad("Please fill all required fields.")

        priority = str(get_body_value(data, "priority", default="NORMAL")).upper().strip()
        if priority not in ("NORMAL", "HIGH", "URGENT"):
            priority = "NORMAL"

        attachment = data.get("attachment")
        if isinstance(attachment, UploadedFile):
            check_attachment(attachment)
        else:
            attachment = None

        with transaction.atomic():
            deleted, _ = EmailOTP.objects.filter(pk=proof.pk).delete()
            if not deleted:
                return bad(not_verified, 403)

            complaint = Complaint.objects.create(
                email=email,
                query_type=query_type,
                department=department,
                priority=priority,
                attachment=attachment,
                **fields,
            )

        notify_complaint_registered(complaint)
        append_complaint_to_sheet(complaint)

        return Response(
            complaint_payload(complaint, request), status=status.HTTP_201_CREATED
        )


# --------------------------------------------------
# TRACK, FEEDBACK, REOPEN (Public — PII stripped)
# --------------------------------------------------

class TrackQuery(PublicAPIView):
    def get(self, request, ticket_id):
        sync_overdue()
        return Response(
            complaint_payload(
                find_complaint(ticket_id, "Ticket not found."),
                request,
                strip_private=True,
            )
        )


class FeedbackView(PublicAPIView):
    def post(self, request, ticket_id):
        data = request_data(request)
        complaint = find_complaint(ticket_id, "Ticket not found.")

        if complaint.status != "RESOLVED":
            return bad("Feedback is available only after resolution.")

        try:
            rating = int(data.get("rating", 0))
        except (TypeError, ValueError, OverflowError):
            rating = 0

        if rating < 1 or rating > 5:
            return bad("Rating must be between 1 and 5.")

        Feedback.objects.update_or_create(
            complaint=complaint,
            defaults={
                "rating": rating,
                "comment": text(data, "comment", label="Comment", max_length=2000),
            },
        )

        return Response(
            complaint_payload(
                find_complaint(ticket_id, "Ticket not found."),
                request,
                strip_private=True,
            )
        )


class ReopenView(PublicAPIView):
    def post(self, request, ticket_id):
        data = request_data(request)
        complaint = find_complaint(ticket_id, "Ticket not found.")

        if complaint.status != "RESOLVED":
            return bad("Only resolved complaints can be reopened.")

        reason = text(data, "reason", label="Reason", max_length=2000)
        if not reason or len(reason) < 5:
            return bad("Please provide a valid reason to reopen this complaint.")

        complaint.status = "REOPENED"
        complaint.reopen_reason = reason
        complaint.deadline = complaint.new_deadline()
        complaint.save()

        Reply.objects.create(
            complaint=complaint,
            author=None,
            author_name="Student (Reopen Request)",
            role="STUDENT",
            message=f"Ticket reopened by student:\n{reason}",
        )
        notify_reopened(complaint, reason)

        return Response(complaint_payload(complaint, request, strip_private=True))


# --------------------------------------------------
# STAFF & ADMIN AUTHENTICATION
# --------------------------------------------------

class LoginView(PublicAPIView):
    throttle_classes = [LoginIPThrottle, LoginAccountThrottle]

    def post(self, request):
        data = request_data(request)
        email = str(data.get("email", "")).strip().lower()
        password = str(data.get("password", ""))

        user = User.objects.filter(email__iexact=email).first()

        if not user or not user.check_password(password) or not user.is_active:
            return bad("Invalid email or password, or account disabled.", 401)

        update_last_login(None, user)
        refresh = RefreshToken.for_user(user)
        access = str(refresh.access_token)

        return Response(
            {
                "token": access,
                "access": access,
                "refresh": str(refresh),
                "user": user_data(user),
            }
        )


class MeView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(user_data(request.user))


class LogoutView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        token = request_data(request).get("refresh")

        if token:
            try:
                RefreshToken(token).blacklist()
            except TokenError:
                pass

        return Response({"message": "Logged out."})


# --------------------------------------------------
# DEPARTMENT DASHBOARD
# --------------------------------------------------

class DepartmentQueries(APIView):
    permission_classes = [IsStaffOrAdmin, require_portal_permission("can_view_queries")]

    def get(self, request):
        sync_overdue()
        if request.user.role == "ADMIN" or request.user.is_primary_superuser:
            base_qs = complaint_list(query_type="NORMAL")
        else:
            dept_ids = request.user.get_accessible_department_ids()
            base_qs = complaint_list(query_type="NORMAL", department_id__in=dept_ids)

        queryset = apply_filters(
            base_qs,
            request.query_params,
            ["ticket_id", "subject", "description", "category"],
        )

        return Response(
            [complaint_payload(item, request, strip_private=True) for item in queryset]
        )


class DepartmentReply(APIView):
    permission_classes = [IsStaffOrAdmin]

    def get_complaint(self, request, ticket_id):
        if request.user.role == "ADMIN" or request.user.is_primary_superuser:
            return find_complaint(ticket_id, query_type="NORMAL")
        dept_ids = request.user.get_accessible_department_ids()
        return find_complaint(
            ticket_id, query_type="NORMAL", department_id__in=dept_ids
        )

    def post(self, request, ticket_id):
        if not request.user.has_portal_permission("can_reply_queries"):
            return bad("You do not have permission to reply to queries.", 403)

        data = request_data(request)
        complaint = self.get_complaint(request, ticket_id)

        message = text(
            data, "replyMessage", "reply", "message", label="Reply", max_length=5000
        )
        if not message:
            return bad("Reply message is required.")

        new_status = str(
            get_body_value(data, "newStatus", "status", default="REPLIED")
        ).upper()
        if new_status not in VALID_STATUSES:
            new_status = "REPLIED"

        Reply.objects.create(
            complaint=complaint,
            author=request.user,
            author_name=(request.user.get_full_name() or request.user.username)[:150],
            role="DEPARTMENT",
            message=message,
        )
        complaint.status = new_status
        complaint.save()
        notify_student(complaint)

        return Response(complaint_payload(complaint, request, strip_private=True))

    def patch(self, request, ticket_id):
        if not request.user.has_portal_permission("can_update_status"):
            return bad("You do not have permission to update ticket status.", 403)

        data = request_data(request)
        complaint = self.get_complaint(request, ticket_id)

        new_status = str(
            get_body_value(data, "status", "newStatus", default="IN_REVIEW")
        ).upper()
        if new_status not in VALID_STATUSES:
            return bad("Invalid status.")

        complaint.status = new_status
        complaint.save()

        return Response(complaint_payload(complaint, request, strip_private=True))


# --------------------------------------------------
# ADMIN DASHBOARD
# --------------------------------------------------

class AdminAnalytics(APIView):
    permission_classes = [IsAdminUserRole]

    def get(self, request):
        sync_overdue()
        queryset = Complaint.objects.all()
        if not request.user.has_portal_permission("can_view_director_queries"):
            queryset = queryset.filter(query_type="NORMAL")

        by_status = list(queryset.values("status").annotate(count=Count("id")))
        counts = {row["status"]: row["count"] for row in by_status}
        total = sum(counts.values())
        pending_count = counts.get("PENDING", 0)
        resolved_count = counts.get("RESOLVED", 0)
        director_count = (
            Complaint.objects.filter(query_type="DIRECTOR").count()
            if request.user.has_portal_permission("can_view_director_queries")
            else 0
        )

        return Response(
            {
                "total": total,
                "totalQueries": total,
                "total_queries": total,
                "pending": pending_count,
                "pendingQueries": pending_count,
                "pending_queries": pending_count,
                "inReview": counts.get("IN_REVIEW", 0),
                "inProgress": counts.get("IN_PROGRESS", 0),
                "replied": counts.get("REPLIED", 0),
                "reopened": counts.get("REOPENED", 0),
                "resolved": resolved_count,
                "resolvedQueries": resolved_count,
                "resolved_queries": resolved_count,
                "rejected": counts.get("REJECTED", 0),
                "closed": counts.get("CLOSED", 0),
                "overdue": counts.get("OVERDUE", 0),
                "directorQueries": director_count,
                "director_queries": director_count,
                "byStatus": by_status,
                "byDepartment": list(
                    queryset.filter(query_type="NORMAL")
                    .values("department__name")
                    .annotate(count=Count("id"))
                ),
            }
        )


class AdminQueries(APIView):
    permission_classes = [IsAdminUserRole, require_portal_permission("can_view_queries")]

    def get(self, request):
        sync_overdue()
        base = complaint_list()
        if not request.user.has_portal_permission("can_view_director_queries"):
            base = base.filter(query_type="NORMAL")

        queryset = apply_filters(
            base,
            request.query_params,
            ["ticket_id", "subject", "full_name", "email", "description"],
        )
        return Response([complaint_payload(item, request) for item in queryset])


class AdminDirectorQueries(APIView):
    permission_classes = [
        IsAdminUserRole,
        require_portal_permission("can_view_director_queries"),
    ]

    def get(self, request):
        sync_overdue()
        return Response(
            [
                complaint_payload(item, request)
                for item in complaint_list(query_type="DIRECTOR")
            ]
        )


class AdminReply(APIView):
    permission_classes = [IsAdminUserRole, require_portal_permission("can_reply_queries")]

    def post(self, request, ticket_id):
        data = request_data(request)
        complaint = find_complaint(ticket_id)

        if complaint.query_type == "DIRECTOR" and not request.user.has_portal_permission(
            "can_view_director_queries"
        ):
            return bad("You are not authorized to respond to confidential director queries.", 403)

        message = text(
            data, "replyMessage", "reply", "admin_reply", "message",
            label="Reply", max_length=5000,
        )
        if not message:
            return bad("Reply message is required.")

        new_status = str(
            get_body_value(data, "newStatus", "status", default="RESOLVED")
        ).upper()
        if new_status not in VALID_STATUSES:
            new_status = "RESOLVED"

        Reply.objects.create(
            complaint=complaint,
            author=request.user,
            author_name=(request.user.get_full_name() or request.user.username)[:150],
            role="ADMIN",
            message=message,
        )
        complaint.status = new_status
        complaint.save()
        notify_student(complaint)

        return Response(complaint_payload(complaint, request))


# --------------------------------------------------
# ADMIN: DEPARTMENTS
# --------------------------------------------------

class AdminDepartments(APIView):
    permission_classes = [IsAdminUserRole]

    def get(self, request):
        departments = Department.objects.all().order_by("name")
        return Response(AdminDepartmentSerializer(departments, many=True).data)

    def post(self, request):
        if not request.user.has_portal_permission("can_manage_departments"):
            return bad("You do not have permission to add departments.", 403)

        data = request_data(request)

        name = text(data, "name", label="Department name", max_length=150)
        if not name:
            return bad("Department name is required.")

        code = text(data, "code", label="Department code", max_length=50).upper()
        if code:
            code = re.sub(r"[^A-Z0-9_-]+", "-", code).strip("-")[:20]
        else:
            code = re.sub(r"[^A-Z0-9]", "", name.upper())[:12]

        if not code:
            return bad("A valid department code is required.")

        if Department.objects.filter(code__iexact=code).exists():
            return bad("Department code already exists.")

        raw_sla = get_body_value(data, "slaHours", "sla_hours", default=24)
        try:
            sla_hours = 24 if raw_sla == "" else int(raw_sla)
        except (TypeError, ValueError, OverflowError):
            return bad("SLA hours must be a valid number.")

        if not 1 <= sla_hours <= 8760:
            return bad("SLA hours must be between 1 and 8760.")

        email = text(data, "email", label="Email", max_length=254)
        if email:
            valid_email(email)

        short_name = text(data, "shortName", "short_name", label="Short name", max_length=100)

        sheet_raw = get_body_value(data, "googleSheetId", "google_sheet_id", default="")
        google_sheet_id = ""
        if str(sheet_raw).strip():
            google_sheet_id = extract_sheet_id(sheet_raw)
            if not google_sheet_id:
                return bad(
                    "Please paste a valid Google Sheet link or ID, "
                    "e.g. https://docs.google.com/spreadsheets/d/XXXXX/edit"
                )

        department = Department.objects.create(
            code=code,
            name=name,
            short_name=short_name or name[:100],
            email=email,
            head=text(data, "head", label="Head", max_length=120),
            description=text(data, "description", label="Description", max_length=2000),
            sla_hours=sla_hours,
            google_sheet_id=google_sheet_id,
        )

        return Response(
            AdminDepartmentSerializer(department).data, status=status.HTTP_201_CREATED
        )


class AdminDepartmentDetail(APIView):
    permission_classes = [IsAdminUserRole, require_portal_permission("can_manage_departments")]

    def patch(self, request, dept_id):
        data = request_data(request)
        department = find_department(dept_id, active_only=False)
        if not department:
            return bad("Department not found.", 404)

        if "name" in data:
            name = text(data, "name", label="Department name", max_length=150)
            if not name:
                return bad("Department name is required.")
            department.name = name

        if "email" in data:
            email = text(data, "email", label="Email", max_length=254)
            if email:
                valid_email(email)
            department.email = email

        if "head" in data:
            department.head = text(data, "head", label="Head", max_length=120)

        if "description" in data:
            department.description = text(
                data, "description", label="Description", max_length=2000
            )

        if "shortName" in data or "short_name" in data:
            department.short_name = text(
                data, "shortName", "short_name", label="Short name", max_length=100
            )

        sla_raw = get_body_value(data, "slaHours", "sla_hours", default=None)
        if sla_raw is not None:
            try:
                sla_hours = int(sla_raw)
            except (TypeError, ValueError, OverflowError):
                return bad("SLA hours must be a valid number.")
            if not 1 <= sla_hours <= 8760:
                return bad("SLA hours must be between 1 and 8760.")
            department.sla_hours = sla_hours

        sheet_raw = get_body_value(data, "googleSheetId", "google_sheet_id", default=None)
        if sheet_raw is not None:
            if str(sheet_raw).strip():
                sheet_id = extract_sheet_id(sheet_raw)
                if not sheet_id:
                    return bad(
                        "Please paste a valid Google Sheet link or ID, "
                        "e.g. https://docs.google.com/spreadsheets/d/XXXXX/edit"
                    )
                department.google_sheet_id = sheet_id
            else:
                department.google_sheet_id = ""

        department.save()
        return Response(AdminDepartmentSerializer(department).data)

    def delete(self, request, dept_id):
        if not request.user.has_portal_permission("can_delete_records"):
            return bad("Only authorized administrators can delete departments.", 403)

        department = find_department(dept_id, active_only=False)
        if not department:
            return bad("Department not found.", 404)

        try:
            department.delete()
        except ProtectedError:
            return bad(
                "This department has linked complaints and cannot be deleted. Disable it instead.",
                400,
            )

        return Response(status=status.HTTP_204_NO_CONTENT)


class ToggleDepartment(APIView):
    permission_classes = [IsAdminUserRole, require_portal_permission("can_manage_departments")]

    def patch(self, request, dept_id):
        data = request_data(request)
        department = find_department(dept_id, active_only=False)

        if not department:
            return bad("Department not found.", 404)

        department.is_active = toggle_value(data, department.is_active)
        department.save(update_fields=["is_active"])

        return Response(AdminDepartmentSerializer(department).data)


# --------------------------------------------------
# ADMIN: STAFF & GRANULAR PERMISSIONS
# --------------------------------------------------

class AdminStaff(APIView):
    permission_classes = [IsAdminUserRole, require_portal_permission("can_manage_staff")]

    def get(self, request):
        users = User.objects.select_related("department").prefetch_related("allowed_departments").order_by("email")
        return Response(StaffSerializer(users, many=True).data)

    def post(self, request):
        data = request_data(request)

        email = text(data, "email", label="Email", max_length=254).lower()
        name = text(data, "name", label="Name", max_length=150)
        raw_password = str(data.get("password", "") or "")

        if not email:
            return bad("Email is required.")

        valid_email(email)

        if User.objects.filter(email__iexact=email).exists():
            return bad("A user with this email already exists.")

        requested_role = str(data.get("role", "DEPARTMENT")).upper()
        role = "ADMIN" if requested_role == "ADMIN" else "DEPARTMENT"

        if role == "ADMIN" and not request.user.is_primary_superuser:
            return bad("Only the primary superuser can create additional Admin accounts.", 403)

        department = None
        if role == "DEPARTMENT":
            department = find_department(
                get_body_value(data, "departmentId", "department_id", "department")
            )
            if not department:
                return bad("Select a valid active department.")

        auto_generated_password = None
        if raw_password.strip():
            password = raw_password
        else:
            password = generate_strong_password()
            auto_generated_password = password

        username = re.sub(r"[^\w.@+-]", "", email.split("@")[0])[:140] or "staff"
        if User.objects.filter(username=username).exists():
            username = f"{username}_{secrets.token_hex(3)}"

        first_name, _, last_name = name.partition(" ")
        details = {
            "username": username,
            "email": email,
            "first_name": first_name,
            "last_name": last_name.strip(),
        }

        try:
            validate_password(password, user=User(**details))
        except ValidationError as error:
            return bad(" ".join(error.messages))

        raw_perms = data.get("permissions")
        permissions = (
            sanitize_permissions(raw_perms, role)
            if request.user.is_primary_superuser and isinstance(raw_perms, Mapping)
            else dict(
                DEFAULT_ADMIN_PERMISSIONS if role == "ADMIN" else DEFAULT_DEPARTMENT_PERMISSIONS
            )
        )

        user = User.objects.create_user(
            password=password,
            role=role,
            department=department,
            permissions=permissions,
            **details,
        )

        allowed_depts_input = data.get("allowedDepartments") or data.get("allowed_departments")
        if isinstance(allowed_depts_input, list):
            extra_depts = [
                d for d in (find_department(val) for val in allowed_depts_input) if d is not None
            ]
            if extra_depts:
                user.allowed_departments.set(extra_depts)

        if auto_generated_password:
            send_staff_welcome_email(user, auto_generated_password)

        response_data = StaffSerializer(user).data
        if auto_generated_password:
            response_data["generated_password"] = auto_generated_password

        return Response(response_data, status=status.HTTP_201_CREATED)


class ToggleStaff(APIView):
    permission_classes = [IsAdminUserRole, require_portal_permission("can_manage_staff")]

    def patch(self, request, staff_id):
        data = request_data(request)
        user = User.objects.filter(id=staff_id).first()

        if not user:
            return bad("Staff account not found.", 404)

        value = toggle_value(data, user.is_active)

        if user.pk == request.user.pk and not value:
            return bad("You cannot disable your own account.")

        if user.is_primary_superuser:
            return bad("The primary superuser account is protected and cannot be disabled.", 403)

        user.is_active = value
        user.save(update_fields=["is_active"])

        return Response(StaffSerializer(user).data)


class StaffPermissionsUpdate(APIView):
    permission_classes = [IsPrimarySuperuser]

    def patch(self, request, staff_id):
        data = request_data(request)
        user = User.objects.filter(id=staff_id).first()

        if not user:
            return bad("Staff account not found.", 404)

        if user.is_primary_superuser:
            return bad("Primary superuser always retains full permissions.", 403)

        new_role = str(data.get("role", user.role)).upper()
        if new_role not in ("ADMIN", "DEPARTMENT"):
            return bad("Invalid role.")

        department = user.department
        if new_role == "ADMIN":
            department = None
        else:
            dept_val = get_body_value(data, "departmentId", "department_id", "department", default=None)
            if dept_val is not None:
                department = find_department(dept_val)
            if not department:
                return bad("Department staff must be assigned to an active department.")

        raw_perms = data.get("permissions")
        if isinstance(raw_perms, Mapping):
            user.permissions = sanitize_permissions(raw_perms, new_role)

        user.role = new_role
        user.department = department
        user.save()

        allowed_depts_input = data.get("allowedDepartments") or data.get("allowed_departments")
        if isinstance(allowed_depts_input, list):
            extra_depts = [
                d for d in (find_department(val) for val in allowed_depts_input) if d is not None
            ]
            user.allowed_departments.set(extra_depts)

        return Response(StaffSerializer(user).data)


class StaffDelete(APIView):
    permission_classes = [
        IsAdminUserRole,
        require_portal_permission("can_manage_staff"),
        require_portal_permission("can_delete_records"),
    ]

    def delete(self, request, staff_id):
        user = User.objects.filter(id=staff_id).first()
        if not user:
            return bad("Staff account not found.", 404)

        if user.pk == request.user.pk:
            return bad("You cannot remove your own account.", 400)

        if user.is_primary_superuser:
            return bad("The primary superuser account is protected and cannot be removed.", 403)

        if user.role == "ADMIN" and not request.user.is_primary_superuser:
            return bad("Only the primary superuser can remove Admin accounts.", 403)

        user.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


# --------------------------------------------------
# ADMIN: FEEDBACK AND EMAIL LOGS
# --------------------------------------------------

class AdminFeedback(APIView):
    permission_classes = [IsAdminUserRole, require_portal_permission("can_view_feedback")]

    def get(self, request):
        items = Feedback.objects.select_related("complaint", "complaint__department").order_by("-created_at")

        return Response(
            [
                {
                    "id": item.id,
                    "ticket_id": item.complaint.ticket_id,
                    "queryId": item.complaint.ticket_id,
                    "rating": item.rating,
                    "comment": item.comment,
                    "message": item.comment,
                    "feedback": item.comment,
                    "created_at": item.created_at,
                    "submittedAt": item.created_at,
                    "student_name": item.complaint.full_name,
                    "name": item.complaint.full_name,
                    "full_name": item.complaint.full_name,
                    "email": item.complaint.email,
                    "department_name": (
                        item.complaint.department.name
                        if item.complaint.department
                        else DIRECTORATE_NAME
                    ),
                }
                for item in items
            ]
        )


class AdminEmailLogs(APIView):
    permission_classes = [IsAdminUserRole, require_portal_permission("can_view_email_logs")]

    def get(self, request):
        logs = EmailLog.objects.order_by("-created_at")[:500]

        return Response(
            [
                {
                    "id": item.id,
                    "email": item.email,
                    "to_email": item.email,
                    "recipient": item.email,
                    "subject": item.subject,
                    "purpose": item.purpose,
                    "event": item.purpose,
                    "success": item.success,
                    "status": "SENT" if item.success else "FAILED",
                    "error_message": item.error_message,
                    "created_at": item.created_at,
                }
                for item in logs
            ]
        )
