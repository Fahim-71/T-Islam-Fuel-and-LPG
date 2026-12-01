"""Two roles: Manager (everything) and Cashier (sales, customer payments, read-only lists)."""
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin

MANAGER = "Manager"
CASHIER = "Cashier"


def has_role(user, *roles):
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    return user.groups.filter(name__in=roles).exists()


def is_manager(user):
    return has_role(user, MANAGER)


class RoleRequiredMixin(LoginRequiredMixin, UserPassesTestMixin):
    """Logged-in users must belong to one of `roles`; others get a 403."""

    roles = (MANAGER, CASHIER)

    def test_func(self):
        return has_role(self.request.user, *self.roles)


class ManagerRequiredMixin(RoleRequiredMixin):
    roles = (MANAGER,)
