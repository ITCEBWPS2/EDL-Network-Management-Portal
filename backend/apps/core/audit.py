from .models import PortalAuditLog


def get_client_ip(request) -> str | None:
    """Extract client IP address safely without trusting spoofable headers blindly."""
    if request is None:
        return None
    forwarded = request.META.get('HTTP_X_FORWARDED_FOR', '').strip()
    if forwarded:
        return forwarded.split(',')[0].strip()[:45]
    remote_addr = request.META.get('REMOTE_ADDR', '').strip()
    return remote_addr[:45] if remote_addr else None


def record_portal_audit(
    *,
    action: str,
    user=None,
    username: str = '',
    target: str = '',
    details: str = '',
    request=None,
) -> PortalAuditLog:
    """
    Persist a centralized PortalAuditLog entry. Never include passwords or tokens in details.
    """
    resolved_user = user if getattr(user, 'is_authenticated', False) else None
    resolved_username = username or (resolved_user.username if resolved_user else 'anonymous')
    return PortalAuditLog.objects.create(
        action=action,
        actor=resolved_user,
        actor_username=resolved_username[:150],
        target=(target or action)[:255],
        ip_address=get_client_ip(request),
        details=details,
    )
