from django.urls import path
from rest_framework_simplejwt.views import TokenRefreshView

from . import views

urlpatterns = [
    # Public endpoints
    path("departments/", views.PublicDepartments.as_view(), name="public-departments"),

    # Private attachment download (signed, expiring link)
    path("attachments/<str:token>/", views.AttachmentDownload.as_view(), name="attachment-download"),

    # Student email verification
    path("queries/send-otp/", views.SendOTP.as_view(), name="send-otp"),
    path("queries/verify-otp/", views.VerifyOTP.as_view(), name="verify-otp"),

    # Student complaints
    path("queries/", views.QueryCollection.as_view(), name="query-collection"),
    path("queries/track/<str:ticket_id>/", views.TrackQuery.as_view(), name="track-query"),
    path("queries/<str:ticket_id>/feedback/", views.FeedbackView.as_view(), name="query-feedback"),
    path("queries/<str:ticket_id>/reopen/", views.ReopenView.as_view(), name="reopen-query"),

    # Authentication
    path("auth/login/", views.LoginView.as_view(), name="auth-login"),
    path("auth/refresh/", TokenRefreshView.as_view(), name="auth-refresh"),
    path("auth/me/", views.MeView.as_view(), name="auth-me"),
    path("auth/logout/", views.LogoutView.as_view(), name="auth-logout"),

    # Department dashboard
    path("department/queries/", views.DepartmentQueries.as_view(), name="department-queries"),
    path("department/queries/<str:ticket_id>/reply/", views.DepartmentReply.as_view(), name="department-query-reply"),
    path("department/queries/<str:ticket_id>/status/", views.DepartmentReply.as_view(), name="department-query-status"),

    # Admin dashboard
    path("admin/analytics/", views.AdminAnalytics.as_view(), name="admin-analytics"),
    path("admin/queries/", views.AdminQueries.as_view(), name="admin-queries"),
    path("admin/director-queries/", views.AdminDirectorQueries.as_view(), name="admin-director-queries"),
    path("admin/queries/<str:ticket_id>/reply/", views.AdminReply.as_view(), name="admin-query-reply"),

    # Department management
    path("admin/departments/", views.AdminDepartments.as_view(), name="admin-departments"),
    path("admin/departments/<str:dept_id>/toggle/", views.ToggleDepartment.as_view(), name="admin-toggle-department"),
    path("admin/departments/<str:dept_id>/", views.AdminDepartmentDetail.as_view(), name="admin-department-detail"),

    # Staff & permissions management
    path("admin/staff/", views.AdminStaff.as_view(), name="admin-staff"),
    path("admin/staff/<int:staff_id>/toggle/", views.ToggleStaff.as_view(), name="admin-toggle-staff"),
    path("admin/staff/<int:staff_id>/permissions/", views.StaffPermissionsUpdate.as_view(), name="admin-staff-permissions"),
    path("admin/staff/<int:staff_id>/", views.StaffDelete.as_view(), name="admin-staff-delete"),

    # Feedback and email logs
    path("admin/feedback/", views.AdminFeedback.as_view(), name="admin-feedback"),
    path("admin/email-logs/", views.AdminEmailLogs.as_view(), name="admin-email-logs"),
]
