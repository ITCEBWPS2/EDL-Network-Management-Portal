# EDL Network Management Portal

Internal Django web application for the **Electricity Distribution Lanka (EDL)** IT & Network Engineering teams to manage site locations, IP/CIDR subnet allocations, Zabbix device monitoring, real-time router connectivity alerts, Division 03 operational reports, and security audit logs.

---

## Project Overview

The portal centralizes network circuit inventory, geospatial site mapping, and Zabbix availability telemetry into a role-based web platform backed by **MongoDB Atlas** (via the official `django-mongodb-backend`) and server-side **Zabbix HTTP JSON-RPC API** integration.

### Main Features

- **Role-Based Access Control (RBAC) & Audit Trails:** Custom user model (`Admin`, `Network Engineer`, `Viewer`), login brute-force rate limiting, admin user management (`/portal-admin/`), and centralized `PortalAuditLog` / `InventoryAuditLog` trails.
- **IP / CIDR & Location Search (`/search/`):** Matches IPv4/IPv6 addresses, overlapping CIDR blocks, gateway IPs, circuit IDs, and locations with longest-prefix specificity ranking.
- **Network Inventory Management (`/inventory/`):** Full CRUD for connections/circuits, normalized `SiteLocation` deduplication, atomic two-step CSV bulk import (`<= 5 MB`), and formula-safe CSV export.
- **Interactive Location Map (`/locations/map/`):** Leaflet.js + OpenStreetMap site visualization with dynamic Area Office / District / Site filters, co-located marker grouping, and unmapped-site coordinate alerts.
- **Zabbix Monitoring & Router Alerts (`/monitor/`):** Server-side Zabbix JSON-RPC API sync (`ZabbixClient`), registered `DeviceInventory` tracking (including unmanaged switches), explicit device classification, independent router DOWN/RECOVERY detection (`NetworkAlert`), Notification Center, and 20-second cooldown-protected popup polling (`alerts.js`).
- **Operational Reports (`/reports/`):** EDL Division 03 summary metrics, Chart.js visualizations, and role-gated CSV & ReportLab PDF exports (automatically excluding sample/demo data).
- **Readiness Endpoint (`/health/`):** Unauthenticated MongoDB `ping` health probe for reverse proxies and tunnels.

---

## Technology Stack

- **Backend:** Python 3.12+, Django (`>=6.1,<6.2`), `django-mongodb-backend` (`>=6.1,<6.2`)
- **Database:** MongoDB Atlas (`edl_network_portal`, with isolated `test_edl_network_portal` for automated tests)
- **Integrations & Exports:** `requests` (Zabbix HTTP JSON-RPC API), `reportlab` (PDF generation), `python-dotenv`
- **Frontend:** Django Templates, Bootstrap 5, custom CSS (`portal.css`), vanilla JavaScript (`portal.js`, `alerts.js`, `location_map.js`), Leaflet.js, Chart.js
- **Production Serving:**
  - **Windows:** Waitress + NSSM + Caddy / Cloudflare Tunnel or IIS (`deploy/windows/`)
  - **Ubuntu Linux:** Gunicorn + systemd + Nginx (`deploy/`)

---

## Project Structure

```text
EDL/
├── .env.example                 # Sanitized development environment template
├── .env.production.example      # Sanitized Ubuntu production environment template
├── .gitignore                   # Excludes .env, .venv/, db.sqlite3, logs/, backups, certs/keys
├── README.md                    # This overview and quick-start guide
│
├── backend/                     # Django backend codebase & Python dependencies
│   ├── manage.py                # Django CLI entry point
│   ├── requirements.txt         # Core Python & MongoDB backend dependencies
│   ├── requirements-prod.txt    # Production dependencies (-r requirements.txt + Gunicorn)
│   ├── config/                  # Django settings, MongoDB contrib apps, URLs, WSGI/ASGI
│   ├── apps/                    # Domain apps: accounts, core, inventory, monitoring, reports
│   └── mongo_migrations/        # ObjectIdAutoField migrations for admin, auth, contenttypes
│
├── frontend/                    # Presentation layer (Django templates & static assets)
│   ├── static/                  # css/portal.css and js/{alerts.js, location_map.js, portal.js}
│   └── templates/               # Base layout, error pages, and app HTML templates
│
├── deploy/                      # Deployment configurations, service units, and backup scripts
│   ├── gunicorn/                # gunicorn.conf.py (chdir configured for backend/)
│   ├── linux/                   # Linux deployment file index
│   ├── nginx/                   # Nginx TLS reverse proxy config
│   ├── scripts/                 # Ubuntu mongodump / mongorestore scripts
│   ├── systemd/                 # edl-portal.service systemd unit
│   └── windows/                 # Windows Waitress launcher, NSSM, Caddy/IIS, PowerShell scripts & guide
│
└── docs/                        # Architecture, installation, database, API, and user guides
```

*(Runtime-only files such as `.env`, `.venv/`, `db.sqlite3`, `logs/`, `staticfiles/`, and `media/` stay at the repository root and remain excluded from Git.)*

---

## Prerequisites

- **Python 3.12+** (64-bit) with `venv` and `pip`
- **MongoDB Atlas** cluster (or network access to it via `mongodb+srv://`)
- **Zabbix Server** HTTP/HTTPS JSON-RPC API endpoint (`api_jsonrpc.php`) with a read-only API token *(optional if running offline without live monitoring sync)*
- *(For production backups/restores)* **MongoDB Database Tools** (`mongodump` / `mongorestore`)

---

## Local Windows Development Setup

Run all commands from the **repository root** (`EDL/`):

### 1. Create and Activate Virtual Environment

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

### 2. Install Backend Dependencies

Dependencies are defined in [backend/requirements.txt](backend/requirements.txt):

```powershell
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
```

### 3. Configure Root `.env` File

Copy the sanitized template [`.env.example`](.env.example) to `.env` at the **project root** (never commit `.env` to Git):

```powershell
Copy-Item .env.example .env
.\.venv\Scripts\python.exe -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```

Edit `.env` using placeholders replaced by your environment-specific values:

```env
# Django Core
DJANGO_SECRET_KEY=<generated-50-plus-char-random-secret-key>
DJANGO_DEBUG=True
DJANGO_ALLOWED_HOSTS=127.0.0.1,localhost
DJANGO_CSRF_TRUSTED_ORIGINS=http://127.0.0.1:8000,http://localhost:8000

# MongoDB Atlas (via django-mongodb-backend)
MONGODB_URI=mongodb+srv://<username>:<password>@<cluster-host>/?retryWrites=true&w=majority
MONGODB_DB_NAME=edl_network_portal
# Optional separate test DB name (defaults to test_<MONGODB_DB_NAME>)
# MONGODB_TEST_DB_NAME=test_edl_network_portal

# Zabbix Integration (HTTP JSON-RPC API only; never connect directly to Zabbix MySQL)
ZABBIX_API_URL=http://<zabbix-server-host>/zabbix/api_jsonrpc.php
ZABBIX_API_TOKEN=<read-only-zabbix-api-token>
ZABBIX_FRONTEND_URL=http://<zabbix-server-host>/zabbix/
ZABBIX_REQUEST_TIMEOUT=10
ZABBIX_VERIFY_SSL=True
```

---

## MongoDB Atlas Connection Setup

1. In **MongoDB Atlas → Network Access**, add your workstation or application server IP address to the **IP Access List**.
2. In **MongoDB Atlas → Database Access**, create a dedicated database user with **`readWrite`** privileges scoped specifically to the **`edl_network_portal`** database (and `test_edl_network_portal` if running automated tests from that account).
3. Copy the SRV connection string (`mongodb+srv://...`) **without** a trailing database path and place it in `MONGODB_URI` inside the root `.env` file.
4. Set `MONGODB_DB_NAME=edl_network_portal`.
   - For isolated local feature development, set `MONGODB_DB_NAME=<your_dev_db_name>` in your local `.env` so local dev activity does not write to `edl_network_portal`.
   - Automated tests always target `MONGODB_TEST_DB_NAME` (default `test_edl_network_portal`).

---

## Database Migrations, Superuser & Running Locally

Execute all Django commands from the repository root pointing to `backend\manage.py`:

```powershell
# 1. Verify Django configuration
.\.venv\Scripts\python.exe backend\manage.py check

# 2. Apply MongoDB migrations
.\.venv\Scripts\python.exe backend\manage.py migrate

# 3. Create an Admin superuser
.\.venv\Scripts\python.exe backend\manage.py createsuperuser

# 4. (Optional) Synchronize Zabbix hosts & alerts
.\.venv\Scripts\python.exe backend\manage.py sync_zabbix

# 5. Start the Django development server
.\.venv\Scripts\python.exe backend\manage.py runserver
```

Once running, open `http://127.0.0.1:8000/` in your browser.

For automated tests (runs against `test_edl_network_portal`):

```powershell
.\.venv\Scripts\python.exe backend\manage.py test --noinput --verbosity=2
```

---

## Deployment & Documentation References

### Deployment Guides & Scripts (`deploy/`)
- **Windows Server / Windows 10 Pro (Waitress + NSSM + Caddy / IIS):** [deploy/windows/docs/WINDOWS_DEPLOYMENT_GUIDE.md](deploy/windows/docs/WINDOWS_DEPLOYMENT_GUIDE.md)
- **Windows Environment Template & Requirements:** [deploy/windows/config/.env.windows.example](deploy/windows/config/.env.windows.example), [deploy/windows/config/requirements-windows.txt](deploy/windows/config/requirements-windows.txt)
- **Linux Deployment Index (Gunicorn, systemd, Nginx, MongoDB scripts):** [deploy/linux/README.md](deploy/linux/README.md)

### Project Documentation (`docs/`)
- **Overview & Architecture:** [docs/PROJECT_OVERVIEW.md](docs/PROJECT_OVERVIEW.md), [docs/PROJECT_STRUCTURE.md](docs/PROJECT_STRUCTURE.md), [docs/SYSTEM_ARCHITECTURE.md](docs/SYSTEM_ARCHITECTURE.md)
- **Installation & Ubuntu Guide:** [docs/INSTALLATION_AND_CONFIG.md](docs/INSTALLATION_AND_CONFIG.md), [docs/INSTALLATION_AND_DEPLOYMENT.md](docs/INSTALLATION_AND_DEPLOYMENT.md), [docs/UBUNTU_DEPLOYMENT_GUIDE.md](docs/UBUNTU_DEPLOYMENT_GUIDE.md)
- **Database & Backup/Restore:** [docs/DATABASE_DOCUMENTATION.md](docs/DATABASE_DOCUMENTATION.md), [docs/DATABASE_BACKUP_AND_RESTORE.md](docs/DATABASE_BACKUP_AND_RESTORE.md)
- **Modules, API, Security & User Guides:** [docs/MODULE_DOCUMENTATION.md](docs/MODULE_DOCUMENTATION.md), [docs/API_AND_INTEGRATION_DOCUMENTATION.md](docs/API_AND_INTEGRATION_DOCUMENTATION.md), [docs/COMPLETE_CODE_EXPLANATION.md](docs/COMPLETE_CODE_EXPLANATION.md), [docs/TROUBLESHOOTING_AND_SECURITY.md](docs/TROUBLESHOOTING_AND_SECURITY.md), [docs/USER_GUIDE.md](docs/USER_GUIDE.md), [docs/USER_GUIDES.md](docs/USER_GUIDES.md)
