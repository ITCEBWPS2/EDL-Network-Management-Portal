# EDL Network Management Portal — System Architecture

## 1. Architectural Overview

The EDL Network Management Portal uses a **layered Django server-rendered web architecture** enhanced with targeted vanilla JavaScript modules for interactive mapping, live notification polling, and report charts. All authentication, authorization, Zabbix API communication, database persistence, and PDF/CSV generation occur strictly inside the Django backend.

```mermaid
flowchart TB
    subgraph Client ["Client Tier (Browser)"]
        UI["Django HTML Templates<br/>Bootstrap 5.3.3 + portal.css"]
        JS_Core["portal.js<br/>Password Toggle & Filter Collapse"]
        JS_Map["location_map.js<br/>Leaflet 1.9.4 + Fetch Filter API"]
        JS_Alert["alerts.js<br/>20s Notification Poll + Toasts + Web Audio"]
        JS_Chart["Chart.js 4.4.7<br/>Reports Charts (json_script)"]
    end

    subgraph Edge ["Web Edge (Production Ubuntu)"]
        Nginx["Nginx<br/>TLS Termination, Static/Media, Proxy Headers"]
        Gunicorn["Gunicorn Workers<br/>unix:/run/edl-portal/edl-portal.sock"]
    end

    subgraph Backend ["Django Backend (apps/*)"]
        URL["Root URL Router<br/>config/urls.py"]
        Auth["apps.accounts<br/>Auth, RBAC Mixin, User Admin, Signals"]
        Core["apps.core<br/>Main Menu & PortalAuditLog"]
        Inv["apps.inventory<br/>IP Search, Inventory CRUD, CSV, Location Map"]
        Mon["apps.monitoring<br/>Zabbix Sync, Alert Lifecycle, Notifications"]
        Rep["apps.reports<br/>Aggregations, CSV, ReportLab PDF, Print"]
    end

    subgraph DataAndExt ["Persistence & External Systems"]
        DB[("SQLite3 / PostgreSQL")]
        Zbx["Zabbix Server JSON-RPC API"]
        OSM["OpenStreetMap Tile CDN"]
    end

    UI --> Nginx
    JS_Map -->|"GET /locations/api/sites/"| Nginx
    JS_Alert -->|"GET /monitor/api/notifications/?poll=1<br/>POST acknowledge / mark-read / prefs"| Nginx
    JS_Map -->|"PNG Tiles"| OSM

    Nginx --> Gunicorn --> URL
    URL --> Auth & Core & Inv & Mon & Rep
    Auth & Core & Inv & Mon & Rep <--> DB
    Mon <-->|"Server-side HTTPS/HTTP Bearer Token"| Zbx
```

---

## 2. Frontend Architecture

- **Base Layout ([frontend/templates/base.html](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/frontend/templates/base.html)):**
  - Loads Bootstrap 5.3.3 CSS/JS (via jsDelivr CDN with SRI hashes), custom portal stylesheet ([frontend/static/css/portal.css](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/frontend/static/css/portal.css)), and [frontend/static/js/portal.js](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/frontend/static/js/portal.js).
  - For authenticated users, renders the dark navy sticky navbar, conditional **Admin** dropdown (`{% if user.is_portal_admin %}`), the **Alert Notification Bell** (`#edlNotificationCenter`), toast container (`#edlAlertToastContainer`), and [frontend/static/js/alerts.js](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/frontend/static/js/alerts.js).
- **Safe Server-to-Client Data Handoff:**
  - Structured JSON payloads for Leaflet markers (`#initial-map-data`) and Report charts (`#report-chart-data`) are embedded via Django's `{{ ...|json_script }}` template filter, preventing XSS inside `<script>` tags.
  - Client-side DOM builders in `location_map.js` and `alerts.js` sanitize every text field using an `escapeHtml()` helper (`div.textContent = ...; return div.innerHTML;`).
- **CSRF Handling with `HttpOnly` Cookies:**
  - `CSRF_COOKIE_HTTPONLY = True` prevents JS from reading `document.cookie`. Instead, `alerts.js` reads the active CSRF token from the Sign Out form's hidden `input[name="csrfmiddlewaretoken"]` rendered in `base.html`.

---

## 3. Django Backend Architecture

- **Configuration ([backend/config/settings.py](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/backend/config/settings.py)):** Environment-driven settings loaded via `python-dotenv`. Enforces `DJANGO_SECRET_KEY`, defaults `DEBUG=False`, uses MongoDB Atlas via `django-mongodb-backend`, configures security middleware, `X_FRAME_OPTIONS='DENY'`, `SECURE_REFERRER_POLICY='strict-origin-when-cross-origin'`, and production HTTPS/HSTS headers.
- **URL Routing ([backend/config/urls.py](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/backend/config/urls.py)):**
  - `/admin/` -> Django built-in Admin
  - `/accounts/` -> `apps.accounts.urls` (`accounts`)
  - `/portal-admin/` -> `apps.accounts.admin_urls` (`portal_admin`)
  - `/search/` -> `apps.inventory.urls` (`inventory`)
  - `/inventory/` -> `apps.inventory.management_urls` (`inventory_manage`)
  - `/locations/` -> `apps.inventory.location_urls` (`locations`)
  - `/monitor/` -> `apps.monitoring.urls` (`monitoring`)
  - `/reports/` -> `apps.reports.urls` (`reports`)
  - `/` -> `apps.core.urls` (`core`)
- **Service Layer Separation:** Business logic lives in dedicated service modules (`apps/inventory/services.py`, `apps/monitoring/services.py`, `apps/reports/services.py`, `apps/core/audit.py`), keeping views concise and reusable across HTTP views, management commands, and unit tests.

---

## 4. Database Architecture

- **Dual Engine Support:** Uses `django.db.backends.sqlite3` in local development (`db.sqlite3`) and `django.db.backends.postgresql` (via `psycopg`) in production Ubuntu deployments with `CONN_MAX_AGE=60` and `CONN_HEALTH_CHECKS=True`.
- **Normalized Geospatial Structure:** `SiteLocation` holds unique physical sites `(division, area_office, district, site_name)` and GPS coordinates (`latitude`, `longitude`). Multiple `NetworkInventory` circuits reference one `SiteLocation` via `PROTECT` foreign key.
- **Cached Telemetry vs. Persistent Alerts:**
  - `ZabbixHost` and `ZabbixProblem` cache the latest Zabbix snapshot (`ZabbixProblem` is refreshed on each successful sync).
  - `NetworkAlert` persists problem & recovery lifecycles long-term, and `UserAlertNotification` tracks per-user read/popup state independently.
- **Audit Trails:** `InventoryAuditLog` tracks inventory actions; `PortalAuditLog` provides a unified portal-wide security and operational audit trail.

---

## 5. Authentication & Authorization

- **Custom User Model:** `AUTH_USER_MODEL = 'accounts.User'` extends `AbstractUser` with `role` (`ADMIN`, `ENGINEER`, `VIEWER`) and `department`.
- **Superuser Safety:** `PortalUserManager` ensures superusers default to `ADMIN`, and `User.effective_role` / `has_any_role()` always grant superusers full portal access.
- **Password Policy:** Enforces `MinimumLengthValidator(min_length=10)` alongside similarity, common-password, and numeric validators.
- **Backend RBAC Enforcement:** UI elements hide unauthorized buttons, while every protected Django view enforces `LoginRequiredMixin` or `RoleRequiredMixin` / `role_required` ([apps/accounts/permissions.py](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/apps/accounts/permissions.py)), returning `302` to login for anonymous requests and `403 Forbidden` ([templates/403.html](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/templates/403.html)) for authenticated users without the required role.
- **Auth Signal Auditing:** [apps/accounts/signals.py](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/apps/accounts/signals.py) listens to `user_logged_in`, `user_logged_out`, and `user_login_failed` to log access events into `PortalAuditLog` without ever storing passwords.

---

## 6. Zabbix API Integration Architecture

- **Client Isolation:** [ZabbixClient](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/apps/monitoring/zabbix_client.py) runs strictly server-side using `settings.ZABBIX_API_URL` and `settings.ZABBIX_API_TOKEN` via HTTP `Authorization: Bearer <token>` headers.
- **Secret Protection:** `_sanitize_message()` scrubs the token string from any exception message before storing `ZabbixSyncStatus.message` or displaying UI warnings.
- **Resilience:** Calls enforce `ZABBIX_REQUEST_TIMEOUT` (default 10s). On configuration, auth, network, or API errors, `sync_zabbix_inventory()` records a `ZabbixSyncStatus` failure row and leaves cached `ZabbixHost`, `ZabbixProblem`, and `NetworkAlert` records untouched — never crashing the portal or generating false alerts/recoveries.

---

## 7. Location Map Integration

1. `LocationMapView` (`/locations/map/`) queries `SiteLocation` annotated with connection counts (`filter_site_locations`), serializes sanitized markers without IP/credential fields (`serialize_site_locations`), and passes JSON safely to `#initial-map-data`.
2. `location_map.js` initializes Leaflet (`L.map`) with `[lat, lon]` order and OpenStreetMap tiles (`https://tile.openstreetmap.org/{z}/{x}/{y}.png`). `SECURE_REFERRER_POLICY = 'strict-origin-when-cross-origin'` ensures OpenStreetMap receives the required origin Referer header.
3. Co-located sites sharing identical coordinates are grouped into a single map marker listing all co-located sites inside its popup.
4. Filter changes call `GET /locations/api/sites/` (`LocationMapDataView`), which returns updated markers, unmapped sites, and cascaded `available_area_offices` / `available_districts`.

---

## 8. Monitoring and Real-Time Notification Workflow

```mermaid
sequenceDiagram
    autonumber
    actor Staff as Logged-in Staff (Browser)
    participant AlertsJS as alerts.js (20s interval)
    participant Django as Monitor Views & Services
    participant DB as SQLite / PostgreSQL
    participant Zbx as Zabbix JSON-RPC API

    Staff->>AlertsJS: Page loads / 20s timer fires
    AlertsJS->>Django: GET /monitor/api/notifications/?poll=1
    Django->>DB: Check AlertNotificationSettings & latest ZabbixSyncStatus
    alt auto_poll_enabled AND elapsed >= poll_interval_seconds AND lock acquired
        Django->>Zbx: apiinfo.version -> host.get -> problem.get -> trigger.get
        alt Zabbix reachable & valid
            Django->>DB: Atomic sync ZabbixHost & ZabbixProblem
            Django->>DB: Create NetworkAlert + UserAlertNotification (PROBLEM)
            opt Previously ACTIVE alerts absent from problem.get
                Django->>Zbx: event.get (check r_eventid != '0')
                Django->>DB: Mark RESOLVED + downtime + RECOVERY notification
            end
        else Zabbix error/timeout
            Django->>DB: Save ZabbixSyncStatus error (no false alerts/recoveries)
        end
    end
    Django->>DB: Query user's unread count + undelivered popups (mark popup_delivered=True)
    Django-->>AlertsJS: JSON {unread_count, recent, new_popups, sound_enabled}
    AlertsJS-->>Staff: Update Bell badge, render toast popups, play Web Audio tone
```
