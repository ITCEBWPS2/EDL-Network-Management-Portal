# EDL Network Management Portal — Security Review & Troubleshooting Guide

---

## Part A: Step 08 Security Review Summary

### Controls Verified
1. **`DEBUG` & Error Handling:** `DJANGO_DEBUG` defaults to `False` in [backend/config/settings.py](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/backend/config/settings.py). Custom [403.html](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/frontend/templates/403.html), [404.html](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/frontend/templates/404.html), and standalone [500.html](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/frontend/templates/500.html) templates prevent stack-trace exposure in production.
2. **`SECRET_KEY` & Credentials:** `DJANGO_SECRET_KEY` is required via `ImproperlyConfigured` if unset. Neither `DJANGO_SECRET_KEY`, `MONGODB_URI`, nor `ZABBIX_API_TOKEN` appears in source code, templates, or client JS.
3. **`ALLOWED_HOSTS` & `CSRF_TRUSTED_ORIGINS`:** Driven by environment variables with safe localhost defaults only when unconfigured.
4. **CSRF & Session Security:**
   - `CSRF_COOKIE_HTTPONLY = True`, `CSRF_COOKIE_SAMESITE = 'Lax'`, `SESSION_COOKIE_HTTPONLY = True`, `SESSION_COOKIE_SAMESITE = 'Lax'`, `SESSION_COOKIE_AGE = 28800` (8 hours).
   - JS notification fetches read CSRF from `<meta name="csrf-token">` in [base.html](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/frontend/templates/base.html) (`CSRF_COOKIE_HTTPONLY=True` stays enforced).
   - When `DJANGO_DEBUG=False`: `CSRF_COOKIE_SECURE = True`, `SESSION_COOKIE_SECURE = True`, `SECURE_SSL_REDIRECT = True`, `SECURE_HSTS_SECONDS = 31536000`, `SECURE_HSTS_INCLUDE_SUBDOMAINS = True`, `SECURE_HSTS_PRELOAD = True`, `SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')`.
5. **Authentication & RBAC Authorization:** All views enforce `LoginRequiredMixin` or `RoleRequiredMixin` server-side ([apps/accounts/permissions.py](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/apps/accounts/permissions.py)). `Viewer` receives `403` on writes and report exports; non-Admins receive `403` on `/portal-admin/*`, CSV import, record deletion, host unmapping, and global alert settings.
6. **Input Validation, SQL Injection & XSS:**
   - Zero `.raw()`, `.extra()`, or raw string SQL interpolation across `apps/`; all DB queries use Django ORM parameterized queries.
   - Zero `|safe` or `mark_safe` template bypasses; JS DOM updates in [alerts.js](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/static/js/alerts.js) and [location_map.js](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/static/js/location_map.js) sanitize dynamic strings with `escapeHtml(...)`.
   - Chart data and Leaflet coordinates pass safely via Django `json_script`.
   - CSV export cells pass through `_sanitize_csv_cell` to neutralize spreadsheet formula injection (`=`, `+`, `-`, `@`).
7. **File Upload Validation:** [InventoryCSVUploadForm](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/apps/inventory/forms.py) restricts uploads to `.csv` extension and `<= 5 MB`; global Django `FILE_UPLOAD_MAX_MEMORY_SIZE` and `DATA_UPLOAD_MAX_MEMORY_SIZE` are capped at `10 MB` (matching Nginx `client_max_body_size 10M`).
8. **API Token & Audit Protection:** [ZabbixClient._sanitize_message](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/apps/monitoring/zabbix_client.py) scrubs any occurrence of `ZABBIX_API_TOKEN` from error strings. `PortalAuditLog` never stores passwords or API tokens.

### Step 08 Security & Performance Fixes Applied
- **Open Redirect Guard ([apps/monitoring/views.py](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/apps/monitoring/views.py)):** Validated `next` parameter on `AlertAcknowledgeView` using `url_has_allowed_host_and_scheme` before redirecting.
- **Database Indexes & Single-Query Aggregations:** Added DB indexes on `NetworkInventory.created_at`, `SiteLocation.created_at`, and composite `(monitoring_status, availability)` on `ZabbixHost`; consolidated multi-count queries into single `.aggregate(...)` calls; kept non-IP inventory searches and `/reports/` connections paginated via SQL `Paginator`.
- **Production Media, Upload Limits & Logging ([config/settings.py](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/config/settings.py)):** Configured `MEDIA_ROOT`, `CONN_HEALTH_CHECKS=True`, upload limits, and `LOGGING`.

---

## Part B: Troubleshooting Guide

### 1. Nginx `502 Bad Gateway`
- Check Gunicorn service: `sudo systemctl status edl-portal` and `sudo journalctl -u edl-portal -n 100 --no-pager`.
- Confirm socket exists and permissions allow Nginx (`www-data`): `ls -la /run/edl-portal/edl-portal.sock`.
- Verify `/opt/edl-portal/.env` contains valid `DJANGO_SECRET_KEY` and `DB_*` credentials.

### 2. Static Assets Return `404` in Production
- Run `collectstatic`: `sudo -u edlportal /opt/edl-portal/.venv/bin/python backend/manage.py collectstatic --noinput`.
- Verify Nginx `location /static/ { alias /opt/edl-portal/staticfiles/; }` matches `STATIC_ROOT` (`PROJECT_ROOT / 'staticfiles'`) and `www-data` has read/execute permission (`chmod o+rx /opt/edl-portal /opt/edl-portal/staticfiles`).

### 3. CSRF Verification Failed (`403`) Over HTTPS
- Ensure `DJANGO_CSRF_TRUSTED_ORIGINS` includes the exact scheme and hostname (e.g. `https://portal.edl.local`).
- Verify Nginx sends `proxy_set_header X-Forwarded-Proto $scheme;` and `proxy_set_header Host $http_host;`.

### 4. Zabbix Server Shows `Authentication Failed` or `Server Unavailable`
- Inspect `ZABBIX_API_URL` (must point to `.../api_jsonrpc.php` or Zabbix base URL) and `ZABBIX_API_TOKEN` in `.env`.
- Test connectivity from the Ubuntu host (without printing the token in logs):
  ```bash
  curl -sS -X POST -H "Content-Type: application/json-rpc" \
    -d '{"jsonrpc":"2.0","method":"apiinfo.version","params":{},"id":1}' \
    https://zabbix.edl.local/api_jsonrpc.php
  ```
- If Zabbix uses an internal CA certificate, install the CA into Ubuntu trust store (`update-ca-certificates`) or verify `ZABBIX_VERIFY_SSL` policy.
- Remember: portal notification polling uses `poll_interval_seconds` cooldown (minimum 15s) and non-blocking locks so Zabbix outages never freeze portal pages.

### 5. OpenStreetMap Tiles Blocked or Blank on `/locations/map/`
- Ensure `SECURE_REFERRER_POLICY = 'strict-origin-when-cross-origin'` remains active (and Nginx keeps `Referrer-Policy "strict-origin-when-cross-origin"`). OpenStreetMap tile servers reject requests with empty referrers (`no-referrer`) or high request floods.
- Verify browser console/network access to `https://tile.openstreetmap.org/` and CDN availability for Leaflet/Chart.js if operating in an air-gapped intranet (mirror `leaflet` & `chart.js` under `static/vendor/` if completely offline).
