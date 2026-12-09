from django.urls import path

from .views import HealthCheckView, HomeMenuView

app_name = 'core'

urlpatterns = [
    path('health/', HealthCheckView.as_view(), name='health'),
    path('', HomeMenuView.as_view(), name='home'),
]
