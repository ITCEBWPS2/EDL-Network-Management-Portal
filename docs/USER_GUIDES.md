# EDL Network Management Portal — Role-Based User Guides

---

## Role Permissions Summary

| Capability | Admin | Network Engineer | Viewer |
| --- | :---: | :---: | :---: |
| Search IP / Subnet / Location | Yes | Yes | Yes |
| View Inventory & Location Map | Yes | Yes | Yes |
| Add / Edit Inventory & Map Coordinates | Yes | Yes | No (`403`) |
| Delete Inventory Records & CSV Import | Yes | No (`403`) | No (`403`) |
| View Monitor Dashboard, Alert History & Bell | Yes | Yes | Yes |
| Refresh Zabbix Sync & Map Hosts to Sites | Yes | Yes | No (`403`) |
| Acknowledge Alerts | Yes | Yes | No (`403`) |
| Unmap Zabbix Hosts & Edit Global Alert Settings | Yes | No (`403`) | No (`403`) |
| View Reports Dashboard & Printable View | Yes | Yes | Yes |
| Export Reports & Inventory to CSV / PDF | Yes | Yes | No (`403`) |
| User Management, Role Assignment & Audit Logs | Yes | No (`403`) | No (`403`) |

---

## 1. Admin User Guide

1. **Sign In & Navigation:** Log in at `/accounts/login/`. The top navigation bar includes **Home**, **Search**, **Inventory**, **Location Map**, **Monitor**, **Reports**, and **Admin** (`User Management`, `Audit Logs`), plus the Alert Notification Bell.
2. **User Management (`/portal-admin/users/`):**
   - Click **+ Create User** to add staff accounts (`Admin`, `Network Engineer`, or `Viewer`). Passwords enforce a 10-character minimum and Django complexity rules.
   - Click **Edit** to update user details, department, role, or account active status (you cannot deactivate or demote your own active Admin account).
   - Click **Password** to securely reset another user's password.
   - Click **Activate / Deactivate** to toggle portal access immediately.
3. **Audit Logs (`/portal-admin/audit-logs/`):** Filter security and operational logs by keyword, action (`LOGIN`, `LOGIN_FAILED`, `USER_ROLE_CHANGED`, `INVENTORY_*`, `ZABBIX_SETTINGS_UPDATED`, `REPORT_EXPORTED`, etc.), and date range.
4. **Inventory Governance:** Full create, edit, delete (with confirmation), CSV bulk import (`/inventory/import/`), CSV export, and Zabbix host unmapping (`/monitor/hosts/<id>/unmap/`).
5. **Global Alert Settings (`/monitor/alerts/settings/`):** Configure automatic Zabbix polling cooldown (`poll_interval_seconds` minimum 15s), enable/disable auto-polling, set critical minimum severity, and default sound preference.
6. **Reports (`/reports/`):** Filter by Division, Area Office, District, Site, Provider, Connection Type, and Date Range; export CSV/PDF or print.

---

## 2. Network Engineer User Guide

1. **IP & Location Search (`/search/`):**
   - Enter an IPv4/IPv6 address (e.g. `192.168.10.25`) or CIDR range (e.g. `192.168.10.0/24`) to find matching or overlapping subnets prioritized by longest-prefix match, or search by Division, Area Office, District, Site, Circuit ID / Connection Number, Provider, or Gateway.
2. **Inventory & Coordinates (`/inventory/`, `/locations/map/`):**
   - Add new network connection records or edit existing subnets, gateways, addresses, and latitude/longitude coordinates.
   - Use **Location Map** (`/locations/map/`) to inspect site pins, click a site row to zoom the map marker, or fill missing coordinates on unmapped sites.
   - Export filtered inventory lists to CSV. *(Record deletion and bulk CSV import require an Admin.)*
3. **Monitoring & Alerts (`/monitor/`, `/monitor/alerts/`):**
   - Click **Refresh from Zabbix** to run a live Zabbix sync.
   - Open a Zabbix host (`/monitor/hosts/<id>/`) and map it to a physical `SiteLocation` and optional circuit (`ZabbixHostMapping`).
   - Receive real-time popup/audio alerts for router-down and recovery events and click **Acknowledge** (with an optional note). Note: acknowledging records staff response in the portal while Zabbix remains the source of truth for problem resolution.
4. **Reports (`/reports/`):** View analytics, apply filters, open **Printable View**, and export **CSV** or **PDF** reports.

---

## 3. Viewer User Guide

1. **Read-Only Access:** Sign in to inspect network topology, IP search results (`/search/`), site details (`/inventory/`), and the interactive Location Map (`/locations/map/`).
2. **Monitoring & Personal Notifications:** View live Zabbix host availability (`/monitor/`), alert history (`/monitor/alerts/`), and mark personal bell notifications as read or toggle your own notification sound preference.
3. **Reports:** View KPIs, charts, filtered summaries (`/reports/`), and **Printable View** (`/reports/print/`). *(CSV/PDF exports, inventory edits/deletions, Zabbix sync refreshes, alert acknowledgement, and Admin pages are intentionally restricted.)*
