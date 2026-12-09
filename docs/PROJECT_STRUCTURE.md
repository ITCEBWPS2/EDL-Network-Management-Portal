# EDL Network Management Portal — Project Structure

## 1. Directory Tree

Below is the complete project layout inside `EDL/` (excluding local virtual environment `.venv/`, Python `__pycache__/`, and transient runtime caches):

```text
EDL/
├── .env                          # Local runtime secrets (ignored by Git; never commit)
├── .env.example                  # Development environment variable template
├── .env.production.example       # Ubuntu Server production environment template
├── .gitignore                    # Ignores .venv/, db.sqlite3, .env, staticfiles/, media/, *.archive.gz
├── db.sqlite3                    # Legacy local SQLite file (preserved; ignored by Git)
│
├── backend/                      # Django backend application & dependencies
│   ├── manage.py                 # Django CLI management entry point
│   ├── requirements.txt          # Core Python & django-mongodb-backend dependencies
│   ├── requirements-prod.txt     # Production dependencies (includes gunicorn)
│   ├── mongo_migrations/         # Initial ObjectIdAutoField migrations (admin, auth, contenttypes)
│   ├── config/                   # Core Django project configuration package
│   │   ├── __init__.py
│   │   ├── apps.py               # MongoAdminConfig, MongoAuthConfig, MongoContentTypesConfig
│   │   ├── asgi.py               # ASGI entry point
│   │   ├── settings.py           # Environment-driven settings, MongoDB Atlas, RBAC, security, logging
│   │   ├── urls.py               # Root URL dispatcher for all apps
│   │   └── wsgi.py               # WSGI entry point used by Gunicorn/Waitress
│   │
│   └── apps/                     # Modular Django domain applications (accounts, core, inventory, monitoring, reports)
│   ├── __init__.py
│   ├── accounts/                 # Authentication, custom User RBAC, Admin user management
│   │   ├── admin.py              # Django Admin registration for PortalUserAdmin
│   │   ├── admin_urls.py         # /portal-admin/ URL routes (users & audit logs)
│   │   ├── apps.py               # Registers auth signals on app ready()
│   │   ├── forms.py              # Login, Admin Create/Edit/Password, Audit filter forms
│   │   ├── migrations/           # 0001_initial, 0002_sync_superuser_admin_role, 0003_alter_user_managers
│   │   ├── models.py             # PortalUserManager & User (Role: ADMIN/ENGINEER/VIEWER)
│   │   ├── permissions.py        # role_required decorator & RoleRequiredMixin
│   │   ├── signals.py            # Logs LOGIN, LOGOUT, LOGIN_FAILED into PortalAuditLog
│   │   ├── tests.py              # Auth, RBAC, Admin CRUD, password reset, signal audit tests
│   │   ├── urls.py               # /accounts/login/ and /accounts/logout/
│   │   └── views.py              # Login/Logout + Admin user/password/audit views
│   │
│   ├── core/                     # Portal landing page & centralized audit infrastructure
│   │   ├── admin.py              # Read-only PortalAuditLogAdmin
│   │   ├── apps.py
│   │   ├── audit.py              # get_client_ip() and record_portal_audit() helper
│   │   ├── migrations/           # 0001_initial (PortalAuditLog)
│   │   ├── models.py             # PortalAuditLog model & Action TextChoices
│   │   ├── tests.py              # Main Menu 3-card layout, RBAC protection & route tests
│   │   ├── urls.py               # Root '/' -> HomeMenuView
│   │   └── views.py              # HomeMenuView & legacy ModulePlaceholderView
│   │
│   ├── inventory/                # IP Search, Network Inventory CRUD, CSV, Location Map
│   │   ├── admin.py              # SiteLocationAdmin, NetworkInventoryAdmin, InventoryAuditLogAdmin
│   │   ├── apps.py
│   │   ├── forms.py              # Search, NetworkInventory+Coordinates, CSV Upload, Map filter forms
│   │   ├── location_urls.py      # /locations/map/, /locations/api/sites/, /locations/<pk>/
│   │   ├── management/
│   │   │   └── commands/
│   │   │       └── load_sample_inventory.py  # Loads fictional demo sites & connections
│   │   ├── management_urls.py    # /inventory/ CRUD, CSV import/template/export, audit log
│   │   ├── migrations/           # 0001_initial .. 0004_alter_networkinventory_created_at_and_more
│   │   ├── models.py             # SiteLocation, NetworkInventory, InventoryAuditLog
│   │   ├── services.py           # ipaddress CIDR matching, CSV parser/sanitized export, map serializer
│   │   ├── tests.py              # IP/CIDR search, CRUD, RBAC, CSV, and Location Map tests
│   │   ├── urls.py               # /search/ and /search/<pk>/
│   │   └── views.py              # Search, Inventory CRUD/CSV, Location Map & Site Detail views
│   │
│   ├── monitoring/               # Zabbix API integration, Monitoring Dashboard & Alerts
│   │   ├── admin.py              # Admin registrations for all 8 monitoring models
│   │   ├── apps.py
│   │   ├── forms.py              # MonitorFilterForm, ZabbixHostMappingForm, AlertHistoryFilterForm, Settings
│   │   ├── management/
│   │   │   └── commands/
│   │   │       └── sync_zabbix.py # CLI command for manual or cron Zabbix synchronization
│   │   ├── migrations/           # 0001_initial .. 0003_zabbixhost_zabbix_host_status_avail_idx
│   │   ├── models.py             # ZabbixHost, ZabbixProblem, ZabbixHostMapping, ZabbixSyncStatus,
│   │   │                         # AlertNotificationSettings, NotificationPreference, NetworkAlert,
│   │   │                         # UserAlertNotification
│   │   ├── services.py           # Sync lifecycle, alert detection/recovery, notification payload builder
│   │   ├── tests.py              # Mocked Zabbix API, sync errors, alert lifecycle & RBAC tests
│   │   ├── urls.py               # /monitor/ dashboard, host mapping, alerts, notification JSON APIs
│   │   ├── views.py              # Dashboard, Refresh, Host Map/Unmap, Alert History/Ack/Settings, APIs
│   │   └── zabbix_client.py      # Low-level Zabbix JSON-RPC client with token redaction
│   │
│   └── reports/                  # Reporting & Analytics (stateless aggregation over inventory/monitoring)
│       ├── apps.py
│       ├── forms.py              # ReportFilterForm (division/area_office/district/site/provider/type/date)
│       ├── services.py           # build_report_context, sanitized CSV & ReportLab PDF builders
│       ├── tests.py              # Metrics, filters, CSV/PDF exports, print view, Viewer 403, headers
│       ├── urls.py               # /reports/, /reports/print/, /reports/export/csv/, /reports/export/pdf/
│       └── views.py              # ReportDashboardView, ReportPrintView, ReportCSVExportView, ReportPDFExportView
│
├── frontend/                     # Shared presentation layer
│   ├── static/                   # Static assets served locally (dev) or via collectstatic (prod)
│   │   ├── css/
│   │   │   └── portal.css        # Enterprise dark-navy/slate theme, KPI accents, map & toast styles
│   │   └── js/
│   │       ├── alerts.js         # Real-time 20s alert poller, toast popups, bell feed & Web Audio chimes
│   │       ├── location_map.js   # Leaflet.js map initialization, dynamic filters & site zoom handlers
│   │       └── portal.js         # Password show/hide toggle and search filter button label toggle
│   │
│   └── templates/                # Django HTML templates
│       ├── base.html             # Shared layout, navbar, Admin menu, Notification Center, messages
│       ├── 403.html              # Custom permission-denied page
│       ├── 404.html              # Custom resource-not-found page
│       ├── 500.html              # Standalone internal-server-error page
│       ├── accounts/             # Login + Admin User Management & Audit Log templates
│       ├── core/                 # Main Menu (home.html) and unused legacy placeholder
│       ├── inventory/            # Search, Inventory list/form/detail/delete/CSV import/audit log
│       ├── locations/            # Location Map (map.html) and Site Detail (detail.html)
│       ├── monitoring/           # Monitor Dashboard, Host Detail/Map, Alert History/Detail/Settings
│       └── reports/              # Reports Dashboard (dashboard.html) and Print View (print.html)
│
├── deploy/                       # Production Ubuntu Server configuration & database scripts
│   ├── gunicorn/
│   │   └── gunicorn.conf.py      # Gunicorn worker, unix socket & journald logging configuration
│   ├── nginx/
│   │   └── edl-portal.conf       # Nginx reverse proxy, TLS/HTTPS, static/media & security headers
│   ├── scripts/
│   │   ├── backup_db.sh          # Automated PostgreSQL / SQLite backup + SHA-256 + retention
│   │   └── restore_db.sh         # Checksum-verified database restore script
│   └── systemd/
│       └── edl-portal.service    # Systemd unit for running Gunicorn cleanly on Ubuntu
│
└── docs/                         # Technical documentation, deployment guides, and user manuals
```

---

## 2. Purpose of Top-Level Folders

- **`backend/config/` & `backend/apps/`**: Holds Django bootstrap, environment wiring, MongoDB migrations, and modular domain apps (`accounts`, `core`, `inventory`, `monitoring`, `reports`).
- **`frontend/templates/` & `frontend/static/`**: Shared presentation layer. Templates rely on Django's auto-escaping, Bootstrap 5 utility layout classes, and custom `.edl-*` styles in [portal.css](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/frontend/static/css/portal.css).
- **`deploy/`**: Production deployment artifacts prepared for Ubuntu Server (Gunicorn, systemd, Nginx, backup/restore scripts), separated from runtime code so developers can develop locally on Windows/SQLite without altering server files.
- **`docs/`**: Technical manuals, database documentation, architecture diagrams, code walkthroughs, and user guides.
