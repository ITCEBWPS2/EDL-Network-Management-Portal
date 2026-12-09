# EDL Network Management Portal — Installation & Environment Configuration Guide

## 1. System Prerequisites

### Development / Staging
- Python 3.12+ (tested on Python 3.14)
- `pip` and `venv`
- Git
- SQLite 3 (bundled with Python) or PostgreSQL 15+

### Ubuntu Production Target
- Ubuntu Server 22.04 LTS or 24.04 LTS
- Python 3 (`python3-venv`, `python3-dev`)
- PostgreSQL (`postgresql`, `postgresql-contrib`, `libpq-dev`)
- Nginx (`nginx`)
- `sqlite3` CLI (for optional SQLite backup checks)

---

## 2. Local / Development Installation

```bash
# 1. Clone or unpack project directory
cd /path/to/EDL

# 2. Create and activate Python virtual environment
python3 -m venv .venv
source .venv/bin/activate        # Linux / macOS
# .\.venv\Scripts\Activate.ps1  # Windows PowerShell

# 3. Install dependencies
pip install --upgrade pip
pip install -r backend/requirements.txt

# 4. Copy environment template and configure secrets
cp .env.example .env

# 5. Apply database migrations and verify Django configuration
python backend/manage.py migrate
python backend/manage.py check

# 6. Create an Admin superuser (if bootstrapping a fresh database)
python backend/manage.py createsuperuser

# 7. Optional: load demo inventory data for evaluation
python backend/manage.py load_sample_inventory

# 8. Start development server
python backend/manage.py runserver
```

> **Note:** On Windows, keep `DJANGO_DEBUG=True` in local `.env` when running `python manage.py runserver` over HTTP. Never use `DJANGO_DEBUG=True` on production servers.

---

## 3. Environment Configuration Reference

All sensitive configuration values are read from environment variables (or `.env` via `python-dotenv` in `backend/config/settings.py`). Never commit `.env` files to source control. Templates are provided in `.env.example` (development) and `.env.production.example` (Ubuntu production).

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `DJANGO_SECRET_KEY` | **Yes** | *(none — raises `ImproperlyConfigured`)* | Cryptographically random 50+ character Django secret key. |
| `DJANGO_DEBUG` | Yes (set `False` in prod) | `False` | Enables/disables debug pages and triggers production HTTPS/cookie hardening when `False`. |
| `DJANGO_ALLOWED_HOSTS` | **Yes** | `127.0.0.1,localhost` | Comma-separated hostnames/IPs served by Django (e.g., `portal.edl.local,10.10.1.50`). |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | **Yes (HTTPS)** | `http://127.0.0.1:8000,http://localhost:8000` | Comma-separated scheme+host origins for CSRF checks (e.g., `https://portal.edl.local`). |
| `DB_ENGINE` | Yes | `sqlite3` | `postgresql` for production; `sqlite3` for local development. |
| `DB_NAME` | Yes | `db.sqlite3` | PostgreSQL database name or path to SQLite file. |
| `DB_USER` | PostgreSQL | `""` | PostgreSQL role username. |
| `DB_PASSWORD` | PostgreSQL | `""` | PostgreSQL role password. |
| `DB_HOST` | PostgreSQL | `127.0.0.1` | PostgreSQL hostname or socket directory. |
| `DB_PORT` | PostgreSQL | `5432` | PostgreSQL TCP port. |
| `DB_CONN_MAX_AGE` | PostgreSQL | `60` | Persistent DB connection lifetime in seconds (`CONN_HEALTH_CHECKS=True`). |
| `SESSION_COOKIE_AGE` | Optional | `28800` | Idle/session lifetime in seconds (default 8 hours). |
| `SESSION_EXPIRE_AT_BROWSER_CLOSE` | Optional | `False` | Expire user sessions immediately when browser closes. |
| `SECURE_SSL_REDIRECT` | When `DEBUG=False` | `True` | Redirect HTTP requests to HTTPS inside Django (keep `True` behind TLS Nginx). |
| `SECURE_HSTS_SECONDS` | When `DEBUG=False` | `31536000` | HSTS max-age header duration in seconds (1 year). |
| `FILE_UPLOAD_MAX_MEMORY_SIZE` | Optional | `10485760` | Maximum uploaded file memory threshold (10 MB; CSV import enforces 5 MB). |
| `DATA_UPLOAD_MAX_MEMORY_SIZE` | Optional | `10485760` | Maximum POST body size (10 MB). |
| `DJANGO_LOG_LEVEL` | Optional | `INFO` (dev) / `WARNING` (prod) | Logging verbosity sent to stdout/stderr (`journald` under systemd). |
| `ZABBIX_API_URL` | Zabbix | `""` | Zabbix JSON-RPC URL (`https://zabbix.edl.local/api_jsonrpc.php`). |
| `ZABBIX_API_TOKEN` | Zabbix | `""` | Read-only Zabbix API Bearer token. Never placed in JS, templates, or logs. |
| `ZABBIX_REQUEST_TIMEOUT` | Zabbix | `10` | HTTP request timeout in seconds for Zabbix API calls. |
| `ZABBIX_VERIFY_SSL` | Zabbix | `True` | Verify TLS certificates when connecting to Zabbix API. |

---

## 4. Generating Strong Secrets

Generate `DJANGO_SECRET_KEY` on Linux/macOS/Windows using Django's cryptographic utility:

```bash
python3 -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```
