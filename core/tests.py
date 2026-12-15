import json
import os
import re
import shutil
import tempfile
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch

from django.core import mail
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import CommandError, call_command
from django.test import override_settings
from rest_framework.test import APITestCase

from . import services
from .models import Department, User

PASSWORD = "Str0ng-Passw0rd!x"
MEDIA = tempfile.mkdtemp()


@override_settings(
    MEDIA_ROOT=MEDIA,
    SECURE_SSL_REDIRECT=False,
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
    CORS_ALLOWED_ORIGINS=["http://localhost:3000"],
)
class PortalTests(APITestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        cache.clear()
        self.dept = Department.objects.create(
            code="ACAD", name="Academic", email="acad@cybrom.edu", sla_hours=24
        )
        self.other = Department.objects.create(code="EXAM", name="Exam")
        self.admin = User.objects.create_superuser(
            username="vikash",
            email="vikashmalakar312@gmail.com",
            password=PASSWORD,
            first_name="Vikash",
            last_name="Malakar",
        )
        self.staff = User.objects.create_user(
            username="staff",
            email="staff@example.com",
            password=PASSWORD,
            department=self.dept,
        )

    def login(self, email, password=PASSWORD):
        response = self.client.post(
            "/api/auth/login/", {"email": email, "password": password}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.data)
        return response.data

    def auth(self, email, password=PASSWORD):
        token = self.login(email, password)["access"]
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")

    def verify(self, email="student@example.com"):
        mail.outbox.clear()
        sent = self.client.post("/api/queries/send-otp/", {"email": email}, format="json")
        self.assertEqual(sent.status_code, 200, sent.data)
        otp = re.search(r"\b(\d{6})\b", mail.outbox[-1].body).group(1)
        verified = self.client.post(
            "/api/queries/verify-otp/", {"email": email, "otp": otp}, format="json"
        )
        self.assertEqual(verified.status_code, 200, verified.data)
        return verified.data["verification_token"]

    def payload(self, **extra):
        data = {
            "studentDetails": {
                "email": "student@example.com",
                "fullName": "Test Student",
                "mobile": "9999999999",
                "course": "BCA",
                "batch": "2024 - 2028",
            },
            "departmentId": self.dept.id,
            "category": "Academic & Curriculum Issues",
            "subject": "Class timing query",
            "description": "Need clarification on tomorrow's schedule in lab 2.",
        }
        data.update(extra)
        return data

    def submit(self, **extra):
        token = self.verify()
        response = self.client.post(
            "/api/queries/",
            self.payload(**extra),
            format="json",
            HTTP_X_EMAIL_VERIFICATION_TOKEN=token,
        )
        self.assertEqual(response.status_code, 201, response.data)
        return response.data

    def test_superuser_hardcoded_and_protected(self):
        data = self.login("VIKASHMALAKAR312@gmail.com")
        self.assertEqual(data["user"]["role"], "ADMIN")
        self.assertTrue(data["user"]["isSuperuser"])
        self.assertTrue(data["user"]["permissions"]["can_delete_records"])

        self.auth("vikashmalakar312@gmail.com")
        toggle_self = self.client.patch(
            f"/api/admin/staff/{self.admin.id}/toggle/", {"is_active": False}, format="json"
        )
        self.assertEqual(toggle_self.status_code, 400)
        delete_self = self.client.delete(f"/api/admin/staff/{self.admin.id}/")
        self.assertEqual(delete_self.status_code, 400)

    def test_staff_auto_password_permissions_and_remove(self):
        self.auth("vikashmalakar312@gmail.com")
        mail.outbox.clear()
        created = self.client.post(
            "/api/admin/staff/",
            {
                "name": "Academic Lead",
                "email": "lead@cybrom.edu",
                "password": "",
                "role": "DEPARTMENT",
                "departmentId": "EXAM",
                "permissions": {"can_view_queries": True, "can_reply_queries": False},
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.data)
        self.assertIn("generated_password", created.data)
        self.assertFalse(created.data["permissions"]["can_reply_queries"])
        self.assertEqual(mail.outbox[-1].to, ["lead@cybrom.edu"])

        # Update permissions via Superuser
        updated = self.client.patch(
            f"/api/admin/staff/{created.data['id']}/permissions/",
            {
                "role": "DEPARTMENT",
                "departmentId": "ACAD",
                "permissions": {"can_view_queries": True, "can_reply_queries": True},
            },
            format="json",
        )
        self.assertEqual(updated.status_code, 200, updated.data)
        self.assertTrue(updated.data["permissions"]["can_reply_queries"])

        # Remove staff permanently
        removed = self.client.delete(f"/api/admin/staff/{created.data['id']}/")
        self.assertEqual(removed.status_code, 204)
        self.assertFalse(User.objects.filter(email="lead@cybrom.edu").exists())

    def test_multipart_attachment_key_and_public_privacy(self):
        token = self.verify()
        data = self.payload(verification_token=token)
        data["studentDetails"] = json.dumps(data["studentDetails"])
        data["attachment"] = SimpleUploadedFile(
            "receipt.pdf", b"%PDF-1.4 test", content_type="application/pdf"
        )
        response = self.client.post("/api/queries/", data, format="multipart")
        self.assertEqual(response.status_code, 201, response.data)
        self.assertIsNotNone(response.data["attachment"])
        self.assertEqual(response.data["attachment"]["name"], "receipt.pdf")

        # Public track strips PII
        ticket = response.data["ticket_id"]
        tracked = self.client.get(f"/api/queries/track/{ticket}/")
        self.assertEqual(tracked.status_code, 200)
        self.assertNotIn("email", tracked.data)
        self.assertNotIn("mobile", tracked.data)
        self.assertIsNotNone(tracked.data["attachment"])

    def test_admin_reply_statuses_preserved_and_reopen_timeline(self):
        ticket = self.submit()["ticket_id"]
        self.auth("vikashmalakar312@gmail.com")

        in_prog = self.client.post(
            f"/api/admin/queries/{ticket}/reply/",
            {"reply": "Investigating", "status": "IN_PROGRESS"},
            format="json",
        )
        self.assertEqual(in_prog.status_code, 200)
        self.assertEqual(in_prog.data["status"], "IN_PROGRESS")
        self.assertEqual(in_prog.data["admin_reply"], "Investigating")

        resolved = self.client.post(
            f"/api/admin/queries/{ticket}/reply/",
            {"reply": "Fixed", "status": "RESOLVED"},
            format="json",
        )
        self.assertEqual(resolved.data["status"], "RESOLVED")

        self.client.credentials()
        reopened = self.client.post(
            f"/api/queries/{ticket}/reopen/",
            {"reason": "Still seeing the exact same problem in class."},
            format="json",
        )
        self.assertEqual(reopened.status_code, 200)
        self.assertEqual(reopened.data["status"], "REOPENED")
        self.assertEqual(reopened.data["replies"][-1]["role"], "STUDENT")

    def test_ensure_admin_command_defaults_and_validations(self):
        with patch.dict(
            os.environ,
            {"ADMIN_EMAIL": "vikashmalakar312@gmail.com", "ADMIN_PASSWORD": PASSWORD},
        ):
            call_command("ensure_admin", stdout=StringIO())
            owner = User.objects.get(email="vikashmalakar312@gmail.com")
            self.assertTrue(owner.is_superuser)
            self.assertEqual(owner.role, "ADMIN")
        with patch.dict(
            os.environ, {"ADMIN_EMAIL": "newowner@gmail.com", "ADMIN_PASSWORD": "123"}
        ), self.assertRaises(CommandError):
            call_command("ensure_admin", stdout=StringIO())

    # ---------------- Google Sheets sync ----------------

    def test_extract_sheet_id_handles_urls_and_raw_ids(self):
        url = "https://docs.google.com/spreadsheets/d/1AbC-23_XyZ/edit#gid=0"
        self.assertEqual(services.extract_sheet_id(url), "1AbC-23_XyZ")
        self.assertEqual(services.extract_sheet_id("1AbC-23_XyZ"), "1AbC-23_XyZ")
        self.assertEqual(services.extract_sheet_id("   "), "")
        self.assertEqual(services.extract_sheet_id("not a valid id!!"), "")

    def test_append_complaint_to_sheet_is_a_safe_noop_when_unconfigured(self):
        ticket = self.submit()["ticket_id"]
        from .models import Complaint

        complaint = Complaint.objects.get(ticket_id=ticket)
        # Department has no google_sheet_id and settings has no service-account
        # JSON configured in tests -> must return False and never raise.
        self.assertFalse(services.append_complaint_to_sheet(complaint))

    def test_admin_can_set_department_sheet_link_and_public_endpoint_hides_it(self):
        self.auth("vikashmalakar312@gmail.com")
        sheet_url = "https://docs.google.com/spreadsheets/d/1TestSheetId999/edit"

        updated = self.client.patch(
            f"/api/admin/departments/{self.dept.id}/",
            {"googleSheetId": sheet_url},
            format="json",
        )
        self.assertEqual(updated.status_code, 200, updated.data)
        self.assertEqual(updated.data["googleSheetId"], "1TestSheetId999")
        self.assertIn("1TestSheetId999", updated.data["googleSheetUrl"])

        self.dept.refresh_from_db()
        self.assertEqual(self.dept.google_sheet_id, "1TestSheetId999")

        # Admin list also carries it.
        admin_list = self.client.get("/api/admin/departments/")
        self.assertEqual(admin_list.status_code, 200)
        acad = next(d for d in admin_list.data if d["code"] == "ACAD")
        self.assertEqual(acad["googleSheetId"], "1TestSheetId999")

        # But the PUBLIC endpoint must never expose it.
        self.client.credentials()
        public_list = self.client.get("/api/departments/")
        self.assertEqual(public_list.status_code, 200)
        for dept in public_list.data:
            self.assertNotIn("googleSheetId", dept)
            self.assertNotIn("google_sheet_id", dept)

    def test_admin_rejects_an_invalid_sheet_link(self):
        self.auth("vikashmalakar312@gmail.com")
        response = self.client.patch(
            f"/api/admin/departments/{self.dept.id}/",
            {"googleSheetId": "!!! not a link or id !!!"},
            format="json",
        )
        self.assertEqual(response.status_code, 400, response.data)

    def test_new_complaint_appends_a_row_to_its_department_sheet(self):
        self.dept.google_sheet_id = "1TestSheetId999"
        self.dept.save(update_fields=["google_sheet_id"])

        appended_rows = []

        class FakeValues:
            def get(self, spreadsheetId, range):
                return SimpleNamespace(execute=lambda: {"values": [["Ticket ID"]]})

            def update(self, **kwargs):
                return SimpleNamespace(execute=dict)

            def append(self, spreadsheetId, range, valueInputOption, insertDataOption, body):
                appended_rows.append(body["values"][0])
                return SimpleNamespace(execute=dict)

        class FakeSpreadsheets:
            def values(self):
                return FakeValues()

        class FakeService:
            def spreadsheets(self):
                return FakeSpreadsheets()

        with patch.object(services, "_get_sheets_service", return_value=FakeService()):
            ticket = self.submit()["ticket_id"]

        self.assertEqual(len(appended_rows), 1)
        self.assertEqual(appended_rows[0][0], ticket)
        self.assertEqual(appended_rows[0][2], "Test Student")

    def test_complaint_submission_survives_a_broken_sheet_sync(self):
        self.dept.google_sheet_id = "1TestSheetId999"
        self.dept.save(update_fields=["google_sheet_id"])

        with patch.object(
            services, "_get_sheets_service", side_effect=RuntimeError("Google is down")
        ):
            # Must not raise or change the 201 response, even though the
            # Sheets client itself blew up while being built.
            self.submit()
