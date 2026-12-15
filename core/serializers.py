import os

from django.contrib.auth import get_user_model
from rest_framework import serializers

from .models import Complaint, Department, Feedback, Reply
from .services import attachment_url, format_file_size

User = get_user_model()


class DepartmentSerializer(serializers.ModelSerializer):
    shortName = serializers.CharField(source="short_name", read_only=True)
    slaHours = serializers.IntegerField(source="sla_hours", read_only=True)
    isActive = serializers.BooleanField(source="is_active", read_only=True)

    class Meta:
        model = Department
        fields = [
            "id", "code", "name", "short_name", "shortName", "email", "head",
            "description", "sla_hours", "slaHours", "is_active", "isActive",
        ]


class AdminDepartmentSerializer(DepartmentSerializer):
    """
    Same as DepartmentSerializer but also exposes the Google Sheet link.
    Admin-only views must use this instead of DepartmentSerializer, since
    DepartmentSerializer is also used by the public /departments/ endpoint
    and the sheet ID must never be exposed there.
    """

    googleSheetId = serializers.CharField(source="google_sheet_id", read_only=True)
    googleSheetUrl = serializers.SerializerMethodField()

    class Meta(DepartmentSerializer.Meta):
        fields = DepartmentSerializer.Meta.fields + [
            "google_sheet_id", "googleSheetId", "googleSheetUrl",
        ]

    def get_googleSheetUrl(self, obj):
        if not obj.google_sheet_id:
            return ""
        return f"https://docs.google.com/spreadsheets/d/{obj.google_sheet_id}/edit"


class ReplySerializer(serializers.ModelSerializer):
    author = serializers.CharField(source="author_name", read_only=True)
    createdAt = serializers.DateTimeField(source="created_at", read_only=True)

    class Meta:
        model = Reply
        fields = ["id", "author", "role", "message", "created_at", "createdAt"]


class FeedbackSerializer(serializers.ModelSerializer):
    submittedAt = serializers.DateTimeField(source="created_at", read_only=True)

    class Meta:
        model = Feedback
        fields = ["rating", "comment", "created_at", "submittedAt"]


class ComplaintSerializer(serializers.ModelSerializer):
    queryId = serializers.CharField(source="ticket_id", read_only=True)
    queryType = serializers.CharField(source="query_type", read_only=True)
    departmentId = serializers.IntegerField(source="department_id", read_only=True)
    department_id = serializers.IntegerField(read_only=True)
    departmentName = serializers.CharField(
        source="department.name",
        read_only=True,
        default="DIRECTORATE (Private & Confidential)",
    )
    createdAt = serializers.DateTimeField(source="created_at", read_only=True)
    updatedAt = serializers.DateTimeField(source="updated_at", read_only=True)
    studentDetails = serializers.SerializerMethodField()
    replies = ReplySerializer(many=True, read_only=True)
    feedback = serializers.SerializerMethodField()
    attachment = serializers.SerializerMethodField()
    attachment_info = serializers.SerializerMethodField()
    admin_reply = serializers.SerializerMethodField()

    class Meta:
        model = Complaint
        fields = [
            "id", "ticket_id", "queryId", "query_type", "queryType",
            "department_id", "departmentId", "departmentName", "full_name",
            "email", "mobile", "course", "batch", "studentDetails", "category",
            "priority", "subject", "description", "status", "deadline",
            "created_at", "createdAt", "updated_at", "updatedAt",
            "attachment", "attachment_info", "replies", "feedback",
            "admin_reply", "reopen_reason",
        ]

    def get_studentDetails(self, obj):
        return {
            "fullName": obj.full_name,
            "email": obj.email,
            "mobile": obj.mobile,
            "course": obj.course,
            "batch": obj.batch,
        }

    def get_feedback(self, obj):
        try:
            return FeedbackSerializer(obj.feedback).data
        except Feedback.DoesNotExist:
            return None

    def _build_attachment(self, obj):
        if not obj.attachment:
            return None
        url = attachment_url(obj)
        request = self.context.get("request")
        if request:
            url = request.build_absolute_uri(url)
        try:
            size_bytes = obj.attachment.size
        except OSError:
            size_bytes = 0
        name = os.path.basename(obj.attachment.name)
        ext = os.path.splitext(name)[1].lower()
        content_type = {
            ".pdf": "application/pdf",
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
        }.get(ext, "")
        return {
            "name": name,
            "size": format_file_size(size_bytes),
            "size_bytes": size_bytes,
            "type": content_type,
            "url": url,
        }

    def get_attachment(self, obj):
        return self._build_attachment(obj)

    def get_attachment_info(self, obj):
        return self._build_attachment(obj)

    def get_admin_reply(self, obj):
        admin_replies = [r for r in obj.replies.all() if r.role == "ADMIN"]
        return admin_replies[-1].message if admin_replies else ""


class StaffSerializer(serializers.ModelSerializer):
    name = serializers.SerializerMethodField()
    full_name = serializers.SerializerMethodField()
    departmentId = serializers.IntegerField(source="department_id", read_only=True)
    department_id = serializers.IntegerField(read_only=True)
    departmentName = serializers.CharField(
        source="department.name", read_only=True, default=""
    )
    department_name = serializers.CharField(
        source="department.name", read_only=True, default=""
    )
    allowedDepartmentIds = serializers.SerializerMethodField()
    isActive = serializers.BooleanField(source="is_active", read_only=True)
    isSuperuser = serializers.BooleanField(source="is_primary_superuser", read_only=True)
    is_superuser = serializers.BooleanField(source="is_primary_superuser", read_only=True)
    permissions = serializers.SerializerMethodField()
    effectivePermissions = serializers.SerializerMethodField()
    lastLogin = serializers.DateTimeField(source="last_login", read_only=True)

    class Meta:
        model = User
        fields = [
            "id", "username", "name", "full_name", "email", "role",
            "department", "department_id", "departmentId",
            "departmentName", "department_name", "allowedDepartmentIds",
            "is_active", "isActive", "is_superuser", "isSuperuser",
            "permissions", "effectivePermissions", "last_login", "lastLogin",
        ]

    def get_name(self, obj):
        return obj.get_full_name() or obj.username or (obj.email.split("@")[0] if obj.email else "Staff")

    def get_full_name(self, obj):
        return self.get_name(obj)

    def get_permissions(self, obj):
        return obj.get_effective_permissions()

    def get_effectivePermissions(self, obj):
        return obj.get_effective_permissions()

    def get_allowedDepartmentIds(self, obj):
        return sorted(obj.get_accessible_department_ids())
