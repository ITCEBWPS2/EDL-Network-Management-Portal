from django.contrib import admin

from .models import InventoryAuditLog, NetworkInventory, SiteLocation


@admin.register(SiteLocation)
class SiteLocationAdmin(admin.ModelAdmin):
    list_display = ('site_name', 'division', 'area_office', 'district', 'latitude', 'longitude', 'updated_at')
    list_filter = ('division', 'area_office', 'district')
    search_fields = ('site_name', 'division', 'area_office', 'district', 'full_address')
    readonly_fields = ('created_at', 'updated_at')


@admin.register(NetworkInventory)
class NetworkInventoryAdmin(admin.ModelAdmin):
    list_display = (
        'site_name',
        'connection_name',
        'ip_range',
        'gateway_ip',
        'division',
        'area_office',
        'district',
        'provider',
        'connection_type',
        'is_sample',
    )
    list_select_related = ('site_location',)
    list_filter = ('division', 'area_office', 'district', 'provider', 'connection_type', 'ip_version', 'is_sample')
    search_fields = (
        'division',
        'area_office',
        'district',
        'site_name',
        'connection_name',
        'provider',
        'provider_sdwan_serial_number',
        'ip_range',
        'gateway_ip',
        'address',
    )
    readonly_fields = ('ip_version', 'prefix_length', 'created_at', 'updated_at')


@admin.register(InventoryAuditLog)
class InventoryAuditLogAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'action', 'record_summary', 'username_snapshot')
    list_filter = ('action', 'created_at')
    search_fields = ('record_summary', 'username_snapshot', 'details')
    readonly_fields = (
        'action',
        'inventory_record',
        'record_id_snapshot',
        'record_summary',
        'performed_by',
        'username_snapshot',
        'details',
        'created_at',
    )
