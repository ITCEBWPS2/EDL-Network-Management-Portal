# EDL Network Management Portal — User Guide

This guide explains step-by-step how **Admin**, **Network Engineer**, and **Viewer** users operate every implemented feature of the EDL Network Management Portal.

---

## Quick Role Matrix

| Feature | Admin | Network Engineer | Viewer |
| --- | :---: | :---: | :---: |
| Sign In / Sign Out & Main Menu | Yes | Yes | Yes |
| Network IP & Location Search | Yes | Yes | Yes |
| View Inventory & Location Map | Yes | Yes | Yes |
| Add / Edit Inventory & Site Coordinates | Yes | Yes | No (`403`) |
| Delete Inventory & Bulk CSV Import | Yes | No (`403`) | No (`403`) |
| Export Inventory CSV & Report CSV/PDF | Yes | Yes | No (`403`) |
| Refresh Zabbix Sync & Map Hosts to Sites | Yes | Yes | No (`403`) |
| Acknowledge Alerts | Yes | Yes | No (`403`) |
| Unmap Zabbix Hosts & Global Alert Settings | Yes | No (`403`) | No (`403`) |
| View Reports & Printable View | Yes | Yes | Yes |
| User Management & Portal Audit Logs | Yes | No (`403`) | No (`403`) |

---

## 1. Guide for All Users (Common Navigation)

### Signing In and Signing Out
1. Open the portal login URL (`/accounts/login/`).
2. Enter your assigned **Username** and **Password** (click **Show** to inspect typed characters if needed) and click **Sign In to Portal**.
3. You are taken to the **Main Menu** (`/`), showing three cards: **Search**, **Monitor**, and **Reports**.
4. To end your session, click **Sign Out** at the right side of the navigation bar.

### Using the Alert Notification Center (Bell Icon)
- Logged-in staff see a bell icon in the top navbar with an unread badge count.
- Click the bell icon to view recent network outage and recovery alerts, toggle **Sound: On/Off**, or click **Mark all read**.
- When a browser blocks initial audio playback, click the yellow **"Browser blocked autoplay audio"** banner once to unlock alert sounds for your session.

---

## 2. Admin User Guide

Admins hold full operational, configuration, and user-governance privileges.

1. **Create & Manage Portal Users (`/portal-admin/users/`):**
   - Click **Admin -> User Management** in the navbar.
   - Click **+ Create User**, enter username, name, email, department, select a role (**Admin**, **Network Engineer**, or **Viewer**), and set an initial 10+ character password.
   - Click **Edit** on any user row to update profile details, reassign their role, or toggle active status. *(Self-deactivation and removing your own Admin role are blocked to prevent accidental lockout.)*
   - Click **Password** to reset any user's password securely, or **Activate / Deactivate** to toggle portal access immediately.
2. **Review Security & Operational Audit Logs (`/portal-admin/audit-logs/`):**
   - Click **Admin -> Audit Logs**.
   - Filter by keyword (`actor_username`, `target`, `details`), **Action Type** (e.g., `User Login`, `Failed Login Attempt`, `Inventory Deleted`, `Report Exported`), and **From Date / To Date**.
3. **Bulk Import & Delete Inventory (`/inventory/`):**
   - To bulk-import sites/circuits, click **Import CSV** (`/inventory/import/`), optionally download the sample CSV template, upload a UTF-8 `.csv` file (`<= 5 MB`), review the validated preview table, and click **Confirm & Import**.
   - To delete an inventory record permanently, open **Inventory** -> click **Delete** on the target row -> review details on the confirmation screen -> submit deletion.
4. **Manage Global Alert Polling & Zabbix Host Unmapping:**
   - Open **Alert History -> Alert Settings** (`/monitor/alerts/settings/`) to configure background auto-polling, cooldown interval (minimum 15 seconds), critical severity threshold, and default sound preference.
   - Open any mapped Zabbix host (`/monitor/hosts/<id>/`) and submit **Remove Mapping** (`Admin` only) if a device is decommissioned or reallocated.

---

## 3. Network Engineer User Guide

Network Engineers manage operational inventory, map coordinates, monitoring mappings, alert responses, and analytical exports.

1. **Network IP & Location Search (`/search/`):**
   - Enter any IPv4/IPv6 address (e.g. `192.168.10.25`) to see matching CIDR ranges and gateway matches sorted by longest prefix match, or enter a CIDR range (e.g. `192.168.10.0/24`) to find overlapping allocations.
   - Switch search scope tabs (**All**, **IP Address**, **Location**, **Connection**) or click **Show Advanced Filters** to filter by Division, Area Office, District, ISP/Provider, Connection Type, or IP Version.
   - Click **View Details** (`/search/<pk>/`) to inspect full subnet calculations (network address, broadcast, netmask, usable host range) and site coordinates.
2. **Add & Edit Network Inventory (`/inventory/`):**
   - Click **+ Add Network Record** (`/inventory/add/`) or **Edit** on an existing row.
   - Enter hierarchical location fields, circuit details, CIDR (`ip_range`), optional `gateway_ip`, and optional **Latitude / Longitude** pair (`-90..90` and `-180..180`), then save.
   - Click **Export CSV** to download filtered inventory rows for offline review.
3. **Use & Update the Interactive Location Map (`/locations/map/`):**
   - Use **Split View**, **Map View**, or **List View** to inspect sites on OpenStreetMap.
   - Filter dynamically by Division, Area Office, District, Site Name, or Address.
   - Click any mapped row or **Locate** button to zoom directly to the site pin and open its popup; click **View Site Details** to see all grouped circuits at that physical location.
   - For sites flagged under **Missing Coordinates**, click **Add Coords** / **Update Coordinates** to edit coordinates cleanly.
4. **Monitor Zabbix Hosts & Acknowledge Alerts (`/monitor/`, `/monitor/alerts/`):**
   - Click **Refresh from Zabbix** to pull the latest hosts and active problems immediately.
   - Click any Zabbix host -> **Map to Site / Circuit** (`/monitor/hosts/<id>/map/`) to associate it with an EDL physical site and optional connection record.
   - When an alert toast appears or inside **Alert History** / **Alert Detail**, click **Acknowledge** (optionally entering notes) to record engineering ownership.
5. **Generate & Export Reports (`/reports/`):**
   - Filter by Division, Area Office, District, Site, Provider, Connection Type, and Date Range.
   - Click **Export CSV** or **Export PDF** to download filtered reports, or **Printable View** (`/reports/print/`) for clean browser printing.

---

## 4. Viewer User Guide

Viewers have safe, read-only visibility across all operational dashboards without write or export modification rights.

1. **Search & Inspect Circuits:** Use `/search/` and `/inventory/` to search IPs, CIDRs, sites, providers, and view full circuit/subnet details.
2. **Browse the Location Map:** Filter sites on `/locations/map/`, toggle Map/Split/List views, zoom to pins, and inspect grouped site details (`/locations/<pk>/`).
3. **Observe Monitoring & Alert History:** Inspect `/monitor/`, host detail pages, and `/monitor/alerts/` for current Zabbix availability, active problems, and downtime records. You can mark personal notifications as read and toggle your personal alert sound setting via the Bell dropdown.
4. **View Reports & Print:** Apply filters on `/reports/`, inspect interactive charts and summary tables, and open **Printable View** (`/reports/print/`) to print reports. *(Write controls, CSV/PDF downloads, alert acknowledgements, and `/portal-admin/*` routes are intentionally disabled for Viewers.)*
