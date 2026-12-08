from django.urls import path

from .views import (
    InventoryAuditLogListView,
    InventoryCreateView,
    InventoryCSVExportView,
    InventoryCSVImportView,
    InventoryCSVTemplateView,
    InventoryDeleteView,
    InventoryDetailView,
    InventoryListView,
    InventoryUpdateView,
)

app_name = 'inventory_manage'

urlpatterns = [
    path('', InventoryListView.as_view(), name='list'),
    path('add/', InventoryCreateView.as_view(), name='create'),
    path('import/', InventoryCSVImportView.as_view(), name='import_csv'),
    path('import/template/', InventoryCSVTemplateView.as_view(), name='import_template'),
    path('export/', InventoryCSVExportView.as_view(), name='export_csv'),
    path('audit/', InventoryAuditLogListView.as_view(), name='audit_log'),
    path('<int:pk>/', InventoryDetailView.as_view(), name='detail'),
    path('<int:pk>/edit/', InventoryUpdateView.as_view(), name='update'),
    path('<int:pk>/delete/', InventoryDeleteView.as_view(), name='delete'),
]
