from django.apps import AppConfig


class AccountsConfig(AppConfig):
    default_auto_field = 'django_mongodb_backend.fields.ObjectIdAutoField'
    name = 'apps.accounts'
    verbose_name = 'Authentication & Access Control'

    def ready(self):
        from . import signals  # noqa: F401
