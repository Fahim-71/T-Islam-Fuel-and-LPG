from rest_framework.permissions import BasePermission

from station.permissions import CASHIER, MANAGER, has_role


class IsStaffRole(BasePermission):
    """Managers and cashiers (superusers count as managers)."""
    message = "Your account has no role at this station."

    def has_permission(self, request, view):
        return has_role(request.user, MANAGER, CASHIER)


class IsManagerRole(BasePermission):
    message = "Only a manager can do this."

    def has_permission(self, request, view):
        return has_role(request.user, MANAGER)
