# EDL Network Management Portal — Module Documentation

This document details every portal module based strictly on implemented behavior, clearly noting any limitations or legacy scaffolding.

---

## 1. Authentication and Login (`apps.accounts`)
- **Status:** Fully Implemented.
- **Routes:** `/accounts/login/` (`accounts:login`), `/accounts/logout/` (`accounts:logout`, POST-only).
- **Workflow:**
  1. Unauthenticated visitors to protected routes are redirected to `/accounts/login/?next=...`.
  2. `PortalLoginView` uses `PortalAuthenticationForm` (Bootstrap validation feedback, `redirect_authenticated_user=True`) and redirects to `/` (`core:home`).
  3. `PortalLogoutView` accepts POST requests only (`http_method_names = ['post', 'options']`, `GET` returns `405`).
  4. Django signals (`user_logged_in`, `user_logged_out`, `user_login_failed`) automatically record `LOGIN`, `LOGOUT`, and `LOGIN_FAILED` entries in `PortalAuditLog` without logging passwords.
- **Frontend:** [frontend/templates/accounts/login.html](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/frontend/templates/accounts/login.html), [frontend/static/js/portal.js](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/frontend/static/js/portal.js) (password visibility toggle).

---

## 2. Main Dashboard (`apps.core`)
- **Status:** Fully Implemented.
- **Route:** `/` (`core:home`).
- **Behavior:** `HomeMenuView` renders [frontend/templates/core/home.html](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/frontend/templates/core/home.html) featuring strictly three primary workspace cards (**Search**, **Monitor**, **Reports**) over the blurred navy enterprise backdrop.
- **Legacy Note:** `ModulePlaceholderView` and [module_placeholder.html](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/frontend/templates/core/module_placeholder.html) remain in `backend/apps/core` from Phase 1 setup but are no longer wired to any URL in [backend/apps/core/urls.py](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/backend/apps/core/urls.py).

---

## 3. Network IP and Location Search (`apps.inventory`)
- **Status:** Fully Implemented.
- **Routes:** `/search/` (`inventory:search`), `/search/<pk>/` (`inventory:detail`).
- **Backend Logic ([search_network_inventory](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/backend/apps/inventory/services.py)):**
  - Applies structured filters (`division`, `area_office`, `district`, `provider`, `connection_type`, `ip_version`).
  - Automatically detects IPv4/IPv6 addresses or CIDR notation via `ipaddress` (`strict=False`) when `search_type` is `ip` or `all`.
  - Matches `ip_obj in record_net` and `gateway_ip == ip_obj` for single IPs, or `net_obj.overlaps(record_net)` for CIDRs.
  - Sorts IP/CIDR results by match priority (exact/subnet match before gateway-only match, longest prefix first) and marks `is_most_specific`.
  - Falls back to multi-token tokenized `icontains` ORM queries for location (`division`, `area_office`, `district`, `site_name`, `address`) and connection (`connection_name`, `provider`, `connection_type`, `gateway_ip`, `description`) searches, returning a lazy `QuerySet` paginated in SQL (`Paginator`, 15 per page).
- **Detail View:** `NetworkDetailView` calculates usable host range, network/broadcast address, netmask, and hostmask via `NetworkInventory.get_subnet_summary()`.

---

## 4. Network Inventory Management (`apps.inventory`)
- **Status:** Fully Implemented.
- **Routes (`/inventory/`):** `list`, `add/`, `<pk>/`, `<pk>/edit/`, `<pk>/delete/`, `export/`, `import/`, `import/template/`, `audit/`.
- **RBAC:**
  - `Viewer`: Read-only access to `list` and `detail`.
  - `Network Engineer`: Can add, edit, export CSV, and view `InventoryAuditLog`.
  - `Admin`: Full Engineer capabilities plus `InventoryDeleteView` and two-step bulk CSV import (`InventoryCSVImportView`, `InventoryCSVTemplateView`).
- **Workflow & Limitations:**
  - Saving an inventory record via `NetworkInventoryForm.save_with_site()` creates or updates the shared `SiteLocation` and propagates address updates to sibling connections at the same physical site.
  - CSV bulk import enforces `.csv` extension and `<= 5 MB` size, validates all rows before preview, stores validated rows in the user's Django session keyed by `confirm_token`, and commits atomically inside `transaction.atomic()`. *(Limitation: session-backed preview expires if the user's session expires before confirmation.)*
  - CSV exports sanitize cells starting with `=`, `+`, `-`, `@`, `\t`, `\r` (`_sanitize_csv_cell`) to prevent formula injection.

---

## 5. Location Map (`apps.inventory`)
- **Status:** Fully Implemented.
- **Routes:** `/locations/map/` (`locations:map`), `/locations/api/sites/` (`locations:api_sites`), `/locations/<pk>/` (`locations:detail`).
- **Workflow:**
  - Renders `SiteLocation` records filtered by division, area office, district, site name, and address.
  - Sites with valid numeric coordinates (`-90..90`, `-180..180`) appear on a Leaflet.js OpenStreetMap canvas (`11` mapped and `1` unmapped in current sample data); co-located sites are grouped under one pin.
  - Sites missing coordinates remain accessible in both the directory table and a dedicated **Missing Coordinates** alert panel with quick links (`Add Coords` / `Update Coordinates`) for authorized Engineers/Admins.
  - **Dependency Note:** Leaflet CSS/JS (`unpkg.com`) and OpenStreetMap tiles (`tile.openstreetmap.org`) require external network access in the client browser; offline deployments fall back to the directory table.

---

## 6. Zabbix Monitoring (`apps.monitoring`)
- **Status:** Fully Implemented.
- **Routes:** `/monitor/` (`monitoring:dashboard`), `/monitor/refresh/` (`monitoring:refresh`), `/monitor/hosts/<pk>/` (`monitoring:host_detail`), `/monitor/hosts/<pk>/map/` (`monitoring:host_map`), `/monitor/hosts/<pk>/unmap/` (`monitoring:host_unmap`).
- **Workflow:**
  - Synchronizes hosts (`host.get`), active problems (`problem.get`), and linked triggers (`trigger.get`) via [ZabbixClient](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/backend/apps/monitoring/zabbix_client.py).
  - Supports manual UI refresh (`MonitorRefreshView`, Admin/Engineer) and CLI/cron sync (`python backend/manage.py sync_zabbix`).
  - Admin/Engineer users can explicitly map a Zabbix host to a `SiteLocation` and optional `NetworkInventory` circuit (`ZabbixHostMapping`); unmapping is restricted to `Admin`.
  - If Zabbix is unreachable or misconfigured, `ZabbixSyncStatus` captures the sanitized failure state while the dashboard continues displaying the last cached host snapshot.

---

## 7. Real-Time Alert Notifications (`apps.monitoring`)
- **Status:** Implemented via Polling Architecture (Near-Real-Time).
- **Routes:** `/monitor/alerts/` (`monitoring:alert_history`), `/monitor/alerts/settings/` (`monitoring:alert_settings`, Admin-only), `/monitor/alerts/<pk>/` (`monitoring:alert_detail`), `/monitor/alerts/<pk>/acknowledge/` (`monitoring:alert_acknowledge`, Admin/Engineer), plus JSON endpoints `/monitor/api/notifications/`, `/monitor/api/notifications/read-all/`, `/monitor/api/notifications/preferences/`, `/monitor/api/notifications/<pk>/read/`.
- **Architecture Note & Distinction:** Notifications are delivered via **cooldown-protected 20-second HTTP AJAX polling** ([alerts.js](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/frontend/static/js/alerts.js) -> `NotificationFeedAPIView` -> `ensure_periodic_zabbix_sync`), rather than WebSockets/Django Channels. When a browser session triggers `poll=1` after `poll_interval_seconds` (minimum 15s) has elapsed, a thread lock (`_ZABBIX_SYNC_LOCK`) prevents concurrent Zabbix stampedes.
- **Lifecycle:**
  - Relevant network alerts are persisted once per `zabbix_event_id` (`NetworkAlert`), generating per-user `UserAlertNotification` (`PROBLEM`) rows and toast popups + Web Audio oscillator chimes (with browser autoplay unlock banner if suspended).
  - When an active problem disappears from `problem.get`, `sync_zabbix_inventory` queries `event.get` for explicit recovery (`r_eventid != '0'`), calculates downtime seconds, marks `NetworkAlert` `RESOLVED`, and fans out `RECOVERY` notifications.
  - Acknowledging an alert records staff ownership locally without closing the underlying trigger in Zabbix.

---

## 8. Reports (`apps.reports`)
- **Status:** Fully Implemented.
- **Routes:** `/reports/` (`reports:dashboard`), `/reports/print/` (`reports:print`), `/reports/export/csv/` (`reports:export_csv`), `/reports/export/pdf/` (`reports:export_pdf`).
- **Workflow:**
  - Computes KPIs (sites, connections, mapped inventory devices, monitored host breakdown, active problems) and grouped summaries (by Division, District, Provider, Connection Type) filtered by Division, Area Office, District, Site, Provider, Connection Type, and Date Range.
  - Renders 4 Chart.js visualizations via `json_script` (gracefully skipped if Chart.js CDN is unavailable offline) and paginates filtered connections (`25` per page).
  - Exports filtered CSV (`_sanitize_csv_cell`) and ReportLab PDF (`landscape(A4)`) for `Admin` and `Network Engineer` (`Viewer` receives `403`), recording every export in `PortalAuditLog`.

---

## 9. User and Role Management & Audit Logs (`apps.accounts`, `apps.core`)
- **Status:** Fully Implemented.
- **Routes (`/portal-admin/`):** `users/`, `users/add/`, `users/<pk>/edit/`, `users/<pk>/toggle-active/`, `users/<pk>/password/`, `audit-logs/`.
- **Workflow:** Strictly restricted to `Admin` (`RoleRequiredMixin` -> `403` for `Engineer` and `Viewer`). Supports search/role/active filtering, user creation with 10+ char password validation, role & status changes with self-deactivation/self-demotion guards, password resets via `SetPasswordForm`, and searchable/date-filterable viewing of `PortalAuditLog`.
