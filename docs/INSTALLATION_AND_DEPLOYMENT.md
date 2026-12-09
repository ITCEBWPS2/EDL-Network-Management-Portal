# EDL Network Management Portal — Installation & Deployment Guide

> **Security Notice:** Never store real `DJANGO_SECRET_KEY` values, database passwords, or `ZABBIX_API_TOKEN` secrets in source code, documentation, or Git commits. All examples below use placeholders.

---

## 1. Prerequisites

### Local Development
- Python 3.12+ (project verified on Python 3.14)
- `pip` and Python `venv` module
- SQLite 3 (included with Python)

### Ubuntu Server Production (22.04 LTS / 24.04 LTS)
- System packages: `python3`, `python3-venv`, `python3-dev`, `postgresql`, `postgresql-contrib`, `libpq-dev`, `nginx`, `ufw`, `sqlite3`, `git`
- Application dependencies: [backend/requirements.txt](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/backend/requirements.txt) + [backend/requirements-prod.txt](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/backend/requirements-prod.txt) (adds `gunicorn>=23.0,<24.0`)

---

## 2. Local Development Setup

### 2.1 Virtual Environment & Dependencies

```bash
cd /path/to/EDL
python3 -m venv .venv
source .venv/bin/activate          # Linux / macOS
# .\.venv\Scripts\Activate.ps1    # Windows PowerShell

pip install --upgrade pip
pip install -r backend/requirements.txt
```

### 2.2 Environment Variables (`.env`)

Copy [`.env.example`](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/.env.example) to `.env` and set a randomly generated `DJANGO_SECRET_KEY`:

```bash
cp .env.example .env
python3 -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```

Key development variables:
- `DJANGO_SECRET_KEY=<generated-random-string>` *(required; app raises `ImproperlyConfigured` if empty)*
- `DJANGO_DEBUG=True` *(local dev only)*
- `DJANGO_ALLOWED_HOSTS=127.0.0.1,localhost`
- `DJANGO_CSRF_TRUSTED_ORIGINS=http://127.0.0.1:8000,http://localhost:8000`
- `DB_ENGINE=sqlite3`
- `DB_NAME=db.sqlite3`
- `ZABBIX_API_URL=http://<zabbix-host>/api_jsonrpc.php` *(optional if running offline)*
- `ZABBIX_API_TOKEN=<read-only-api-token>`
- `ZABBIX_REQUEST_TIMEOUT=10`
- `ZABBIX_VERIFY_SSL=True`

### 2.3 Migrations, Admin Creation & Development Server

```bash
python backend/manage.py migrate
python backend/manage.py check
python backend/manage.py createsuperuser
# Optional sample dataset:
python backend/manage.py load_sample_inventory
# Optional manual Zabbix sync:
python backend/manage.py sync_zabbix

python backend/manage.py runserver 127.0.0.1:8000
```

Access the portal at `http://127.0.0.1:8000/`.

---

## 3. Ubuntu Server Production Deployment Preparation

All production templates are prepared under [`deploy/`](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/deploy/nginx/edl-portal.conf) and [`.env.production.example`](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/.env.production.example).

### 3.1 System User & PostgreSQL Database

```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y python3 python3-venv python3-dev postgresql postgresql-contrib libpq-dev nginx ufw git sqlite3

sudo useradd --system --home /opt/edl-portal --shell /usr/sbin/nologin edlportal
sudo mkdir -p /opt/edl-portal /opt/edl-portal/media /var/backups/edl-portal

sudo -u postgres psql <<'SQL'
CREATE USER edl_portal_user WITH PASSWORD 'CHANGE-ME-STRONG-PASSWORD';
CREATE DATABASE edl_network_portal OWNER edl_portal_user ENCODING 'UTF8';
ALTER ROLE edl_portal_user SET client_encoding TO 'utf8';
ALTER ROLE edl_portal_user SET default_transaction_isolation TO 'read committed';
ALTER ROLE edl_portal_user SET timezone TO 'Asia/Colombo';
GRANT ALL PRIVILEGES ON DATABASE edl_network_portal TO edl_portal_user;
SQL
```

### 3.2 Virtual Environment, `.env`, Migrations & Static Collection

```bash
sudo chown -R edlportal:www-data /opt/edl-portal
sudo -u edlportal python3 -m venv /opt/edl-portal/.venv
sudo -u edlportal /opt/edl-portal/.venv/bin/pip install --upgrade pip
sudo -u edlportal /opt/edl-portal/.venv/bin/pip install -r /opt/edl-portal/backend/requirements-prod.txt

sudo cp /opt/edl-portal/.env.production.example /opt/edl-portal/.env
sudo chown edlportal:edlportal /opt/edl-portal/.env
sudo chmod 600 /opt/edl-portal/.env
# Edit /opt/edl-portal/.env: set DJANGO_DEBUG=False, DJANGO_SECRET_KEY, MONGODB_URI, MONGODB_DB_NAME, ALLOWED_HOSTS, CSRF_TRUSTED_ORIGINS, ZABBIX_*

cd /opt/edl-portal
sudo -u edlportal /opt/edl-portal/.venv/bin/python backend/manage.py migrate
sudo -u edlportal /opt/edl-portal/.venv/bin/python backend/manage.py collectstatic --noinput
sudo -u edlportal /opt/edl-portal/.venv/bin/python backend/manage.py check --deploy
sudo -u edlportal /opt/edl-portal/.venv/bin/python backend/manage.py createsuperuser
```

### 3.3 Gunicorn (`deploy/gunicorn/gunicorn.conf.py`) & `systemd` (`deploy/systemd/edl-portal.service`)

Gunicorn binds to `unix:/run/edl-portal/edl-portal.sock` with worker count computed from CPU cores (`2..8` sync workers), 60s timeout, and stdout/stderr logging to `journald`.

```bash
sudo cp /opt/edl-portal/deploy/systemd/edl-portal.service /etc/systemd/system/edl-portal.service
sudo systemctl daemon-reload
sudo systemctl enable --now edl-portal.service
sudo systemctl status edl-portal.service
```

### 3.4 Nginx (`deploy/nginx/edl-portal.conf`) & HTTPS / Firewall

Nginx terminates TLS, redirects HTTP (`80`) to HTTPS (`443`), serves `/static/` and `/media/`, applies `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy: strict-origin-when-cross-origin`, HSTS, `client_max_body_size 10M;`, and proxies dynamic traffic to `unix:/run/edl-portal/edl-portal.sock`.

```bash
# Install Certbot (for public DNS) OR place internal EDL CA certs at:
# /etc/ssl/certs/edl-portal.crt and /etc/ssl/private/edl-portal.key

sudo cp /opt/edl-portal/deploy/nginx/edl-portal.conf /etc/nginx/sites-available/edl-portal.conf
sudo ln -s /etc/nginx/sites-available/edl-portal.conf /etc/nginx/sites-enabled/edl-portal.conf
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t
sudo systemctl reload nginx

# UFW Firewall
sudo ufw allow OpenSSH
sudo ufw allow 'Nginx Full'
sudo ufw default deny incoming
sudo ufw enable
```

---

## 4. Database Backup & Restore

Production scripts are provided in [`deploy/scripts/backup_db.sh`](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/deploy/scripts/backup_db.sh) and [`deploy/scripts/restore_db.sh`](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/deploy/scripts/restore_db.sh):
- Backups use `pg_dump --format=custom --compress=9` (PostgreSQL) or online `sqlite3 .backup` + `gzip -9` (SQLite) and generate `.sha256` verification checksums with 14-day retention.
- Restores stop `edl-portal.service`, verify SHA-256 checksums, restore atomically (`pg_restore` / `PRAGMA integrity_check`), and confirm `manage.py migrate --check`.

---

## 5. Troubleshooting Common Errors

| Symptom | Likely Cause | Resolution |
| --- | --- | --- |
| `ImproperlyConfigured: DJANGO_SECRET_KEY environment variable must be set` | Missing `.env` or empty `DJANGO_SECRET_KEY` | Populate `DJANGO_SECRET_KEY` in `.env` and restart service/terminal. |
| Browser infinite redirect to HTTPS locally | `DJANGO_DEBUG=False` while testing `runserver` over HTTP | Keep `DJANGO_DEBUG=True` in local dev `.env`, or serve behind TLS Nginx in production. |
| `403 Forbidden` CSRF verification failed on login/POST | Domain missing from `DJANGO_CSRF_TRUSTED_ORIGINS` or Nginx missing `X-Forwarded-Proto` | Add `https://<domain>` to `DJANGO_CSRF_TRUSTED_ORIGINS` and verify Nginx proxy headers. |
| Nginx `502 Bad Gateway` | Gunicorn service stopped or socket permission issue | Run `sudo journalctl -u edl-portal -n 100` and verify `ls -la /run/edl-portal/edl-portal.sock`. |
| Static CSS/JS missing in production | `collectstatic` not run or wrong Nginx `/static/` path | Run `manage.py collectstatic --noinput` and check `/opt/edl-portal/staticfiles/`. |
| Location Map tiles blank | Strict `no-referrer` blocked OSM or client offline | Preserve `SECURE_REFERRER_POLICY = 'strict-origin-when-cross-origin'` and browser internet access. |
| Zabbix dashboard `Authentication Failed` / `Server Unavailable` | Bad token, unreachable Zabbix URL, or TLS mismatch | Check `ZABBIX_API_URL`, read-only token, network firewall, and `ZABBIX_VERIFY_SSL`. |
