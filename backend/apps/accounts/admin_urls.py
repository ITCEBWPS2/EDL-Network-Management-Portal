from django.urls import path

from .views import (
    PortalAuditLogListView,
    PortalUserCreateView,
    PortalUserDeleteView,
    PortalUserListView,
    PortalUserPasswordResetView,
    PortalUserToggleActiveView,
    PortalUserUpdateView,
)

app_name = 'portal_admin'

urlpatterns = [
    path('users/', PortalUserListView.as_view(), name='user_list'),
    path('users/add/', PortalUserCreateView.as_view(), name='user_create'),
    path('users/<object_id:pk>/edit/', PortalUserUpdateView.as_view(), name='user_edit'),
    path('users/<object_id:pk>/toggle-active/', PortalUserToggleActiveView.as_view(), name='user_toggle_active'),
    path('users/<object_id:pk>/delete/', PortalUserDeleteView.as_view(), name='user_delete'),
    path('users/<object_id:pk>/password/', PortalUserPasswordResetView.as_view(), name='user_password'),
    path('audit-logs/', PortalAuditLogListView.as_view(), name='audit_logs'),
]
