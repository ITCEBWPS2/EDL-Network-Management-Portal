from django.contrib.admin.apps import AdminConfig
from django.contrib.auth.apps import AuthConfig
from django.contrib.contenttypes.apps import ContentTypesConfig


class MongoAdminConfig(AdminConfig):
    """Admin app config configured for MongoDB ObjectId primary keys."""

    default_auto_field = 'django_mongodb_backend.fields.ObjectIdAutoField'


class MongoAuthConfig(AuthConfig):
    """Auth app config configured for MongoDB ObjectId primary keys."""

    default_auto_field = 'django_mongodb_backend.fields.ObjectIdAutoField'


class MongoContentTypesConfig(ContentTypesConfig):
    """ContentTypes app config configured for MongoDB ObjectId primary keys."""

    default_auto_field = 'django_mongodb_backend.fields.ObjectIdAutoField'
