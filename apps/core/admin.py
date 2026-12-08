from django.contrib import admin

from .models import PortalAuditLog


@admin.register(PortalAuditLog)
class PortalAuditLogAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'action', 'actor_username', 'target', 'ip_address')
    list_filter = ('action', 'created_at')
    search_fields = ('actor_username', 'target', 'details', 'ip_address')
    readonly_fields = ('action', 'actor', 'actor_username', 'target', 'ip_address', 'details', 'created_at')
