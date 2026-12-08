from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
from django.dispatch import receiver

from apps.core.audit import record_portal_audit
from apps.core.models import PortalAuditLog


@receiver(user_logged_in)
def log_user_login(sender, request, user, **kwargs):
    record_portal_audit(
        action=PortalAuditLog.Action.LOGIN,
        user=user,
        target=f'User "{user.username}"',
        details=f'Role: {user.display_role}',
        request=request,
    )


@receiver(user_logged_out)
def log_user_logout(sender, request, user, **kwargs):
    if user is None:
        return
    record_portal_audit(
        action=PortalAuditLog.Action.LOGOUT,
        user=user,
        target=f'User "{user.username}"',
        details='Session signed out',
        request=request,
    )


@receiver(user_login_failed)
def log_user_login_failed(sender, credentials, request, **kwargs):
    attempted_username = str((credentials or {}).get('username') or 'unknown')[:150]
    record_portal_audit(
        action=PortalAuditLog.Action.LOGIN_FAILED,
        username=attempted_username,
        target=f'Failed login for "{attempted_username}"',
        details='Invalid credentials submitted (password not logged).',
        request=request,
    )
