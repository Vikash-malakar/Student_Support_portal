from rest_framework.permissions import BasePermission


class IsAdminUserRole(BasePermission):
    def has_permission(self, request, view):
        user = request.user
        return bool(
            user
            and user.is_authenticated
            and user.is_active
            and (user.role == "ADMIN" or user.is_primary_superuser)
        )


class IsPrimarySuperuser(BasePermission):
    def has_permission(self, request, view):
        user = request.user
        return bool(
            user
            and user.is_authenticated
            and user.is_active
            and user.is_primary_superuser
        )


class IsDepartmentStaff(BasePermission):
    def has_permission(self, request, view):
        user = request.user
        return bool(
            user
            and user.is_authenticated
            and user.is_active
            and user.role == "DEPARTMENT"
            and bool(user.get_accessible_department_ids())
        )


class IsStaffOrAdmin(BasePermission):
    def has_permission(self, request, view):
        user = request.user
        if not (user and user.is_authenticated and user.is_active):
            return False
        if user.role == "ADMIN" or user.is_primary_superuser:
            return True
        return bool(
            user.role == "DEPARTMENT" and bool(user.get_accessible_department_ids())
        )


def require_portal_permission(permission_key):
    """Factory returning a DRF permission class enforcing a granular portal permission."""

    class GranularPortalPermission(BasePermission):
        message = f"You do not have permission ({permission_key}) to perform this action."

        def has_permission(self, request, view):
            user = request.user
            return bool(
                user
                and user.is_authenticated
                and user.is_active
                and user.has_portal_permission(permission_key)
            )

    GranularPortalPermission.__name__ = f"Has_{permission_key}"
    return GranularPortalPermission
