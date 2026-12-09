# EDL Network Management Portal — Project Overview

## 1. Introduction

The **EDL Network Management Portal** is an internal, role-based web application built with Django for Electricity Distribution Lanka (EDL) IT and network engineering teams. It provides a unified web workspace to search IP subnets and regional circuits, manage physical site inventory and coordinates, visualize network sites on an interactive map, monitor live infrastructure health via the Zabbix JSON-RPC API, receive near-real-time outage notifications, generate operational reports, and administer user access and audit logs.

---

## 2. Purpose of the System

EDL operates distributed network infrastructure across multiple divisions, area offices, districts, and substation/office sites using diverse telecom providers (fiber optic, ADSL, MPLS, LTE/4G/5G, broadband, and other uplinks). Before a unified portal, network teams typically cross-referenced separate spreadsheets for IP plans, static maps for site coordinates, and separate monitoring consoles for router reachability.

This portal centralizes those operational workflows behind one authenticated interface while enforcing strict Role-Based Access Control (RBAC) so sensitive network changes and administrative tools are restricted to authorized personnel.

---

## 3. Problems Addressed

| Operational Challenge | Portal Solution |
| --- | --- |
| Slow manual lookup of which site owns an IP address inside overlapping CIDR blocks | Uses Python's `ipaddress` library to match individual IPs, overlapping CIDRs, and gateway IPs, ranking most-specific prefixes (longest prefix length) first. |
| Disconnected site records and missing geographical context | Normalizes physical locations (`SiteLocation`) linked to multiple network circuits (`NetworkInventory`) and renders them interactively on a Leaflet + OpenStreetMap view. |
| Zabbix host IDs lack EDL division/district/circuit context | Provides explicit `ZabbixHostMapping` links between Zabbix hosts and physical EDL sites/circuits without modifying Zabbix itself or assuming host IP equals physical site. |
| Delayed awareness of router/connectivity outages | Polls Zabbix problem/recovery events safely from Django, stores persistent `NetworkAlert` lifecycles with downtime tracking, and pushes popup + Web Audio notifications to logged-in staff. |
| Unaudited edits and ad-hoc report assembly | Tracks authentication, user/role updates, inventory changes, Zabbix mappings/settings, and exports in `PortalAuditLog` and `InventoryAuditLog`, alongside filterable CSV/PDF/printable reports. |

---

## 4. Project Objectives

1. **Centralize Access Control:** Authenticate all portal routes and enforce three distinct roles (`Admin`, `Network Engineer`, `Viewer`) in Django backend views.
2. **Accurate IP & Site Discovery:** Resolve IPv4/IPv6 addresses, CIDR overlaps, gateways, and hierarchy keywords reliably.
3. **Controlled Inventory Lifecycle:** Support validated CRUD operations, duplicate checks, bulk two-step CSV imports, and sanitized CSV exports.
4. **Geospatial Visibility:** Map valid site coordinates cleanly on OpenStreetMap while flagging unmapped sites gracefully.
5. **Safe External Monitoring Integration:** Consume Zabbix JSON-RPC data server-side using environment-injected read-only tokens, avoiding credential exposure and protecting portal stability during Zabbix downtime.
6. **Actionable Reporting & Compliance:** Deliver regional and provider analytics with CSV, ReportLab PDF, and print views backed by immutable audit logs.

---

## 5. Main Features

- **Authentication & Main Menu:** Login/logout workflow (`django.contrib.auth` + custom `accounts.User` model) leading to a clean 3-card Main Menu (**Search**, **Monitor**, **Reports**) plus navbar access to Inventory, Location Map, Notification Center, and Admin tools.
- **Network IP & Location Search (`/search/`):** Supports individual IP addresses, CIDR ranges, division/area office/district, site name, physical address, Circuit ID / Connection Number, gateway IP, ISP/provider, and connection type, with subnet calculators on detail pages.
- **Network Inventory Management (`/inventory/`):** Paginated directory, add/edit forms with automatic `SiteLocation` synchronization, Admin-only delete confirmation, Admin-only two-step CSV preview/commit bulk import, CSV export, and inventory audit log.
- **Location Management & Interactive Map (`/locations/map/`):** Leaflet.js + OpenStreetMap map with dynamic AJAX filtering (`/locations/api/sites/`), co-located marker grouping, split/map/list view modes, and missing-coordinate alerts.
- **Zabbix Monitoring & Real-Time Alerts (`/monitor/`, `/monitor/alerts/`):** Cached snapshot of Zabbix hosts and active problems, explicit host-to-site mapping, persistent router outage/recovery alert lifecycles, Notification Bell dropdown, toast popups, Web Audio chimes, and alert acknowledgement.
- **Reports & Analytics (`/reports/`):** KPIs, Chart.js visualizations, multi-criteria & date-range filters, Printable View, CSV export, and ReportLab PDF export.
- **Portal Administration (`/portal-admin/`):** Admin-only User Management (create, edit, role assignment, activate/deactivate, secure password reset) and centralized Portal Audit Logs.

---

## 6. Intended Users

1. **Admin (`ADMIN`):** IT/network administrators responsible for user accounts, role assignments, password resets, security audit review, bulk CSV imports, record deletions, Zabbix host unmapping, and global alert polling settings.
2. **Network Engineer (`ENGINEER`):** Operational network engineers who search subnets, add/edit inventory circuits and coordinates, refresh Zabbix syncs, map Zabbix hosts to sites, acknowledge alerts, and export CSV/PDF reports.
3. **Viewer (`VIEWER`):** Support staff, NOC observers, or management who need read-only visibility into search results, inventory records, site maps, monitoring health, alert history, and printable reports without write/export/admin privileges.

---

## 7. Technology Stack

| Layer | Technology / Library | Source Reference |
| --- | --- | --- |
| **Backend Framework** | Django 6.1 (`>=6.1,<6.2`) | [backend/requirements.txt](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/backend/requirements.txt) |
| **Language** | Python 3 (IP math via stdlib `ipaddress`) | [backend/apps/inventory/services.py](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/backend/apps/inventory/services.py) |
| **Database** | MongoDB Atlas via `django-mongodb-backend` | [backend/config/settings.py](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/backend/config/settings.py) |
| **Environment Config** | `python-dotenv` (`.env`) | [backend/config/settings.py](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/backend/config/settings.py) |
| **HTTP Client (Zabbix)** | `requests` (`>=2.34,<3.0`) | [backend/apps/monitoring/zabbix_client.py](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/backend/apps/monitoring/zabbix_client.py) |
| **PDF Generation** | `reportlab` (`>=5.0,<6.0`) | [backend/apps/reports/services.py](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/backend/apps/reports/services.py) |
| **Production WSGI** | Gunicorn (`>=23.0,<24.0`), systemd, Nginx | [backend/requirements-prod.txt](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/backend/requirements-prod.txt), [deploy/](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/deploy/nginx/edl-portal.conf) |
| **Frontend UI** | Django Templates, Bootstrap 5.3.3 (CDN), custom CSS ([portal.css](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/frontend/static/css/portal.css)), vanilla JS | [frontend/templates/base.html](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/frontend/templates/base.html) |
| **Maps & Charts** | Leaflet.js 1.9.4 + OpenStreetMap tiles; Chart.js 4.4.7 | [frontend/templates/locations/map.html](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/frontend/templates/locations/map.html), [frontend/templates/reports/dashboard.html](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/frontend/templates/reports/dashboard.html) |

---

## 8. Overall System Architecture

The portal follows a modular Django monolith architecture organized into five domain apps (`accounts`, `core`, `inventory`, `monitoring`, `reports`) under `backend/apps/`, with templates and static assets under `frontend/`.

```mermaid
flowchart LR
    Browser["Staff Browser<br/>Bootstrap 5 + Leaflet + Chart.js + JS"]
    Nginx["Nginx Reverse Proxy<br/>TLS + /static/ + /media/"]
    Gunicorn["Gunicorn WSGI<br/>config.wsgi:application"]
    Django["Django Application<br/>accounts | core | inventory | monitoring | reports"]
    DB[("PostgreSQL (Prod)<br/>or SQLite 3 (Dev)")]
    Zabbix["Zabbix Server<br/>api_jsonrpc.php"]
    OSM["OpenStreetMap Tile Server<br/>tile.openstreetmap.org"]

    Browser -->|"HTTPS (443)"| Nginx
    Nginx -->|"Unix Socket"| Gunicorn
    Gunicorn --> Django
    Django <-->|"Django ORM"| DB
    Django <-->|"JSON-RPC + Bearer Token"| Zabbix
    Browser -->|"Tile Requests (Origin Referer)"| OSM
```
