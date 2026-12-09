# EDL Network Management Portal — Windows Server Deployment Guide

> **Safety & Security Notice:** Do **not** store real `DJANGO_SECRET_KEY` values, database passwords, or `ZABBIX_API_TOKEN` secrets in Git or documentation. Keep one common Django codebase shared with Linux and maintain Windows-specific runtime configs exclusively inside `deploy\windows\`.

---

## 1. Architecture Overview (Windows Server)

- **Common Codebase:** `C:\edl-portal` (`backend\apps\`, `backend\config\`, `backend\mongo_migrations\`, `backend\manage.py`, `frontend\templates\`, `frontend\static\`)
- **Python Runtime:** Python **3.12+** (`C:\edl-portal\.venv\Scripts\python.exe`)
- **Database:** **MongoDB Atlas** via `django-mongodb-backend` (`MONGODB_DB_NAME=edl_network_portal`, isolated from Zabbix MySQL and other Atlas applications)
- **WSGI Server:** **Waitress** (`deploy\windows\scripts\run_waitress.py`, binding `127.0.0.1:8000` with `trusted_proxy=127.0.0.1` enabled)
- **Windows Service Manager:** **NSSM** (`EDLNetworkPortal` Windows service via `deploy\windows\scripts\install_service.ps1`)
- **Reverse Proxy & Public HTTPS Options:**
  - **Recommended for Public HTTPS (Windows 10/11 Pro or behind NAT):** **Cloudflare Tunnel (`cloudflared`) + Caddy** (`deploy\windows\config\Caddyfile.example`) with **Cloudflare Access** Zero Trust authentication
  - **Alternative LAN/Server Reverse Proxy:** **IIS** with URL Rewrite 2.1 + Application Request Routing (ARR 3.0) (`deploy\windows\config\web.config`)
- **Zabbix Integration:** HTTP/HTTPS JSON-RPC API (`ZABBIX_API_URL`) communicating with the **existing Ubuntu Zabbix server** (`api_jsonrpc.php`). Never connect directly to Zabbix's MySQL database.

### Linux-to-Windows Component Mapping

| Layer | Existing Linux Setup (Unchanged) | Windows Setup (`deploy\windows\`) |
| :--- | :--- | :--- |
| Dependencies | `backend/requirements-prod.txt` (`gunicorn`) | `deploy\windows\config\requirements-windows.txt` (`waitress`) |
| WSGI Server | Gunicorn (`deploy/gunicorn/gunicorn.conf.py`) | Waitress (`deploy\windows\scripts\run_waitress.py`) |
| Service Manager | `systemd` (`deploy/systemd/edl-portal.service`) | NSSM (`deploy\windows\scripts\install_service.ps1`) |
| Reverse Proxy / TLS | Nginx (`deploy/nginx/edl-portal.conf`) | Caddy (`Caddyfile.example`) + `cloudflared`, or IIS (`web.config`) |
| Env Template | `.env.production.example` | `deploy\windows\config\.env.windows.example` |
| Backups / Restore | `deploy/scripts/backup_db.sh` & `restore_db.sh` | `deploy\windows\scripts\backup_db.ps1` & `restore_db.ps1` |
| Scheduled Zabbix Sync | `cron` calling `backend/manage.py sync_zabbix` | Task Scheduler calling `deploy\windows\scripts\sync_zabbix.ps1` |

---

## 2. Prerequisites on Target Windows Server

1. **Windows Server 2019 / 2022 / 2025** (or Windows 10/11 Pro for staging).
2. **Python 3.12+** (64-bit) installed from `python.org` (Django 6.1.3 requires `Python >= 3.12`).
3. **MongoDB Atlas Cluster** with a dedicated database user (`readWrite` on `edl_network_portal` only) and IP Access List entry for the Windows server's outbound IP, plus **MongoDB Database Tools** (`mongodump.exe` / `mongorestore.exe`) for backups/restores.
4. **NSSM (Non-Sucking Service Manager)** `win64` (`nssm.exe` on `PATH` or at `C:\Program Files\nssm\win64\nssm.exe`).
5. *(Optional for HTTPS/port 443 reverse proxy)* **IIS** with **URL Rewrite 2.1** and **Application Request Routing (ARR 3.0)**.
6. **Network connectivity** from the Windows server to the Ubuntu Zabbix server's HTTP/HTTPS API port (typically TCP `80` or `443` to `http://<UBUNTU_ZABBIX_IP>/zabbix/api_jsonrpc.php`).

---

## 3. Step-by-Step Windows Installation

### Step A: Prepare Project Folder & Virtual Environment

Copy the portal source code to `C:\edl-portal` (excluding `.venv`, `__pycache__`, `db.sqlite3`, and `.env`), then open PowerShell as Administrator:

```powershell
cd C:\edl-portal
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r .\deploy\windows\config\requirements-windows.txt
```

### Step B: Configure MongoDB Atlas Access

In **MongoDB Atlas**:
1. Add the Windows server's outbound public IP (or NAT gateway IP) to **Network Access → IP Access List**.
2. Create a dedicated Database User (e.g. `edl_portal_app`) under **Database Access** with `readWrite` restricted to the dedicated database **`edl_network_portal`** (never reuse another EDL application's database).
3. Copy the SRV connection string (`mongodb+srv://...`) without a trailing database path, and place it into `MONGODB_URI` in `.env`.

### Step C: Configure Windows `.env`

```powershell
Copy-Item .\deploy\windows\config\.env.windows.example .\.env
.\.venv\Scripts\python.exe -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
notepad .\.env
```

Verify these values in `C:\edl-portal\.env`:
- `DJANGO_SECRET_KEY` = generated random 50+ character key
- `DJANGO_DEBUG=False`
- `DJANGO_ALLOWED_HOSTS` = public/LAN hostname(s) (e.g., `portal.edl.example.com,127.0.0.1`)
- `DJANGO_CSRF_TRUSTED_ORIGINS` = `https://portal.edl.example.com`
- `CSRF_COOKIE_SECURE=True` and `SESSION_COOKIE_SECURE=True` (keep `True` behind TLS reverse proxy; only set `False` alongside `SECURE_SSL_REDIRECT=False` and `SECURE_HSTS_SECONDS=0` for temporary HTTP-only intranet testing)
- `DJANGO_ADMIN_ENABLED=False` (disables `/admin/` in production while preserving `/portal-admin/`)
- `LOGIN_RATE_LIMIT_ENABLED=True`, `LOGIN_RATE_LIMIT_MAX_ATTEMPTS=5`, `LOGIN_RATE_LIMIT_WINDOW_SECONDS=900`
- `WAITRESS_TRUSTED_PROXY=127.0.0.1` and `WAITRESS_TRUSTED_PROXY_HEADERS=x-forwarded-for,x-forwarded-proto,x-forwarded-host,x-forwarded-port`
- `MONGODB_URI=mongodb+srv://<username>:<password>@<cluster-host>/?retryWrites=true&w=majority`, `MONGODB_DB_NAME=edl_network_portal`
- `ZABBIX_API_URL=http://<UBUNTU_ZABBIX_IP>/zabbix/api_jsonrpc.php`
- `ZABBIX_API_TOKEN=<read-only API token from Ubuntu Zabbix>`
- `ZABBIX_FRONTEND_URL=http://<UBUNTU_ZABBIX_IP>/zabbix/`

Restrict `.env` NTFS permissions so only `Administrators` and the service account (`edlportal` or `SYSTEM`) can read it, and verify `.\.venv\Scripts\python.exe -c "import django_mongodb_backend, pymongo; print(django_mongodb_backend.__version__)"` succeeds.

### Step D: Run Migrations, Static Collection & Verification

```powershell
cd C:\edl-portal
.\.venv\Scripts\python.exe backend\manage.py migrate
.\.venv\Scripts\python.exe backend\manage.py collectstatic --noinput
.\.venv\Scripts\python.exe backend\manage.py check --deploy

# Create initial Admin user (or load exported JSON fixture via `backend\manage.py loaddata`):
.\.venv\Scripts\python.exe backend\manage.py createsuperuser

# Verify HTTP JSON-RPC connectivity to the Ubuntu Zabbix server:
.\.venv\Scripts\python.exe backend\manage.py sync_zabbix
```

---

## 4. Install & Start Waitress as a Windows Service (NSSM)

For production, create a dedicated least-privilege Windows service account (e.g., `edlportal` with **Log on as a service** right, Read & Execute on `C:\edl-portal`, Read-only on `C:\edl-portal\.env`, and Modify on `C:\edl-portal\logs`). Run in an elevated Administrator PowerShell:

```powershell
cd C:\edl-portal
powershell -ExecutionPolicy Bypass -File .\deploy\windows\scripts\install_service.ps1 `
  -ServiceAccount '.\edlportal' -ServicePassword '<STRONG_SERVICE_PASSWORD>'
Start-Service -Name 'EDLNetworkPortal'
Get-Service -Name 'EDLNetworkPortal'
```

Inspect Waitress logs under `C:\edl-portal\logs\waitress_stdout.log` and `waitress_stderr.log`.

---

## 5. Reverse Proxy & Public HTTPS Options

> **Web Root Security Rule:** **NEVER** point any web server (Caddy or IIS) root at `C:\edl-portal` or `C:\edl-portal\deploy\windows\config`. Only `C:\edl-portal\staticfiles` and `C:\edl-portal\media` should ever be served as static directories so `.env`, `.env.windows.example`, `db.sqlite3`, and `logs\` are never exposed.

### Option A (Recommended for Public HTTPS): Cloudflare Tunnel (`cloudflared`) + Caddy

This option eliminates inbound router/firewall port forwarding (`80`/`443`), avoids Windows 10 Pro IIS client concurrency caps, and provides automatic public TLS certificates:

1. Install **Caddy for Windows** (e.g., `C:\caddy\caddy.exe`), copy `deploy\windows\config\Caddyfile.example` to `C:\caddy\Caddyfile`, and register Caddy as a Windows service (`nssm` or `sc`) listening on `127.0.0.1:8080`.
   - Caddy serves `/static/*` from `C:\edl-portal\staticfiles` and `/media/*` from `C:\edl-portal\media`, and proxies all other requests to `127.0.0.1:8000` with `X-Forwarded-Proto: https` and the original `Host` header.
   - Verify locally via Waitress health endpoint: `Invoke-WebRequest http://127.0.0.1:8080/health/`.
2. Install **Cloudflare Tunnel (`cloudflared`)** on Windows and create an outbound-only tunnel routing `https://portal.edl.example.com` -> `http://127.0.0.1:8080`.
3. Configure **Cloudflare Access (Zero Trust)** in front of `portal.edl.example.com`:
   - Because the EDL portal stores internal network IPs, circuits, GPS locations, and Zabbix host telemetry, place an Access policy requiring organization identity / email OTP / SSO **before** traffic reaches Django's `/accounts/login/`.
   - Optionally allow unauthenticated health checks to `/health/` only from Cloudflare health monitors (or omit `/health/` from public DNS).
   - Enable Cloudflare WAF rate limiting on `/accounts/login/` in addition to Django's built-in `LOGIN_RATE_LIMIT_*` protection.
4. Keep Windows Defender Firewall blocking inbound TCP `8000` and `8080` from external hosts (Waitress and Caddy listen on `127.0.0.1`).
5. On a Windows 10/11 Pro host, disable sleep/hibernation (`powercfg /change standby-timeout-ac 0`) and configure Active Hours / scheduled reboot maintenance windows so background sync and public availability are not unexpectedly interrupted.

### Option B (LAN / Windows Server Alternative): IIS Reverse Proxy & HTTPS

1. Install **IIS**, **URL Rewrite 2.1**, and **Application Request Routing (ARR 3.0)**.
2. In **IIS Manager** → Server Node → **Application Request Routing Cache** → **Server Proxy Settings** → check **Enable proxy** and enable `preserveHostHeader` (`appcmd.exe set config -section:system.webServer/proxy /preserveHostHeader:"True" /commit:apphost`).
3. In **IIS Manager** → Server/Site → **URL Rewrite** → **View Server Variables** → add `HTTP_X_FORWARDED_PROTO`.
4. Create an **isolated empty folder** `C:\inetpub\edl-portal`, copy **only** `deploy\windows\config\web.config` into `C:\inetpub\edl-portal\web.config`, and point the IIS Site physical path to `C:\inetpub\edl-portal`. *(Never point the IIS site to `C:\edl-portal` or `C:\edl-portal\deploy\windows\config`.)*
5. Add Virtual Directories inside the IIS Site:
   - Alias `/static` → Physical Path `C:\edl-portal\staticfiles`
   - Alias `/media` → Physical Path `C:\edl-portal\media`
   Add a minimal `web.config` inside `staticfiles` and `media` setting `<handlers accessPolicy="Read" />` and `<rewrite><rules><clear /></rules></rewrite>` so uploaded/static files can never execute scripts.
6. Bind **HTTPS (port 443)** with a valid TLS certificate, and open TCP `80`/`443` in **Windows Defender Firewall** (`New-NetFirewallRule`), leaving port `8000` (Waitress `127.0.0.1:8000`) closed to external hosts.

---

## 6. Scheduled Tasks (Backups & Background Zabbix Sync)

Create two **Windows Task Scheduler** tasks (run as `SYSTEM` or service admin with highest privileges):

1. **Nightly MongoDB Atlas Backup (02:00 AM daily):**
   - Program: `powershell.exe`
   - Arguments: `-NoProfile -ExecutionPolicy Bypass -File "C:\edl-portal\deploy\windows\scripts\backup_db.ps1" -BackupDir "C:\Backups\edl-portal"`
2. **Background Zabbix Sync (every 2 minutes, optional):**
   - Program: `powershell.exe`
   - Arguments: `-NoProfile -ExecutionPolicy Bypass -File "C:\edl-portal\deploy\windows\scripts\sync_zabbix.ps1"`

---

## 7. Updating the Portal on Windows

```powershell
# 1. Create a pre-update backup
powershell -ExecutionPolicy Bypass -File C:\edl-portal\deploy\windows\scripts\backup_db.ps1

# 2. Stop the Windows service cleanly
Stop-Service -Name 'EDLNetworkPortal'

# 3. Deploy updated common application files into C:\edl-portal (preserving .env & logs)
cd C:\edl-portal
.\.venv\Scripts\python.exe -m pip install -r .\deploy\windows\config\requirements-windows.txt
.\.venv\Scripts\python.exe backend\manage.py migrate
.\.venv\Scripts\python.exe backend\manage.py collectstatic --noinput
.\.venv\Scripts\python.exe backend\manage.py check --deploy

# 4. Restart the service
Start-Service -Name 'EDLNetworkPortal'
Get-Service -Name 'EDLNetworkPortal'
```

---

## 8. Backup, Restore & Rollback

### Database Restore
`deploy\windows\scripts\restore_db.ps1` requires Administrator privileges, validates the mandatory `.sha256` checksum, requires interactive `RESTORE` confirmation (or `-Force`), creates an automatic pre-restore backup under `C:\Backups\edl-portal\pre_restore`, stops `EDLNetworkPortal`, restores MongoDB Atlas (`mongorestore.exe --archive=... --gzip --drop --nsInclude=edl_network_portal.*`), verifies `backend\manage.py migrate --check` and `backend\manage.py check`, and restarts the service **only if** restore and verification succeed:

```powershell
powershell -ExecutionPolicy Bypass -File C:\edl-portal\deploy\windows\scripts\restore_db.ps1 `
  -BackupFile "C:\Backups\edl-portal\edl_portal_edl_network_portal_YYYYMMDD_HHMMSS.archive.gz"
```

### Application Rollback
1. `Stop-Service -Name 'EDLNetworkPortal'`
2. Restore the previous application files (preserving `.env`) and restore the pre-update `.archive.gz` via `restore_db.ps1`.
3. `Start-Service -Name 'EDLNetworkPortal'`

*(Remember to also keep an encrypted offline copy of `C:\edl-portal\.env` alongside database backups.)*
