"""
Waitress WSGI entry point for EDL Network Management Portal on Windows Server.

Loads environment variables from <PROJECT_ROOT>\\.env and serves the common
config.wsgi.application without duplicating application code.
"""

import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from waitress import serve

PROJECT_ROOT = Path(__file__).resolve().parents[3]
BACKEND_DIR = PROJECT_ROOT / 'backend'
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

load_dotenv(PROJECT_ROOT / '.env')
load_dotenv(BACKEND_DIR / '.env')
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

from config.wsgi import application  # noqa: E402


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {'1', 'true', 'yes', 'on'}


def _parse_proxy_headers(raw_value: str) -> set[str]:
    normalized = raw_value.replace(',', ' ')
    return {item.strip().lower() for item in normalized.split() if item.strip()}


def main() -> None:
    host = os.environ.get('WAITRESS_HOST', '127.0.0.1').strip() or '127.0.0.1'
    port = int(os.environ.get('WAITRESS_PORT', '8000'))
    threads = int(os.environ.get('WAITRESS_THREADS', '6'))
    connection_limit = int(os.environ.get('WAITRESS_CONNECTION_LIMIT', '200'))
    channel_timeout = int(os.environ.get('WAITRESS_CHANNEL_TIMEOUT', '60'))

    trusted_proxy = os.environ.get('WAITRESS_TRUSTED_PROXY', '127.0.0.1').strip()
    trusted_proxy_count = max(1, int(os.environ.get('WAITRESS_TRUSTED_PROXY_COUNT', '1')))
    trusted_proxy_headers = _parse_proxy_headers(
        os.environ.get(
            'WAITRESS_TRUSTED_PROXY_HEADERS',
            'x-forwarded-for,x-forwarded-proto,x-forwarded-host,x-forwarded-port',
        )
    )
    clear_untrusted_proxy_headers = _env_bool('WAITRESS_CLEAR_UNTRUSTED_PROXY_HEADERS', default=True)
    url_scheme = os.environ.get('WAITRESS_URL_SCHEME', '').strip().lower()

    serve_kwargs: dict[str, object] = {
        'host': host,
        'port': port,
        'threads': threads,
        'connection_limit': connection_limit,
        'channel_timeout': channel_timeout,
        'clear_untrusted_proxy_headers': clear_untrusted_proxy_headers,
    }
    if trusted_proxy and trusted_proxy.lower() != 'none':
        serve_kwargs['trusted_proxy'] = trusted_proxy
        serve_kwargs['trusted_proxy_count'] = trusted_proxy_count
        if trusted_proxy_headers:
            serve_kwargs['trusted_proxy_headers'] = trusted_proxy_headers
    if url_scheme in {'http', 'https'}:
        serve_kwargs['url_scheme'] = url_scheme

    serve(application, **serve_kwargs)


if __name__ == '__main__':
    main()
