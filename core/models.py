import secrets
import string
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.models import AbstractUser, UserManager
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone

PORTAL_PERMISSION_KEYS = (
    "can_view_queries",
    "can_reply_queries",
    "can_update_status",
    "can_view_director_queries",
    "can_manage_departments",
    "can_manage_staff",
    "can_delete_records",
    "can_view_feedback",
    "can_view_email_logs",
)

ALL_PERMISSIONS_TRUE = {key: True for key in PORTAL_PERMISSION_KEYS}

DEFAULT_DEPARTMENT_PERMISSIONS = {
    "can_view_queries": True,
    "can_reply_queries": True,
    "can_update_status": True,
    "can_view_director_queries": False,
    "can_manage_departments": False,
    "can_manage_staff": False,
    "can_delete_records": False,
    "can_view_feedback": False,
    "can_view_email_logs": False,
}

DEFAULT_ADMIN_PERMISSIONS = {
    "can_view_queries": True,
    "can_reply_queries": True,
    "can_update_status": True,
    "can_view_director_queries": False,
    "can_manage_departments": True,
    "can_manage_staff": False,
    "can_delete_records": False,
    "can_view_feedback": True,
    "can_view_email_logs": True,
}


def default_permissions_dict():
    return {}


class Department(models.Model):
    code = models.SlugField(max_length=20, unique=True)
    name = models.CharField(max_length=150)
    short_name = models.CharField(max_length=100, blank=True)
    email = models.EmailField(blank=True)
    head = models.CharField(max_length=120, blank=True)
    description = models.TextField(blank=True)
    sla_hours = models.PositiveIntegerField(
        default=24, validators=[MinValueValidator(1), MaxValueValidator(8760)]
    )
    is_active = models.BooleanField(default=True)
    google_sheet_id = models.CharField(
        max_length=120,
        blank=True,
        help_text=(
            "Google Sheet ID (or the full sheet URL, either is accepted when saving) "
            "that every new complaint for this department is also mirrored into."
        ),
    )

    def __str__(self):
        return self.name


class CustomUserManager(UserManager):
    def get_by_natural_key(self, value):
        return self.get(email__iexact=value)

    def create_superuser(self, username, email=None, password=None, **extra_fields):
        extra_fields.setdefault("role", "ADMIN")
        extra_fields.setdefault("permissions", dict(ALL_PERMISSIONS_TRUE))
        return super().create_superuser(username, email, password, **extra_fields)


class User(AbstractUser):
    ROLE_CHOICES = [("ADMIN", "Admin"), ("DEPARTMENT", "Department Staff")]

    email = models.EmailField(unique=True)
    role = models.CharField(max_length=15, choices=ROLE_CHOICES, default="DEPARTMENT")
    department = models.ForeignKey(
        Department, null=True, blank=True, on_delete=models.SET_NULL, related_name="staff"
    )
    allowed_departments = models.ManyToManyField(
        Department, blank=True, related_name="permitted_staff"
    )
    permissions = models.JSONField(default=default_permissions_dict, blank=True)
    is_active = models.BooleanField(default=True)

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["username"]

    objects = CustomUserManager()

    @property
    def is_primary_superuser(self):
        configured = getattr(
            settings, "HARDCODED_SUPERUSER_EMAIL", "vikashmalakar312@gmail.com"
        ).strip().lower()
        return bool(
            self.is_superuser
            or (self.email and configured and self.email.strip().lower() == configured)
        )

    def get_effective_permissions(self):
        if self.is_primary_superuser:
            return dict(ALL_PERMISSIONS_TRUE)

        base = dict(
            DEFAULT_ADMIN_PERMISSIONS
            if self.role == "ADMIN"
            else DEFAULT_DEPARTMENT_PERMISSIONS
        )
        stored = self.permissions if isinstance(self.permissions, dict) else {}
        for key in PORTAL_PERMISSION_KEYS:
            if key in stored:
                base[key] = bool(stored[key])
        return base

    def has_portal_permission(self, permission_key):
        if not self.is_active:
            return False
        if self.is_primary_superuser:
            return True
        return bool(self.get_effective_permissions().get(permission_key, False))

    def get_accessible_department_ids(self):
        ids = set(self.allowed_departments.values_list("id", flat=True))
        if self.department_id:
            ids.add(self.department_id)
        return ids

    def save(self, *args, **kwargs):
        if self.email:
            self.email = self.email.strip().lower()
        configured = getattr(
            settings, "HARDCODED_SUPERUSER_EMAIL", "vikashmalakar312@gmail.com"
        ).strip().lower()
        if self.email and configured and self.email == configured:
            self.role = "ADMIN"
            self.is_superuser = True
            self.is_staff = True
            self.is_active = True
            self.permissions = dict(ALL_PERMISSIONS_TRUE)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.email


class EmailOTP(models.Model):
    email = models.EmailField(db_index=True)
    otp_hash = models.CharField(max_length=64)
    expires_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    verified_at = models.DateTimeField(null=True, blank=True)
    verification_token_hash = models.CharField(max_length=64, blank=True)
    token_expires_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"OTP for {self.email}"


class Complaint(models.Model):
    TYPES = [("NORMAL", "Normal"), ("DIRECTOR", "Directorate")]
    STATUSES = [
        (x, x.replace("_", " ").title())
        for x in [
            "PENDING",
            "IN_REVIEW",
            "IN_PROGRESS",
            "REPLIED",
            "RESOLVED",
            "REOPENED",
            "OVERDUE",
            "REJECTED",
            "CLOSED",
        ]
    ]
    PRIORITIES = [("NORMAL", "Normal"), ("HIGH", "High"), ("URGENT", "Urgent")]

    ticket_id = models.CharField(max_length=20, unique=True, db_index=True, blank=True)
    full_name = models.CharField(max_length=150)
    email = models.EmailField(db_index=True)
    mobile = models.CharField(max_length=25)
    course = models.CharField(max_length=150)
    batch = models.CharField(max_length=50)
    query_type = models.CharField(max_length=10, choices=TYPES, default="NORMAL")
    department = models.ForeignKey(
        Department, null=True, blank=True, on_delete=models.PROTECT, related_name="complaints"
    )
    category = models.CharField(max_length=150)
    priority = models.CharField(max_length=10, choices=PRIORITIES, default="NORMAL")
    subject = models.CharField(max_length=200)
    description = models.TextField()
    attachment = models.FileField(
        upload_to="complaint_attachments/%Y/%m/", null=True, blank=True
    )
    status = models.CharField(max_length=15, choices=STATUSES, default="PENDING")
    deadline = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    reopen_reason = models.TextField(blank=True)

    def new_deadline(self):
        if self.priority == "URGENT":
            hours = 12
        elif self.priority == "HIGH":
            hours = 24
        elif self.department_id and self.department:
            hours = self.department.sla_hours
        else:
            hours = 48
        return timezone.now() + timedelta(hours=hours)

    def save(self, *args, **kwargs):
        if not self.ticket_id:
            alphabet = string.ascii_uppercase + string.digits
            self.ticket_id = "CYB-" + "".join(secrets.choice(alphabet) for _ in range(8))
        if not self.deadline:
            self.deadline = self.new_deadline()
        super().save(*args, **kwargs)

    def __str__(self):
        return self.ticket_id


class Reply(models.Model):
    complaint = models.ForeignKey(Complaint, on_delete=models.CASCADE, related_name="replies")
    author = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    author_name = models.CharField(max_length=150, default="Staff")
    role = models.CharField(max_length=15, default="DEPARTMENT")
    message = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = "replies"
        ordering = ["created_at"]

    def __str__(self):
        return f"Reply by {self.author_name} on {self.complaint}"


class Feedback(models.Model):
    complaint = models.OneToOneField(
        Complaint, on_delete=models.CASCADE, related_name="feedback"
    )
    rating = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(5)]
    )
    comment = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = "feedback"

    def __str__(self):
        return f"{self.complaint}: {self.rating}/5"


class EmailLog(models.Model):
    email = models.EmailField()
    subject = models.CharField(max_length=200)
    purpose = models.CharField(max_length=40, default="GENERAL")
    success = models.BooleanField(default=False)
    error_message = models.CharField(max_length=250, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.purpose} -> {self.email} ({'sent' if self.success else 'failed'})"
