from django import forms
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.forms import AdminUserCreationForm, UserChangeForm
from django.utils.html import format_html

from .models import Complaint, Department, EmailLog, EmailOTP, Feedback, Reply, User
from .services import attachment_url

admin.site.site_header = "Cybrom Portal Admin"
admin.site.site_title = "Cybrom Portal"
admin.site.index_title = "Manage portal"


class RoleRulesMixin:
    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        others = User.objects.filter(email__iexact=email).exclude(pk=self.instance.pk)
        if others.exists():
            raise forms.ValidationError("A user with this email already exists.")
        return email

    def clean(self):
        data = super().clean()
        if data.get("role") == "DEPARTMENT" and not data.get("department"):
            self.add_error("department", "Department staff need a department.")
        return data


class PortalUserCreationForm(RoleRulesMixin, AdminUserCreationForm):
    class Meta(AdminUserCreationForm.Meta):
        model = User
        fields = ("email", "username", "role", "department")


class PortalUserChangeForm(RoleRulesMixin, UserChangeForm):
    class Meta(UserChangeForm.Meta):
        model = User


@admin.register(User)
class PortalUserAdmin(UserAdmin):
    form = PortalUserChangeForm
    add_form = PortalUserCreationForm
    list_display = ("email", "username", "role", "department", "is_active", "is_superuser")
    list_filter = ("role", "department", "is_active", "is_superuser")
    search_fields = ("email", "username", "first_name", "last_name")
    ordering = ("email",)
    filter_horizontal = ("groups", "user_permissions", "allowed_departments")
    fieldsets = UserAdmin.fieldsets + (
        (
            "Portal access & granular permissions",
            {"fields": ("role", "department", "allowed_departments", "permissions")},
        ),
    )
    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": (
                    "email", "username", "role", "department",
                    "usable_password", "password1", "password2",
                ),
            },
        ),
    )


@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "head", "email", "sla_hours", "is_active")
    list_filter = ("is_active",)
    search_fields = ("name", "code", "head", "email")
    ordering = ("name",)


class ReplyInline(admin.TabularInline):
    model = Reply
    extra = 0
    fields = ("author_name", "role", "message", "created_at")
    readonly_fields = ("created_at",)


class FeedbackInline(admin.StackedInline):
    model = Feedback
    extra = 0


@admin.register(Complaint)
class ComplaintAdmin(admin.ModelAdmin):
    list_display = (
        "ticket_id", "subject", "query_type", "department",
        "status", "priority", "created_at", "deadline",
    )
    list_filter = ("status", "query_type", "priority", "department")
    search_fields = ("ticket_id", "subject", "full_name", "email", "mobile")
    list_select_related = ("department",)
    ordering = ("-created_at",)
    exclude = ("attachment",)
    readonly_fields = ("ticket_id", "attachment_link", "created_at", "updated_at")
    inlines = [ReplyInline, FeedbackInline]

    @admin.display(description="Attachment")
    def attachment_link(self, obj):
        if not obj.pk or not obj.attachment:
            return "-"
        return format_html('<a href="{}" target="_blank">Open file</a>', attachment_url(obj))


@admin.register(Reply)
class ReplyAdmin(admin.ModelAdmin):
    list_display = ("complaint", "author_name", "role", "created_at")
    search_fields = ("complaint__ticket_id", "author_name", "message")
    ordering = ("-created_at",)


@admin.register(Feedback)
class FeedbackAdmin(admin.ModelAdmin):
    list_display = ("complaint", "rating", "comment", "created_at")
    list_filter = ("rating",)
    ordering = ("-created_at",)


class ReadOnlyAdmin(admin.ModelAdmin):
    ordering = ("-created_at",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(EmailLog)
class EmailLogAdmin(ReadOnlyAdmin):
    list_display = ("email", "purpose", "success", "error_message", "created_at")
    list_filter = ("success", "purpose")
    search_fields = ("email", "subject")


@admin.register(EmailOTP)
class EmailOTPAdmin(ReadOnlyAdmin):
    list_display = ("email", "attempts", "verified_at", "expires_at", "created_at")
    search_fields = ("email",)
    exclude = ("otp_hash", "verification_token_hash")
