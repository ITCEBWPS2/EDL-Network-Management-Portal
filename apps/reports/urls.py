from django.urls import path

from .views import ReportCSVExportView, ReportDashboardView, ReportPDFExportView, ReportPrintView

app_name = 'reports'

urlpatterns = [
    path('', ReportDashboardView.as_view(), name='dashboard'),
    path('print/', ReportPrintView.as_view(), name='print'),
    path('export/csv/', ReportCSVExportView.as_view(), name='export_csv'),
    path('export/pdf/', ReportPDFExportView.as_view(), name='export_pdf'),
]
