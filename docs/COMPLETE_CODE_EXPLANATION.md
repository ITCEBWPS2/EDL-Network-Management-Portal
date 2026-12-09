# EDL Network Management Portal — Complete Code Explanation

This walkthrough explains the core source files across the portal in clear, step-by-step language, showing how HTTP requests, Python business logic, templates, JavaScript, and database models work together.

---

## 1. Project Configuration & Routing

### [backend/config/settings.py](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/backend/config/settings.py)
- **Purpose:** Central Django configuration driven by `.env` variables via `load_dotenv(PROJECT_ROOT / '.env')`, wiring `FRONTEND_DIR / 'templates'` and `FRONTEND_DIR / 'static'`.
- **Key Helpers & Security Logic:**
  - `_env_bool()` and `_env_list()` parse comma-separated origins/hosts and boolean environment flags cleanly.
  - `SECRET_KEY` raises `ImproperlyConfigured` if `DJANGO_SECRET_KEY` is missing so the app never runs with an accidental fallback key.
  - `DATABASES` switches dynamically between SQLite (`db.sqlite3`) and PostgreSQL (`DB_ENGINE=postgresql`, `CONN_MAX_AGE=60`, `CONN_HEALTH_CHECKS=True`).
  - When `DEBUG=False`, Django automatically enables HTTPS redirect, HSTS (`31536000`s), `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE`, and `SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')` for Nginx TLS termination.
  - Configures `AUTH_PASSWORD_VALIDATORS` with `min_length: 10`, `MEDIA_ROOT`, `STATIC_ROOT`, `10 MB` upload caps, and stdout/stderr `LOGGING`.

### [config/urls.py](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/config/urls.py)
- **Purpose:** Top-level URL router delegating prefixes to modular `urls.py` files (`accounts`, `portal_admin`, `inventory`, `inventory_manage`, `locations`, `monitoring`, `reports`, and `core`).

---

## 2. Authentication, RBAC & Administration (`apps/accounts/`)

### [apps/accounts/models.py](file:///d:/UOK%20FCT%20lec/4th year/EDL/apps/accounts/models.py)
- **`PortalUserManager` & `User`:** Extends Django's `AbstractUser` with `role` (`ADMIN`, `ENGINEER`, `VIEWER`) and `department`.
- Helper properties (`effective_role`, `display_role`, `is_portal_admin`, `is_network_engineer`, `is_viewer`, and `has_any_role(*roles)`) ensure superusers always resolve to `ADMIN` regardless of stored field edits.

### [apps/accounts/permissions.py](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/apps/accounts/permissions.py)
- **`RoleRequiredMixin` & `role_required`:** Reusable security gate used by class-based and function views across the whole project:
  ```python
  class RoleRequiredMixin(LoginRequiredMixin, UserPassesTestMixin):
      allowed_roles: tuple[str, ...] = ()

      def test_func(self) -> bool:
          if not self.allowed_roles:
              return True
          return self.request.user.has_any_role(*self.allowed_roles)

      def handle_no_permission(self):
          if self.request.user.is_authenticated:
              raise PermissionDenied('You do not have permission to perform this action.')
          return super().handle_no_permission()
  ```
- **How it works:** Unauthenticated users fall back to `LoginRequiredMixin` (redirected to `/accounts/login/`), whereas authenticated users lacking an allowed role receive HTTP `403` (`PermissionDenied`).

### [apps/accounts/signals.py](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/apps/accounts/signals.py) & [apps/accounts/apps.py](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/apps/accounts/apps.py)
- `AccountsConfig.ready()` imports `signals`, attaching handlers to Django's `user_logged_in`, `user_logged_out`, and `user_login_failed` signals so every authentication event writes a `PortalAuditLog` row via `record_portal_audit()` without ever capturing passwords.

### [apps/accounts/views.py](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/apps/accounts/views.py) & [apps/accounts/forms.py](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/apps/accounts/forms.py)
- **`PortalLoginView` / `PortalLogoutView`:** Login and POST-only logout.
- **`PortalUserListView`, `PortalUserCreateView`, `PortalUserUpdateView`, `PortalUserToggleActiveView`, `PortalUserPasswordResetView`, `PortalAuditLogListView`:** All inherit `RoleRequiredMixin` with `allowed_roles = (User.Role.ADMIN,)`. `PortalUserUpdateView` and `PortalUserToggleActiveView` explicitly block admins from deactivating or demoting their own logged-in account, and password resets use Django's `SetPasswordForm`.

---

## 3. Core Portal & Centralized Audit (`apps/core/`)

### [apps/core/models.py](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/apps/core/models.py) & [apps/core/audit.py](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/apps/core/audit.py)
- **`PortalAuditLog`** stores normalized audit entries across 18 `Action` types.
- **`record_portal_audit()`** extracts the actor username safely, resolves the client IP via `get_client_ip(request)` (reading `HTTP_X_FORWARDED_FOR` first entry when behind Nginx or `REMOTE_ADDR`), and persists the log record cleanly.

### [apps/core/views.py](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/apps/core/views.py)
- **`HomeMenuView`:** Renders [templates/core/home.html](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/templates/core/home.html) behind `LoginRequiredMixin`.

---

## 4. Network Search, Inventory & Location Map (`apps/inventory/`)

### [apps/inventory/models.py](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/apps/inventory/models.py)
- **`SiteLocation`:** Stores unique physical sites and optional decimal coordinates (`latitude`, `longitude`) validated as a complete pair.
- **`NetworkInventory`:** Cleanly normalizes any valid CIDR string using `ipaddress.ip_network(raw_cidr, strict=False)` inside `clean()`, populates `ip_version` (`4`/`6`) and `prefix_length`, validates `gateway_ip` version compatibility, auto-links to `SiteLocation` via `_sync_site_location()` on `save()`, and computes subnet metadata via `get_subnet_summary()`.

### [apps/inventory/services.py](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/apps/inventory/services.py)
- **`search_network_inventory()`:**
  - Uses `_can_parse_ip()` and `looks_like_ip_or_cidr_attempt()` to distinguish IP/CIDR lookups from text keywords.
  - Filters candidates by `ip_version`, then iterates using Python `ipaddress` (`ip_obj in record_net`, `gateway_ip == ip_obj`, or `net_obj.overlaps(record_net)`), sorting longest-prefix matches first:
    ```python
    record._match_rank = (0 if in_subnet else 1, -record_net.prefixlen, record.site_name.lower())
    ```
  - For non-IP searches, returns a lazy sorted `QuerySet` directly to `Paginator`.
- **`validate_and_parse_inventory_csv()` & `commit_inventory_csv_rows()`:** Two-phase atomic CSV bulk import that rejects the entire batch if any row fails header, CIDR, gateway, coordinate, or uniqueness validation.
- **`filter_site_locations()` & `serialize_site_locations()`:** Queries annotated `SiteLocation` objects and serializes map marker JSON, grouping co-located sites without exposing IP ranges or credentials.

### [apps/inventory/views.py](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/apps/inventory/views.py)
- Shares `_build_search_context()` between `NetworkSearchView` (`/search/`) and `InventoryListView` (`/inventory/`).
- Enforces RBAC on create/update/export (`ADMIN`, `ENGINEER`), delete/import (`ADMIN`), and provides `LocationMapView`, `LocationMapDataView` (JSON + cascaded dropdown options), and `SiteLocationDetailView`.

---

## 5. Zabbix Monitoring & Alert Notifications (`apps/monitoring/`)

### [apps/monitoring/zabbix_client.py](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/apps/monitoring/zabbix_client.py)
- **`ZabbixClient`:** Reads `ZABBIX_API_URL`, `ZABBIX_API_TOKEN`, timeout, and SSL verification strictly from `django.conf.settings`.
- Implements `_call()` using `requests.Session.post()` with `Authorization: Bearer <token>`, timeout handling, HTTP status checks, JSON-RPC error mapping (`ZabbixConfigurationError`, `ZabbixAuthenticationError`, `ZabbixConnectionError`, `ZabbixAPIError`), and `_sanitize_message()` to strip tokens from all errors.
- Adapts host group selection for Zabbix `< 6.2` (`selectGroups`) vs `>= 6.2` (`selectHostGroups`).

### [apps/monitoring/services.py](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/apps/monitoring/services.py)
- **`sync_zabbix_inventory()`:** Fetches Zabbix API version, hosts, and active problems before opening an atomic `transaction.atomic()` block to update `ZabbixHost`, replace `ZabbixProblem`, create `NetworkAlert` records via `get_or_create(zabbix_event_id=...)`, fan out `UserAlertNotification` rows, and verify resolved alerts via `fetch_event_recoveries()`.
- **`ensure_periodic_zabbix_sync()`:** Uses `AlertNotificationSettings.poll_interval_seconds` cooldown and non-blocking `_ZABBIX_SYNC_LOCK` so concurrent browser polling never floods Zabbix.
- **`get_monitoring_dashboard_summary()`:** Aggregates host counts (`total`, `available`, `unavailable`, `unknown`, `disabled`) in a single SQL `.aggregate()` call.

### [apps/monitoring/views.py](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/apps/monitoring/views.py)
- Serves `MonitorDashboardView`, `MonitorRefreshView`, `MonitorHostDetailView`, `ZabbixHostMappingView`, `ZabbixHostUnmapView`, `AlertHistoryView`, `AlertDetailView`, `AlertAcknowledgeView` (with `url_has_allowed_host_and_scheme` redirect guard), `AlertSettingsView`, and JSON notification endpoints.

---

## 6. Reports & Exports (`apps/reports/`)

### [apps/reports/services.py](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/apps/reports/services.py) & [apps/reports/views.py](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/apps/reports/views.py)
- **`build_report_context()`:** Applies all 8 filter parameters consistently across `SiteLocation`, `NetworkInventory`, `ZabbixHost`, and `ZabbixProblem`, returning KPIs, division/district/provider/type rollups, `chart_data` for Chart.js, and `connections_qs`.
- **`build_report_csv_response()` & `build_report_pdf_response()`:** Stream sanitized CSV (`_sanitize_csv_cell`) or ReportLab `SimpleDocTemplate` (`landscape(A4)`) PDF tables and log `REPORT_EXPORTED` to `PortalAuditLog`.

---

## 7. Frontend Templates & JavaScript

- **[frontend/templates/base.html](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/frontend/templates/base.html):** Renders the sticky navbar, role badge, conditional Admin dropdown, `#edlNotificationCenter`, `#edlAlertToastContainer`, Bootstrap JS bundle, `portal.js`, and `alerts.js`.
- **[frontend/static/js/portal.js](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/frontend/static/js/portal.js):** Handles login password Show/Hide toggling and Search advanced-filter collapse button text.
- **[frontend/static/js/location_map.js](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/frontend/static/js/location_map.js):** Initializes Leaflet on `[lat, lon]`, loads OpenStreetMap tiles, binds sanitized marker popups, handles Split/Map/List mode toggling with `map.invalidateSize()`, fetches `/locations/api/sites/` dynamically on filter changes, and zooms to markers when clicking table rows or **Locate**.
- **[frontend/static/js/alerts.js](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/frontend/static/js/alerts.js):** Polls `/monitor/api/notifications/?poll=1` every 20 seconds, reads CSRF from the hidden `csrfmiddlewaretoken` input, displays dismissible toast popups with optional AJAX Acknowledgement button, updates the Notification Bell dropdown, persists `sessionStorage` chime deduplication (`edl_played_notif_ids`), and synthesizes Web Audio API alert tones.
