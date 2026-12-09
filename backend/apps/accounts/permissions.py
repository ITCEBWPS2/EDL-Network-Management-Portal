from functools import wraps

from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.core.exceptions import PermissionDenied


def role_required(*allowed_roles: str):
    """
    Restrict a function-based view to authenticated users holding one of allowed_roles.
    """

    def decorator(view_func):
        @login_required
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            if not request.user.has_any_role(*allowed_roles):
                raise PermissionDenied('You do not have permission to access this resource.')
            return view_func(request, *args, **kwargs)

        return _wrapped

    return decorator


class RoleRequiredMixin(LoginRequiredMixin, UserPassesTestMixin):
    """
    Restrict a class-based view to authenticated users holding one of allowed_roles.
    Unauthenticated users are redirected to login; authenticated users without permission receive 403.
    """

    allowed_roles: tuple[str, ...] = ()

    def test_func(self) -> bool:
        if not self.allowed_roles:
            return True
        return self.request.user.has_any_role(*self.allowed_roles)

    def handle_no_permission(self):
        if self.request.user.is_authenticated:
            raise PermissionDenied('You do not have permission to perform this action.')
        return super().handle_no_permission()
