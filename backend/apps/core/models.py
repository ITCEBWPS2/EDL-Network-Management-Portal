from django.conf import settings
from django.db import models


class PortalAuditLog(models.Model):
    """
    Centralized immutable audit log for authentication, user/role administration,
    inventory changes, Zabbix configuration/mapping changes, and report exports.
    Never stores passwords, API tokens, or sensitive credentials.
    """

    class Action(models.TextChoices):
        LOGIN = 'LOGIN', 'User Login'
        LOGOUT = 'LOGOUT', 'User Logout'
        LOGIN_FAILED = 'LOGIN_FAILED', 'Failed Login Attempt'
        USER_CREATED = 'USER_CREATED', 'User Created'
        USER_UPDATED = 'USER_UPDATED', 'User Updated'
        USER_ROLE_CHANGED = 'USER_ROLE_CHANGED', 'User Role Changed'
        USER_STATUS_CHANGED = 'USER_STATUS_CHANGED', 'User Status Changed'
        USER_PASSWORD_RESET = 'USER_PASSWORD_RESET', 'User Password Reset'
        INVENTORY_CREATED = 'INVENTORY_CREATED', 'Inventory Created'
        INVENTORY_UPDATED = 'INVENTORY_UPDATED', 'Inventory Updated'
        INVENTORY_DELETED = 'INVENTORY_DELETED', 'Inventory Deleted'
        INVENTORY_IMPORTED = 'INVENTORY_IMPORTED', 'Inventory Imported (CSV)'
        INVENTORY_EXPORTED = 'INVENTORY_EXPORTED', 'Inventory Exported (CSV)'
        ZABBIX_SETTINGS_UPDATED = 'ZABBIX_SETTINGS_UPDATED', 'Zabbix Settings Updated'
        HOST_MAPPED = 'HOST_MAPPED', 'Zabbix Host Mapped'
        HOST_UNMAPPED = 'HOST_UNMAPPED', 'Zabbix Host Unmapped'
        ALERT_ACKNOWLEDGED = 'ALERT_ACKNOWLEDGED', 'Alert Acknowledged'
        REPORT_EXPORTED = 'REPORT_EXPORTED', 'Report Exported'

    action = models.CharField(max_length=32, choices=Action.choices, db_index=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='portal_audit_logs',
    )
    actor_username = models.CharField(max_length=150, db_index=True)
    target = models.CharField(max_length=255, db_index=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    details = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Portal Audit Log'
        verbose_name_plural = 'Portal Audit Logs'
        indexes = [
            models.Index(fields=['action', '-created_at'], name='portal_audit_action_idx'),
        ]

    def __str__(self) -> str:
        return f'[{self.action}] {self.target} by {self.actor_username}'
