"""
Django settings for EDL Network Management Portal.

Configuration is driven by environment variables (via .env in local development)
and is structured for MongoDB Atlas via django-mongodb-backend, Gunicorn/Waitress,
and Nginx/IIS/Cloudflare Tunnel in production.
"""

import os
import sys
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BASE_DIR.parent
FRONTEND_DIR = PROJECT_ROOT / 'frontend'

load_dotenv(PROJECT_ROOT / '.env')
load_dotenv(BASE_DIR / '.env')


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {'1', 'true', 'yes', 'on'}


def _env_list(name: str, default: str = '') -> list[str]:
    raw = os.environ.get(name, default)
    return [item.strip() for item in raw.split(',') if item.strip()]


SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY', '').strip()
if not SECRET_KEY:
    raise ImproperlyConfigured('DJANGO_SECRET_KEY environment variable must be set.')

DEBUG = _env_bool('DJANGO_DEBUG', default=False)

ALLOWED_HOSTS = _env_list('DJANGO_ALLOWED_HOSTS', '127.0.0.1,localhost')
CSRF_TRUSTED_ORIGINS = _env_list(
    'DJANGO_CSRF_TRUSTED_ORIGINS',
    'http://127.0.0.1:8000,http://localhost:8000',
)

INSTALLED_APPS = [
    'django_mongodb_backend',
    'config.apps.MongoAdminConfig',
    'config.apps.MongoAuthConfig',
    'config.apps.MongoContentTypesConfig',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    # Local portal modules
    'apps.accounts',
    'apps.core',
    'apps.inventory',
    'apps.monitoring',
    'apps.reports',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [FRONTEND_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'
ASGI_APPLICATION = 'config.asgi.application'

# Database configuration: MongoDB Atlas via official django-mongodb-backend
MONGODB_URI = os.environ.get('MONGODB_URI', '').strip()
MONGODB_DB_NAME = os.environ.get('MONGODB_DB_NAME', 'edl_network_portal').strip() or 'edl_network_portal'
MONGODB_TEST_DB_NAME = (
    os.environ.get('MONGODB_TEST_DB_NAME', f'test_{MONGODB_DB_NAME}').strip() or f'test_{MONGODB_DB_NAME}'
)

if not MONGODB_URI and not DEBUG:
    _mgmt_cmd = sys.argv[1] if len(sys.argv) > 1 else ''
    if _mgmt_cmd not in {'makemigrations', 'collectstatic', 'check'}:
        raise ImproperlyConfigured('MONGODB_URI environment variable must be set when DJANGO_DEBUG=False.')

_mongodb_default = {
    'ENGINE': 'django_mongodb_backend',
    'NAME': MONGODB_DB_NAME,
    'HOST': MONGODB_URI or 'mongodb://127.0.0.1:27017',
    'OPTIONS': {
        'serverSelectionTimeoutMS': int(os.environ.get('MONGODB_SERVER_SELECTION_TIMEOUT_MS', '10000')),
        'connectTimeoutMS': int(os.environ.get('MONGODB_CONNECT_TIMEOUT_MS', '10000')),
    },
    'TEST': {
        'NAME': MONGODB_TEST_DB_NAME,
    },
}
if MONGODB_URI and '@' not in MONGODB_URI:
    _mongo_user = os.environ.get('MONGODB_USERNAME', '').strip()
    _mongo_pass = os.environ.get('MONGODB_PASSWORD', '')
    if _mongo_user:
        _mongodb_default['USER'] = _mongo_user
    if _mongo_pass:
        _mongodb_default['PASSWORD'] = _mongo_pass

DATABASES = {
    'default': _mongodb_default,
}

MIGRATION_MODULES = {
    'admin': 'mongo_migrations.admin',
    'auth': 'mongo_migrations.auth',
    'contenttypes': 'mongo_migrations.contenttypes',
}

AUTH_USER_MODEL = 'accounts.User'

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
        'OPTIONS': {'min_length': 10},
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]

LOGIN_URL = 'accounts:login'
LOGIN_REDIRECT_URL = 'core:home'
LOGOUT_REDIRECT_URL = 'accounts:login'

# Internationalization
LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'Asia/Colombo'
USE_I18N = True
USE_TZ = True

# Static and media files
STATIC_URL = '/static/'
STATICFILES_DIRS = [FRONTEND_DIR / 'static']
STATIC_ROOT = PROJECT_ROOT / 'staticfiles'
MEDIA_URL = '/media/'
MEDIA_ROOT = PROJECT_ROOT / 'media'

FILE_UPLOAD_MAX_MEMORY_SIZE = int(os.environ.get('FILE_UPLOAD_MAX_MEMORY_SIZE', str(10 * 1024 * 1024)))
DATA_UPLOAD_MAX_MEMORY_SIZE = int(os.environ.get('DATA_UPLOAD_MAX_MEMORY_SIZE', str(10 * 1024 * 1024)))

DEFAULT_AUTO_FIELD = 'django_mongodb_backend.fields.ObjectIdAutoField'

# Security hardening
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = 'Lax'
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
SESSION_EXPIRE_AT_BROWSER_CLOSE = _env_bool('SESSION_EXPIRE_AT_BROWSER_CLOSE', default=False)
SESSION_COOKIE_AGE = int(os.environ.get('SESSION_COOKIE_AGE', '28800'))  # 8 hours
SECURE_CONTENT_TYPE_NOSNIFF = True
# Send origin-only Referer on cross-origin requests (required by OpenStreetMap tile policy)
SECURE_REFERRER_POLICY = 'strict-origin-when-cross-origin'
X_FRAME_OPTIONS = 'DENY'

if not DEBUG:
    CSRF_COOKIE_SECURE = _env_bool('CSRF_COOKIE_SECURE', default=True)
    SESSION_COOKIE_SECURE = _env_bool('SESSION_COOKIE_SECURE', default=True)
    SECURE_SSL_REDIRECT = _env_bool('SECURE_SSL_REDIRECT', default=True)
    SECURE_REDIRECT_EXEMPT = [r'^health/$']
    SECURE_HSTS_SECONDS = int(os.environ.get('SECURE_HSTS_SECONDS', '31536000'))
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

# Built-in Django admin route control (portal-admin remains enabled with RBAC)
DJANGO_ADMIN_ENABLED = _env_bool('DJANGO_ADMIN_ENABLED', default=DEBUG)
_raw_admin_url = os.environ.get('DJANGO_ADMIN_URL', 'admin/').strip().lstrip('/')
DJANGO_ADMIN_URL = f"{_raw_admin_url.rstrip('/')}/" if _raw_admin_url else 'admin/'

# Login brute-force protection (in-memory/cache-backed; no external packages required)
LOGIN_RATE_LIMIT_ENABLED = _env_bool('LOGIN_RATE_LIMIT_ENABLED', default=True)
LOGIN_RATE_LIMIT_MAX_ATTEMPTS = max(1, int(os.environ.get('LOGIN_RATE_LIMIT_MAX_ATTEMPTS', '5')))
LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS = max(
    LOGIN_RATE_LIMIT_MAX_ATTEMPTS,
    int(os.environ.get('LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS', '15')),
)
LOGIN_RATE_LIMIT_WINDOW_SECONDS = max(60, int(os.environ.get('LOGIN_RATE_LIMIT_WINDOW_SECONDS', '900')))
LOGIN_RATE_LIMIT_TRUST_PROXY = _env_bool('LOGIN_RATE_LIMIT_TRUST_PROXY', default=True)

# Zabbix API configuration (tokens must always come from environment variables)
ZABBIX_API_URL = os.environ.get('ZABBIX_API_URL', '').strip()
ZABBIX_API_TOKEN = os.environ.get('ZABBIX_API_TOKEN', '').strip()
ZABBIX_FRONTEND_URL = os.environ.get('ZABBIX_FRONTEND_URL', '').strip()
ZABBIX_REQUEST_TIMEOUT = int(os.environ.get('ZABBIX_REQUEST_TIMEOUT', '10'))
ZABBIX_VERIFY_SSL = _env_bool('ZABBIX_VERIFY_SSL', default=True)

# Structured logging suitable for systemd/journald and Gunicorn without sensitive payload logging
DJANGO_LOG_LEVEL = os.environ.get('DJANGO_LOG_LEVEL', 'INFO' if DEBUG else 'WARNING').upper()
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'portal': {
            'format': '%(asctime)s [%(levelname)s] %(name)s: %(message)s',
        },
    },
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
            'formatter': 'portal',
        },
    },
    'root': {
        'handlers': ['console'],
        'level': DJANGO_LOG_LEVEL,
    },
    'loggers': {
        'django.security': {
            'handlers': ['console'],
            'level': 'WARNING',
            'propagate': False,
        },
    },
}
