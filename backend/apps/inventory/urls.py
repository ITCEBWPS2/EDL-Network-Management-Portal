from django.urls import path

from .views import NetworkDetailView, NetworkSearchView

app_name = 'inventory'

urlpatterns = [
    path('', NetworkSearchView.as_view(), name='search'),
    path('<object_id:pk>/', NetworkDetailView.as_view(), name='detail'),
]
