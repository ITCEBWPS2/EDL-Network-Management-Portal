from django.urls import path

from .views import (
    AlertAcknowledgeView,
    AlertDetailView,
    AlertHistoryView,
    AlertSettingsView,
    DeviceInventoryCreateView,
    DeviceInventoryDeleteView,
    DeviceInventoryUpdateView,
    MonitorDashboardView,
    MonitorHostDetailView,
    MonitorRefreshView,
    NotificationFeedAPIView,
    NotificationMarkAllReadView,
    NotificationMarkReadView,
    NotificationPopupDeliveredView,
    NotificationPreferenceUpdateView,
    ZabbixHostDeviceTypeView,
    ZabbixHostMappingView,
    ZabbixHostUnmapView,
)

app_name = 'monitoring'

urlpatterns = [
    path('', MonitorDashboardView.as_view(), name='dashboard'),
    path('refresh/', MonitorRefreshView.as_view(), name='refresh'),
    path('devices/add/', DeviceInventoryCreateView.as_view(), name='device_create'),
    path('devices/<object_id:pk>/edit/', DeviceInventoryUpdateView.as_view(), name='device_edit'),
    path('devices/<object_id:pk>/delete/', DeviceInventoryDeleteView.as_view(), name='device_delete'),
    path('hosts/<object_id:pk>/', MonitorHostDetailView.as_view(), name='host_detail'),
    path('hosts/<object_id:pk>/map/', ZabbixHostMappingView.as_view(), name='host_map'),
    path('hosts/<object_id:pk>/device-type/', ZabbixHostDeviceTypeView.as_view(), name='host_device_type'),
    path('hosts/<object_id:pk>/unmap/', ZabbixHostUnmapView.as_view(), name='host_unmap'),
    path('alerts/', AlertHistoryView.as_view(), name='alert_history'),
    path('alerts/settings/', AlertSettingsView.as_view(), name='alert_settings'),
    path('alerts/<object_id:pk>/', AlertDetailView.as_view(), name='alert_detail'),
    path('alerts/<object_id:pk>/acknowledge/', AlertAcknowledgeView.as_view(), name='alert_acknowledge'),
    path('api/notifications/', NotificationFeedAPIView.as_view(), name='notification_feed'),
    path('api/notifications/read-all/', NotificationMarkAllReadView.as_view(), name='notification_read_all'),
    path('api/notifications/popups-delivered/', NotificationPopupDeliveredView.as_view(), name='notification_popup_delivered'),
    path('api/notifications/preferences/', NotificationPreferenceUpdateView.as_view(), name='notification_preferences'),
    path('api/notifications/<object_id:pk>/read/', NotificationMarkReadView.as_view(), name='notification_read'),
]
