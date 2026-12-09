"""
Root URL configuration for EDL Network Management Portal.
"""

from django.conf import settings
from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path('accounts/', include('apps.accounts.urls', namespace='accounts')),
    path('portal-admin/', include('apps.accounts.admin_urls', namespace='portal_admin')),
    path('search/', include('apps.inventory.urls', namespace='inventory')),
    path('inventory/', include('apps.inventory.management_urls', namespace='inventory_manage')),
    path('locations/', include('apps.inventory.location_urls', namespace='locations')),
    path('monitor/', include('apps.monitoring.urls', namespace='monitoring')),
    path('reports/', include('apps.reports.urls', namespace='reports')),
    path('', include('apps.core.urls', namespace='core')),
]

if getattr(settings, 'DJANGO_ADMIN_ENABLED', False):
    urlpatterns.insert(0, path(getattr(settings, 'DJANGO_ADMIN_URL', 'admin/'), admin.site.urls))
