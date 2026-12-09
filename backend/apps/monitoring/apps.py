from django.apps import AppConfig


class MonitoringConfig(AppConfig):
    default_auto_field = 'django_mongodb_backend.fields.ObjectIdAutoField'
    name = 'apps.monitoring'
    verbose_name = 'Zabbix Network Monitoring'
