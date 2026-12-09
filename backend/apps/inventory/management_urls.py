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
    path('<object_id:pk>/', InventoryDetailView.as_view(), name='detail'),
    path('<object_id:pk>/edit/', InventoryUpdateView.as_view(), name='update'),
    path('<object_id:pk>/delete/', InventoryDeleteView.as_view(), name='delete'),
]
