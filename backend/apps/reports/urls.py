from django.urls import path
from django.views.generic import RedirectView

from .views import (
    DeviceConnectivityCSVExportView,
    DeviceConnectivityPDFExportView,
    DeviceConnectivityPrintView,
    DeviceConnectivityReportView,
)

app_name = 'reports'

urlpatterns = [
    path('', DeviceConnectivityReportView.as_view(), name='dashboard'),
    path('print/', DeviceConnectivityPrintView.as_view(), name='print'),
    path('export/csv/', DeviceConnectivityCSVExportView.as_view(), name='export_csv'),
    path('export/pdf/', DeviceConnectivityPDFExportView.as_view(), name='export_pdf'),
    # Preserve old /reports/devices/ bookmarks safely via redirect to unified /reports/
    path(
        'devices/',
        RedirectView.as_view(pattern_name='reports:dashboard', permanent=False, query_string=True),
        name='devices',
    ),
    path(
        'devices/print/',
        RedirectView.as_view(pattern_name='reports:print', permanent=False, query_string=True),
        name='devices_print',
    ),
    path(
        'devices/export/csv/',
        RedirectView.as_view(pattern_name='reports:export_csv', permanent=False, query_string=True),
        name='devices_export_csv',
    ),
    path(
        'devices/export/pdf/',
        RedirectView.as_view(pattern_name='reports:export_pdf', permanent=False, query_string=True),
        name='devices_export_pdf',
    ),
]
