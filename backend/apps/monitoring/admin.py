from django.contrib import admin

from .models import (
    AlertNotificationSettings,
    DeviceInventory,
    NetworkAlert,
    NotificationPreference,
    UserAlertNotification,
    ZabbixHost,
    ZabbixHostMapping,
    ZabbixProblem,
    ZabbixSyncStatus,
)


@admin.register(ZabbixHost)
class ZabbixHostAdmin(admin.ModelAdmin):
    list_display = (
        'display_name',
        'host_code',
        'primary_ip',
        'device_type',
        'connectivity_status',
        'availability',
        'monitoring_status',
        'active_problem_count',
        'last_check_at',
        'last_synced_at',
    )
    list_filter = ('device_type', 'connectivity_status', 'availability', 'monitoring_status')
    search_fields = ('display_name', 'host_code', 'primary_ip', 'zabbix_host_id')


@admin.register(ZabbixProblem)
class ZabbixProblemAdmin(admin.ModelAdmin):
    list_display = ('occurred_at', 'severity', 'zabbix_host', 'name', 'acknowledged')
    list_filter = ('severity', 'acknowledged')
    search_fields = ('name', 'zabbix_host__display_name', 'event_id')


@admin.register(ZabbixHostMapping)
class ZabbixHostMappingAdmin(admin.ModelAdmin):
    list_display = ('zabbix_host', 'device_type', 'site_location', 'inventory_record', 'mapped_by', 'updated_at')
    list_select_related = ('zabbix_host', 'site_location', 'inventory_record')
    list_filter = ('device_type',)
    search_fields = ('zabbix_host__display_name', 'site_location__site_name', 'site_location__division')


@admin.register(ZabbixSyncStatus)
class ZabbixSyncStatusAdmin(admin.ModelAdmin):
    list_display = ('synced_at', 'status', 'api_version', 'total_hosts', 'available_hosts', 'unavailable_hosts', 'problem_count')
    list_filter = ('status',)


@admin.register(NetworkAlert)
class NetworkAlertAdmin(admin.ModelAdmin):
    list_display = (
        'detected_at',
        'device_name',
        'ip_address',
        'alert_category',
        'severity',
        'status',
        'is_acknowledged',
        'resolved_at',
    )
    list_filter = ('status', 'alert_category', 'severity', 'is_acknowledged')
    search_fields = ('device_name', 'ip_address', 'problem_description', 'zabbix_event_id')


@admin.register(UserAlertNotification)
class UserAlertNotificationAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'user', 'notification_type', 'alert', 'is_read', 'popup_delivered')
    list_filter = ('notification_type', 'is_read', 'popup_delivered')
    search_fields = ('user__username', 'alert__device_name', 'alert__problem_description')


@admin.register(NotificationPreference)
class NotificationPreferenceAdmin(admin.ModelAdmin):
    list_display = ('user', 'sound_enabled', 'popup_enabled', 'updated_at')


@admin.register(AlertNotificationSettings)
class AlertNotificationSettingsAdmin(admin.ModelAdmin):
    list_display = ('auto_poll_enabled', 'poll_interval_seconds', 'critical_min_severity', 'default_sound_enabled', 'updated_at')


@admin.register(DeviceInventory)
class DeviceInventoryAdmin(admin.ModelAdmin):
    list_display = ('device_name', 'device_type', 'ip_address', 'site_location', 'inventory_record', 'zabbix_host', 'updated_at')
    list_filter = ('device_type',)
    search_fields = ('device_name', 'ip_address', 'site_location__site_name')
