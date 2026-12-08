# EDL Network Management Portal — Ubuntu Server Deployment Guide

> **Important:** Execute these steps carefully on the target Ubuntu Server only after obtaining deployment approval. Do **not** commit populated `.env` files, SSL private keys, or database backups into Git.

---

## 1. Architecture Overview

- **Application Path:** `/opt/edl-portal`
- **Virtual Environment:** `/opt/edl-portal/.venv`
- **WSGI Server:** Gunicorn (`deploy/gunicorn/gunicorn.conf.py`) binding `unix:/run/edl-portal/edl-portal.sock`
- **Process Manager:** `systemd` (`deploy/systemd/edl-portal.service`) running as non-root `edlportal:www-data`
- **Reverse Proxy & TLS:** Nginx (`deploy/nginx/edl-portal.conf`) serving `/static/` and `/media/` directly
- **Database:** PostgreSQL (`edl_network_portal`)

---

## 2. Exact Ubuntu Server Deployment Commands

### Step A: System Packages & Service User

```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y python3 python3-venv python3-dev postgresql postgresql-contrib libpq-dev nginx ufw git sqlite3

sudo useradd --system --home /opt/edl-portal --shell /usr/sbin/nologin edlportal
sudo mkdir -p /opt/edl-portal /opt/edl-portal/media /var/backups/edl-portal
sudo chown -R edlportal:www-data /opt/edl-portal
```

### Step B: PostgreSQL Database Setup

```bash
sudo -u postgres psql <<'SQL'
CREATE USER edl_portal_user WITH PASSWORD 'REPLACE_WITH_STRONG_PASSWORD';
CREATE DATABASE edl_network_portal OWNER edl_portal_user ENCODING 'UTF8';
ALTER ROLE edl_portal_user SET client_encoding TO 'utf8';
ALTER ROLE edl_portal_user SET default_transaction_isolation TO 'read committed';
ALTER ROLE edl_portal_user SET timezone TO 'Asia/Colombo';
GRANT ALL PRIVILEGES ON DATABASE edl_network_portal TO edl_portal_user;
SQL
```

### Step C: Deploy Application Code & Virtual Environment

```bash
# Copy or clone the repository into /opt/edl-portal, then set permissions:
sudo chown -R edlportal:www-data /opt/edl-portal

sudo -u edlportal python3 -m venv /opt/edl-portal/.venv
sudo -u edlportal /opt/edl-portal/.venv/bin/pip install --upgrade pip
sudo -u edlportal /opt/edl-portal/.venv/bin/pip install -r /opt/edl-portal/requirements-prod.txt
```

### Step D: Production Environment Configuration

```bash
sudo cp /opt/edl-portal/.env.production.example /opt/edl-portal/.env
sudo chown edlportal:edlportal /opt/edl-portal/.env
sudo chmod 600 /opt/edl-portal/.env

# Generate a strong secret key and edit /opt/edl-portal/.env:
python3 -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
sudo nano /opt/edl-portal/.env
```

Verify all production values in `/opt/edl-portal/.env`:
- `DJANGO_DEBUG=False`
- `DJANGO_SECRET_KEY=<generated 50+ char key>`
- `DJANGO_ALLOWED_HOSTS=<server domain and/or IP>`
- `DJANGO_CSRF_TRUSTED_ORIGINS=https://<server domain>`
- `DB_ENGINE=postgresql`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST=127.0.0.1`
- `ZABBIX_API_URL`, `ZABBIX_API_TOKEN` (read-only API user)

### Step E: Migrations, Static Files, Superuser & Deployment Check

```bash
cd /opt/edl-portal
sudo -u edlportal /opt/edl-portal/.venv/bin/python manage.py migrate
sudo -u edlportal /opt/edl-portal/.venv/bin/python manage.py collectstatic --noinput
sudo -u edlportal /opt/edl-portal/.venv/bin/python manage.py check --deploy

# Create initial portal administrator (or load approved data fixture)
sudo -u edlportal /opt/edl-portal/.venv/bin/python manage.py createsuperuser
```

### Step F: Configure `systemd` & Gunicorn

```bash
sudo cp /opt/edl-portal/deploy/systemd/edl-portal.service /etc/systemd/system/edl-portal.service
sudo systemctl daemon-reload
sudo systemctl enable --now edl-portal.service
sudo systemctl status edl-portal.service
```

### Step G: TLS Certificate & Nginx Reverse Proxy

1. Update `server_name` and `ssl_certificate` / `ssl_certificate_key` in `/opt/edl-portal/deploy/nginx/edl-portal.conf`.
   - For public DNS names using Let's Encrypt:
     ```bash
     sudo apt install -y certbot python3-certbot-nginx
     sudo certbot --nginx -d portal.edl.example
     ```
   - For internal EDL CA / self-signed LAN certificates:
     ```bash
     sudo openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
       -keyout /etc/ssl/private/edl-portal.key \
       -out /etc/ssl/certs/edl-portal.crt \
       -subj "/C=LK/O=EDL/CN=portal.edl.local"
     sudo chmod 600 /etc/ssl/private/edl-portal.key
     ```
2. Enable the Nginx site:
   ```bash
   sudo cp /opt/edl-portal/deploy/nginx/edl-portal.conf /etc/nginx/sites-available/edl-portal.conf
   sudo ln -s /etc/nginx/sites-available/edl-portal.conf /etc/nginx/sites-enabled/edl-portal.conf
   sudo rm -f /etc/nginx/sites-enabled/default
   sudo nginx -t
   sudo systemctl reload nginx
   ```

### Step H: Firewall (UFW)

```bash
sudo ufw allow OpenSSH
sudo ufw allow 'Nginx Full'   # Ports 80/tcp (redirect/ACME) and 443/tcp (HTTPS)
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw enable
sudo ufw status verbose
```

Keep PostgreSQL (`5432/tcp`) and Gunicorn (`unix:/run/edl-portal/edl-portal.sock`) bound locally—do not expose PostgreSQL externally unless explicitly required with firewall IP allowlisting.

### Step I: Scheduled Backups & Zabbix CLI Sync (Optional)

```bash
sudo chmod 750 /opt/edl-portal/deploy/scripts/backup_db.sh /opt/edl-portal/deploy/scripts/restore_db.sh

# Example root/edlportal cron jobs (sudo crontab -e):
# Nightly database backup at 02:00 AM with 14-day retention
0 2 * * * /opt/edl-portal/deploy/scripts/backup_db.sh /var/backups/edl-portal >> /var/log/edl-backup.log 2>&1

# Optional background Zabbix sync every 2 minutes alongside UI polling
*/2 * * * * /opt/edl-portal/.venv/bin/python /opt/edl-portal/manage.py sync_zabbix >> /var/log/edl-zabbix-sync.log 2>&1
```

---

## 3. Post-Deployment Verification Checklist

1. `sudo systemctl is-active edl-portal` returns `active`.
2. `sudo nginx -t` returns syntax ok.
3. Visit `https://<portal-domain>/` — HTTP redirects to HTTPS (`301`), TLS lock is active, Login screen loads cleanly with static CSS/JS.
4. Sign in as Admin -> inspect Main Menu (`Search`, `Monitor`, `Reports`), Location Map tiles, Monitor Dashboard Zabbix sync, Reports CSV/PDF export, User Management, and Audit Logs.
5. Verify non-Admin roles (`Network Engineer`, `Viewer`) enforce RBAC restrictions.
6. Confirm backup script produces `.dump` + `.sha256` cleanly in `/var/backups/edl-portal/`.
