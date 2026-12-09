# EDL Network Management Portal — Ubuntu Server Deployment Guide

> **Important:** Execute these steps carefully on the target Ubuntu Server only after obtaining deployment approval. Do **not** commit populated `.env` files, SSL private keys, or database backups into Git.

---

## 1. Architecture Overview

- **Application Path:** `/opt/edl-portal`
- **Virtual Environment:** `/opt/edl-portal/.venv`
- **WSGI Server:** Gunicorn (`deploy/gunicorn/gunicorn.conf.py`) binding `unix:/run/edl-portal/edl-portal.sock`
- **Process Manager:** `systemd` (`deploy/systemd/edl-portal.service`) running as non-root `edlportal:www-data`
- **Reverse Proxy & TLS:** Nginx (`deploy/nginx/edl-portal.conf`) serving `/static/` and `/media/` directly
- **Database:** MongoDB Atlas via `django-mongodb-backend` (`MONGODB_DB_NAME=edl_network_portal`)

---

## 2. Exact Ubuntu Server Deployment Commands

### Step A: System Packages & Service User

```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y python3 python3-venv python3-dev nginx ufw git mongodb-database-tools

sudo useradd --system --home /opt/edl-portal --shell /usr/sbin/nologin edlportal
sudo mkdir -p /opt/edl-portal /opt/edl-portal/media /var/backups/edl-portal
sudo chown -R edlportal:www-data /opt/edl-portal
```

### Step B: MongoDB Atlas Setup

In MongoDB Atlas:
1. Add the Ubuntu server's outbound IP to **Network Access → IP Access List**.
2. Create a dedicated database user with `readWrite` privileges scoped to the **`edl_network_portal`** database only.
3. Obtain the `mongodb+srv://` connection string for `MONGODB_URI` in `/opt/edl-portal/.env`.

### Step C: Deploy Application Code & Virtual Environment

```bash
# Copy or clone the repository into /opt/edl-portal, then set permissions:
sudo chown -R edlportal:www-data /opt/edl-portal

sudo -u edlportal python3 -m venv /opt/edl-portal/.venv
sudo -u edlportal /opt/edl-portal/.venv/bin/pip install --upgrade pip
sudo -u edlportal /opt/edl-portal/.venv/bin/pip install -r /opt/edl-portal/backend/requirements-prod.txt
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
- `MONGODB_URI=mongodb+srv://<username>:<password>@<cluster-host>/?retryWrites=true&w=majority`, `MONGODB_DB_NAME=edl_network_portal`
- `ZABBIX_API_URL`, `ZABBIX_API_TOKEN` (read-only API user)

### Step E: Migrations, Static Files, Superuser & Deployment Check

```bash
cd /opt/edl-portal
sudo -u edlportal /opt/edl-portal/.venv/bin/python backend/manage.py migrate
sudo -u edlportal /opt/edl-portal/.venv/bin/python backend/manage.py collectstatic --noinput
sudo -u edlportal /opt/edl-portal/.venv/bin/python backend/manage.py check --deploy

# Create initial portal administrator (or load approved data fixture)
sudo -u edlportal /opt/edl-portal/.venv/bin/python backend/manage.py createsuperuser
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

Ensure MongoDB Atlas IP Access List allows outbound connections only from authorized EDL servers and never expose Gunicorn (`unix:/run/edl-portal/edl-portal.sock`) externally.

### Step I: Scheduled Backups & Zabbix CLI Sync (Optional)

```bash
sudo chmod 750 /opt/edl-portal/deploy/scripts/backup_db.sh /opt/edl-portal/deploy/scripts/restore_db.sh

# Example root/edlportal cron jobs (sudo crontab -e):
# Nightly database backup at 02:00 AM with 14-day retention
0 2 * * * /opt/edl-portal/deploy/scripts/backup_db.sh /var/backups/edl-portal >> /var/log/edl-backup.log 2>&1

# Optional background Zabbix sync every 2 minutes alongside UI polling
*/2 * * * * /opt/edl-portal/.venv/bin/python /opt/edl-portal/backend/manage.py sync_zabbix >> /var/log/edl-zabbix-sync.log 2>&1
```

---

## 3. Post-Deployment Verification Checklist

1. `sudo systemctl is-active edl-portal` returns `active`.
2. `sudo nginx -t` returns syntax ok.
3. Visit `https://<portal-domain>/` — HTTP redirects to HTTPS (`301`), TLS lock is active, Login screen loads cleanly with static CSS/JS.
4. Sign in as Admin -> inspect Main Menu (`Search`, `Monitor`, `Reports`), Location Map tiles, Monitor Dashboard Zabbix sync, Reports CSV/PDF export, User Management, and Audit Logs.
5. Verify non-Admin roles (`Network Engineer`, `Viewer`) enforce RBAC restrictions.
6. Confirm backup script produces `.archive.gz` + `.sha256` cleanly in `/var/backups/edl-portal/`.
