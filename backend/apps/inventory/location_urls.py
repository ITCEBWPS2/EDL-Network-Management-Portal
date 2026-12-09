from django.urls import path

from .views import LocationMapDataView, LocationMapView, SiteLocationDetailView

app_name = 'locations'

urlpatterns = [
    path('map/', LocationMapView.as_view(), name='map'),
    path('api/sites/', LocationMapDataView.as_view(), name='api_sites'),
    path('<object_id:pk>/', SiteLocationDetailView.as_view(), name='detail'),
]
