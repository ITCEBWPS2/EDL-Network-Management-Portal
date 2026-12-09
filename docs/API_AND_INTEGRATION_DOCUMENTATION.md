# EDL Network Management Portal — API & Integration Documentation

This document describes only the integrations and HTTP JSON endpoints actually implemented in the codebase.

---

## 1. External Integration: Zabbix JSON-RPC API

Implemented in [backend/apps/monitoring/zabbix_client.py](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/backend/apps/monitoring/zabbix_client.py) and orchestrated by [backend/apps/monitoring/services.py](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/backend/apps/monitoring/services.py).

### 1.1 Configuration Requirements
Read exclusively from Django settings (populated via `.env` / environment variables):
- `ZABBIX_API_URL`: HTTP/HTTPS JSON-RPC URL (`validate_zabbix_url()` normalizes `/zabbix` or `/zabbix.php` URLs to `.../api_jsonrpc.php`).
- `ZABBIX_API_TOKEN`: API token sent strictly on the server via `Authorization: Bearer <token>` header (never rendered in HTML/JS or stored in logs).
- `ZABBIX_REQUEST_TIMEOUT`: Integer timeout in seconds (default `10`, clamped to `>= 1`).
- `ZABBIX_VERIFY_SSL`: Boolean TLS verification toggle (default `True`).

### 1.2 Zabbix JSON-RPC Methods Invoked

| Order | JSON-RPC Method | Auth Header | Purpose & Parameters |
| :---: | --- | :---: | --- |
| 1 | `apiinfo.version` | No | Checks server reachability and detects Zabbix version (used to switch `selectGroups` for `< 6.2` vs `selectHostGroups` for `>= 6.2`). |
| 2 | `host.get` | Yes (`Bearer`) | Retrieves hosts (`hostid`, `host`, `name`, `status`, `available`, `active_available`, `error`), `selectInterfaces` (`interfaceid`, `ip`, `dns`, `port`, `main`, `type`, `available`, `error`), and host groups (`groupid`, `name`). |
| 3 | `problem.get` | Yes (`Bearer`) | Retrieves up to `limit=100` active trigger problems (`source: 0`, `object: 0`, `recent: False`, sorted `eventid DESC`) outputting `eventid`, `objectid`, `name`, `severity`, `clock`, `acknowledged`. |
| 4 | `trigger.get` | Yes (`Bearer`) | Resolves problem `objectid` values (`triggerids`) to associated hosts (`selectHosts: ['hostid', 'host', 'name']`). |
| 5 | `event.get` *(conditional)* | Yes (`Bearer`) | Queried only when previously `ACTIVE` `NetworkAlert` records are absent from `problem.get`. First fetches `r_eventid` for those `eventids`; if `r_eventid != '0'`, performs a follow-up `event.get` for recovery timestamps (`clock`). |

### 1.3 Request & Response Handling + Error Mapping
- `_call()` wraps JSON-RPC 2.0 requests (`jsonrpc: "2.0"`, `id` counter, `Content-Type: application/json-rpc`).
- Errors map to typed exceptions with `_sanitize_message()` replacing any accidental token substring with `[REDACTED]`:
  - `ZabbixConfigurationError` -> saved as `ZabbixSyncStatus.Status.CONFIG_ERROR`
  - `ZabbixAuthenticationError` (HTTP `401`/`403` or auth/permission JSON-RPC error) -> `AUTH_ERROR`
  - `ZabbixConnectionError` (`requests.Timeout`, `requests.RequestException`) -> `UNAVAILABLE`
  - `ZabbixAPIError` (HTTP `>= 400`, invalid JSON, missing `result`) -> `API_ERROR`
- **Resilience Guarantee:** On any sync exception, cached `ZabbixHost` and `ZabbixProblem` rows remain preserved and `sync_zabbix_inventory()` **never** creates false alerts or false recoveries.

### 1.4 Host Synchronization & Alert Lifecycle
1. `_extract_host_metadata()` normalizes `monitoring_status` (`status == '1'` -> `DISABLED`, else `ENABLED`), prefers the `main == '1'` interface IP/DNS as `primary_ip`, determines `availability` (`AVAILABLE` / `UNAVAILABLE` / `UNKNOWN`) from host + interface signals, and deduplicates host group names.
2. Inside `transaction.atomic()`, `ZabbixHost` records are updated via `update_or_create(zabbix_host_id=...)` (pruning deleted Zabbix hosts) and `ZabbixProblem` is refreshed cleanly.
3. `is_relevant_network_alert()` filters problems by `critical_min_severity`, `UNAVAILABLE` host status (`severity >= 2`), or network keywords (`unavailable`, `icmp`, `ping`, `unreachable`, `router`, `switch`, `snmp`, `link`, `interface`, `connectivity`, `gateway`, `bgp`, `ospf`, `timeout`, `down`).
4. `NetworkAlert.objects.get_or_create(zabbix_event_id=...)` avoids duplicate alerts across repeated polls and fans out `UserAlertNotification` (`PROBLEM`) rows to active users.
5. Confirmed recoveries (`r_eventid != '0'`) transition `NetworkAlert` to `RESOLVED`, compute `downtime_seconds`, and create `RECOVERY` notifications.

### 1.5 Inventory-to-Zabbix Mapping
- Stored in `ZabbixHostMapping` (`zabbix_host` `OneToOne` -> `SiteLocation` `PROTECT`, optional `inventory_record` `SET_NULL`).
- Managed by Admins & Network Engineers at `/monitor/hosts/<pk>/map/` (`ZabbixHostMappingForm` verifies that any chosen `inventory_record` belongs to `site_location`) and unmapped by Admins at `/monitor/hosts/<pk>/unmap/`.

---

## 2. Internal Portal JSON Endpoints (Same-Origin Session Auth)

| Endpoint | Method | Access | Purpose |
| --- | --- | --- | --- |
| `/locations/api/sites/` (`locations:api_sites`) | `GET` | Authenticated (`LoginRequiredMixin`) | Returns filtered `sites`, `unmapped_sites`, deduplicated `markers`, counters, and cascaded `available_area_offices` / `available_districts` without exposing IP addresses or credentials. |
| `/monitor/api/notifications/` (`monitoring:notification_feed`) | `GET` | Authenticated (`LoginRequiredMixin`) | When `?poll=1`, calls `ensure_periodic_zabbix_sync()` (cooldown-limited & mutex-guarded), marks up to `10` undelivered popups `popup_delivered=True`, and returns `{unread_count, recent, new_popups, sound_enabled, popup_enabled, server_status, server_status_code}`. |
| `/monitor/api/notifications/read-all/` (`monitoring:notification_read_all`) | `POST` (CSRF) | Authenticated | Marks all unread `UserAlertNotification` rows for `request.user` as read. |
| `/monitor/api/notifications/<pk>/read/` (`monitoring:notification_read`) | `POST` (CSRF) | Authenticated (owner only) | Marks one `UserAlertNotification` row as read and returns updated `unread_count`. |
| `/monitor/api/notifications/preferences/` (`monitoring:notification_preferences`) | `POST` (CSRF) | Authenticated | Updates `NotificationPreference` (`sound_enabled`, `popup_enabled`) for `request.user`. |
| `/monitor/alerts/<pk>/acknowledge/` (`monitoring:alert_acknowledge`) | `POST` (CSRF) | `Admin` or `Network Engineer` | Acknowledges `NetworkAlert` locally (returns JSON when `Accept: application/json` or `X-Requested-With: XMLHttpRequest`, otherwise redirects with `url_has_allowed_host_and_scheme` validation). |

---

## 3. External Map & Client Assets

- **OpenStreetMap Tiles ([frontend/static/js/location_map.js](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/frontend/static/js/location_map.js)):** Client browser requests `https://tile.openstreetmap.org/{z}/{x}/{y}.png` with attribution and `SECURE_REFERRER_POLICY = 'strict-origin-when-cross-origin'`.
- **CDN Assets:** Bootstrap 5.3.3 (`base.html`), Leaflet 1.9.4 (`locations/map.html`), and Chart.js 4.4.7 (`reports/dashboard.html`). Note: In strictly air-gapped environments without internet access, Leaflet map rendering and Chart.js visualizations degrade gracefully while all Django views, tables, IP search, and CSV/PDF exports remain functional.
