# EDL Network Management Portal — Database Documentation

## 1. Database Engines & Configuration

Configured in [backend/config/settings.py](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/backend/config/settings.py):
- **Primary Backend:** MongoDB Atlas via official `django-mongodb-backend` (`MONGODB_URI`, `MONGODB_DB_NAME`, default `edl_network_portal`).
- **Automated Test Database:** `MONGODB_TEST_DB_NAME` (default `test_edl_network_portal`) so automated tests never touch production data.
- **Primary Keys:** `DEFAULT_AUTO_FIELD = 'django_mongodb_backend.fields.ObjectIdAutoField'` across all portal apps and `config.apps` (`MongoAdminConfig`, `MongoAuthConfig`, `MongoContentTypesConfig`).
- **Models in `apps.reports`:** None. The Reports module dynamically queries and aggregates models from `apps.inventory` and `apps.monitoring`.

---

## 2. Entity-Relationship Diagram

```mermaid
erDiagram
    ACCOUNTS_USER ||--o{ INVENTORY_NETWORKINVENTORY : "created_by / updated_by"
    ACCOUNTS_USER ||--o{ INVENTORY_INVENTORYAUDITLOG : "performed_by"
    ACCOUNTS_USER ||--o{ CORE_PORTALAUDITLOG : "actor"
    ACCOUNTS_USER ||--o{ MONITORING_ZABBIXHOSTMAPPING : "mapped_by"
    ACCOUNTS_USER ||--o{ MONITORING_ZABBIXSYNCSTATUS : "synced_by"
    ACCOUNTS_USER ||--o{ MONITORING_NETWORKALERT : "acknowledged_by"
    ACCOUNTS_USER ||--o| MONITORING_NOTIFICATIONPREFERENCE : "notification_preference"
    ACCOUNTS_USER ||--o{ MONITORING_USERALERTNOTIFICATION : "user"
    ACCOUNTS_USER ||--o{ MONITORING_ALERTNOTIFICATIONSETTINGS : "updated_by"

    INVENTORY_SITELOCATION ||--o{ INVENTORY_NETWORKINVENTORY : "connections"
    INVENTORY_SITELOCATION ||--o{ MONITORING_ZABBIXHOSTMAPPING : "zabbix_host_mappings"
    INVENTORY_SITELOCATION ||--o{ MONITORING_NETWORKALERT : "network_alerts"

    INVENTORY_NETWORKINVENTORY ||--o{ INVENTORY_INVENTORYAUDITLOG : "audit_logs"
    INVENTORY_NETWORKINVENTORY ||--o{ MONITORING_ZABBIXHOSTMAPPING : "zabbix_host_mappings"
    INVENTORY_NETWORKINVENTORY ||--o{ MONITORING_NETWORKALERT : "network_alerts"

    MONITORING_ZABBIXHOST ||--o{ MONITORING_ZABBIXPROBLEM : "problems"
    MONITORING_ZABBIXHOST ||--o| MONITORING_ZABBIXHOSTMAPPING : "inventory_mapping"
    MONITORING_ZABBIXHOST ||--o{ MONITORING_NETWORKALERT : "alerts"

    MONITORING_NETWORKALERT ||--o{ MONITORING_USERALERTNOTIFICATION : "user_notifications"
```

---

## 3. Complete Model & Table Reference

### 3.1 `apps.accounts`

#### `accounts_user` (`apps.accounts.models.User`)
Extends Django `AbstractUser`.
- **Primary Key:** `id` (`BigAutoField`)
- **Inherited Fields:** `username` (`CharField(150)`, unique), `password` (`CharField(128)` PBKDF2 hash), `first_name`, `last_name`, `email`, `is_staff`, `is_active`, `is_superuser`, `last_login`, `date_joined`
- **Custom Fields:**
  - `role`: `CharField(max_length=20)` — Choices: `ADMIN` (`Admin`), `ENGINEER` (`Network Engineer`), `VIEWER` (`Viewer`), default `VIEWER`
  - `department`: `CharField(max_length=100, blank=True)`
- **Manager:** `PortalUserManager` (ensures CLI `createsuperuser` sets `role='ADMIN'`).

---

### 3.2 `apps.core`

#### `core_portalauditlog` (`apps.core.models.PortalAuditLog`)
Centralized immutable audit log for authentication, administration, inventory, monitoring settings/mappings, and report exports.
- **Primary Key:** `id` (`BigAutoField`)
- **Fields:**
  - `action`: `CharField(max_length=32, db_index=True)` — 18 `Action` choices (`LOGIN`, `LOGOUT`, `LOGIN_FAILED`, `USER_CREATED`, `USER_UPDATED`, `USER_ROLE_CHANGED`, `USER_STATUS_CHANGED`, `USER_PASSWORD_RESET`, `INVENTORY_CREATED`, `INVENTORY_UPDATED`, `INVENTORY_DELETED`, `INVENTORY_IMPORTED`, `INVENTORY_EXPORTED`, `ZABBIX_SETTINGS_UPDATED`, `HOST_MAPPED`, `HOST_UNMAPPED`, `ALERT_ACKNOWLEDGED`, `REPORT_EXPORTED`)
  - `actor`: `ForeignKey(User, on_delete=SET_NULL, null=True, blank=True, related_name='portal_audit_logs')`
  - `actor_username`: `CharField(max_length=150, db_index=True)`
  - `target`: `CharField(max_length=255, db_index=True)`
  - `ip_address`: `GenericIPAddressField(null=True, blank=True)`
  - `details`: `TextField(blank=True)`
  - `created_at`: `DateTimeField(auto_now_add=True, db_index=True)`
- **Ordering:** `['-created_at']`
- **Indexes:** Composite `portal_audit_action_idx` on `('action', '-created_at')`.

---

### 3.3 `apps.inventory`

#### `inventory_sitelocation` (`apps.inventory.models.SiteLocation`)
Normalized physical substation/office location shared by one or more connections.
- **Primary Key:** `id` (`BigAutoField`)
- **Fields:**
  - `division`: `CharField(max_length=120, db_index=True)`
  - `area_office`: `CharField(max_length=120, db_index=True)`
  - `district`: `CharField(max_length=120, db_index=True)`
  - `site_name`: `CharField(max_length=160, db_index=True)`
  - `full_address`: `TextField(blank=True)`
  - `latitude`: `DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)` (`-90.0` to `90.0`)
  - `longitude`: `DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)` (`-180.0` to `180.0`)
  - `created_at`: `DateTimeField(auto_now_add=True, db_index=True)`
  - `updated_at`: `DateTimeField(auto_now=True)`
- **Constraints:** `UniqueConstraint(fields=['division', 'area_office', 'district', 'site_name'], name='uniq_site_location_identity')`
- **Indexes:** `site_region_idx` on `('division', 'area_office', 'district')`.
- **Validation (`clean()`):** Coordinates must be provided as a pair or both omitted.

#### `inventory_networkinventory` (`apps.inventory.models.NetworkInventory`)
Stores subnet allocations, provider circuits, and gateways.
- **Primary Key:** `id` (`BigAutoField`)
- **Foreign Keys:**
  - `site_location`: `ForeignKey(SiteLocation, on_delete=PROTECT, null=True, blank=True, related_name='connections')`
  - `created_by`: `ForeignKey(User, on_delete=SET_NULL, null=True, blank=True, related_name='created_network_records')`
  - `updated_by`: `ForeignKey(User, on_delete=SET_NULL, null=True, blank=True, related_name='updated_network_records')`
- **Fields:**
  - `division`, `area_office`, `district`: `CharField(max_length=120, db_index=True)`
  - `site_name`, `connection_name`: `CharField(max_length=160, db_index=True)`
  - `provider`: `CharField(max_length=120, db_index=True)`
  - `connection_type`: `CharField(max_length=32, db_index=True)` — `FIBER`, `ADSL`, `MPLS`, `LTE`, `BROADBAND`, `OTHER` (legacy DB values such as `VPN`, `MICROWAVE`, and `LEASED_LINE` remain safely readable via `connection_type_label`)
  - `ip_range`: `CharField(max_length=64, db_index=True)` (normalized CIDR string)
  - `ip_version`: `PositiveSmallIntegerField(default=4, editable=False, db_index=True)` (`4` or `6`)
  - `prefix_length`: `PositiveSmallIntegerField(default=24, editable=False, db_index=True)`
  - `gateway_ip`: `GenericIPAddressField(protocol='both', unpack_ipv4=True, null=True, blank=True, db_index=True)`
  - `address`: `TextField(blank=True)`
  - `description`: `TextField(blank=True)`
  - `is_sample`: `BooleanField(default=False, db_index=True)`
  - `created_at`: `DateTimeField(auto_now_add=True, db_index=True)`
  - `updated_at`: `DateTimeField(auto_now=True)`
- **Constraints:** `UniqueConstraint(fields=['ip_range', 'site_name', 'connection_name'], name='uniq_inventory_cidr_site_connection')`
- **Indexes:** `inv_region_idx` (`division`, `area_office`, `district`), `inv_ip_spec_idx` (`ip_version`, `-prefix_length`).

#### `inventory_inventoryauditlog` (`apps.inventory.models.InventoryAuditLog`)
Inventory-specific audit trail (mirrored to `PortalAuditLog` on write).
- **Primary Key:** `id` (`BigAutoField`)
- **Fields:** `action` (`CREATED`, `UPDATED`, `DELETED`, `IMPORTED`, `EXPORTED`), `inventory_record` (`FK -> NetworkInventory, SET_NULL`), `record_id_snapshot` (`PositiveBigIntegerField`), `record_summary` (`CharField(255)`), `performed_by` (`FK -> User, SET_NULL`), `username_snapshot` (`CharField(150), db_index=True`), `details` (`TextField`), `created_at` (`DateTimeField, db_index=True`).

---

### 3.4 `apps.monitoring`

#### `monitoring_zabbixhost` (`apps.monitoring.models.ZabbixHost`)
Cached Zabbix host telemetry snapshot.
- **Fields:** `zabbix_host_id` (`CharField(64)`, unique, indexed), `host_code` (`CharField(255)`, indexed), `display_name` (`CharField(255)`, indexed), `primary_ip` (`CharField(64)`, indexed), `interfaces_json` (`JSONField`), `host_groups` (`JSONField`), `monitoring_status` (`ENABLED`/`DISABLED`), `availability` (`AVAILABLE`/`UNAVAILABLE`/`UNKNOWN`), `availability_error` (`TextField`), `active_problem_count` (`PositiveIntegerField`), `latest_problem_summary` (`CharField(500)`), `latest_problem_severity` (`PositiveSmallIntegerField`, nullable), `latest_problem_at` (`DateTimeField`, nullable), `last_synced_at` (`DateTimeField`, indexed), `created_at`, `updated_at`.
- **Indexes:** Composite `zabbix_host_status_avail_idx` on `('monitoring_status', 'availability')`.

#### `monitoring_zabbixproblem` (`apps.monitoring.models.ZabbixProblem`)
Active Zabbix problem snapshot replaced atomically on each successful sync.
- **Fields:** `event_id` (`CharField(64)`, unique, indexed), `zabbix_host` (`FK -> ZabbixHost, CASCADE`), `name` (`CharField(500)`), `severity` (`PositiveSmallIntegerField`, `0..5`), `acknowledged` (`BooleanField`), `occurred_at` (`DateTimeField`, indexed), `created_at`.

#### `monitoring_zabbixhostmapping` (`apps.monitoring.models.ZabbixHostMapping`)
Explicitly maps one Zabbix host (`OneToOneField -> ZabbixHost, CASCADE`) to one physical `SiteLocation` (`on_delete=PROTECT`) and optional `NetworkInventory` (`on_delete=SET_NULL`). Validation ensures any selected `inventory_record` belongs to `site_location`.

#### `monitoring_zabbixsyncstatus` (`apps.monitoring.models.ZabbixSyncStatus`)
Records every Zabbix sync attempt (`CONNECTED`, `CONFIG_ERROR`, `AUTH_ERROR`, `UNAVAILABLE`, `API_ERROR`), `api_version`, sanitized `message`, host/problem counters, `synced_by` (`FK -> User, SET_NULL`), and `synced_at` (`db_index=True`).

#### `monitoring_alertnotificationsettings` (`apps.monitoring.models.AlertNotificationSettings`)
Singleton global settings (`pk=1` enforced in `save()`): `auto_poll_enabled`, `poll_interval_seconds` (min `15`), `critical_min_severity`, `default_sound_enabled`, `updated_by` (`FK -> User`), `updated_at`.

#### `monitoring_notificationpreference` (`apps.monitoring.models.NotificationPreference`)
Per-user notification toggles (`OneToOneField -> User, CASCADE`): `sound_enabled`, `popup_enabled`, `updated_at`.

#### `monitoring_networkalert` (`apps.monitoring.models.NetworkAlert`)
Persistent router/network outage lifecycle keyed by `zabbix_event_id` (`unique=True`). Stores `zabbix_recovery_event_id`, `zabbix_host` (`SET_NULL`), denormalized `device_name`, `host_code`, `ip_address`, `site_location` (`SET_NULL`), `inventory_record` (`SET_NULL`), `problem_description`, `severity`, `alert_category` (`CRITICAL`/`WARNING`), `status` (`ACTIVE`/`RESOLVED`), `detected_at`, `resolved_at`, `downtime_seconds`, `is_acknowledged`, `acknowledged_by` (`FK -> User`), `acknowledged_at`, `acknowledgement_note`.
- **Indexes:** `alert_status_ack_idx` on `('status', 'is_acknowledged', '-detected_at')`.

#### `monitoring_useralertnotification` (`apps.monitoring.models.UserAlertNotification`)
Tracks per-user delivery/read state (`user` `FK -> User, CASCADE`, `alert` `FK -> NetworkAlert, CASCADE`, `notification_type` `PROBLEM`/`RECOVERY`, `is_read`, `read_at`, `popup_delivered`, `created_at`).
- **Constraints:** `UniqueConstraint(fields=['user', 'alert', 'notification_type'], name='uniq_user_alert_notif_type')`
- **Indexes:** `user_notif_unread_idx` on `('user', 'is_read', '-created_at')`.

---

## 4. Migration History

| App | Migrations | Description |
| --- | --- | --- |
| `accounts` | `0001_initial`, `0002_sync_superuser_admin_role`, `0003_alter_user_managers` | Creates custom `User` model, backfills superusers to `ADMIN`, wires `PortalUserManager`. |
| `core` | `0001_initial` | Creates `PortalAuditLog` and `portal_audit_action_idx`. |
| `inventory` | `0001_initial`, `0002_inventoryauditlog_sitelocation_and_more`, `0003_backfill_site_locations`, `0004_alter_networkinventory_created_at_and_more` | Creates `NetworkInventory`, `SiteLocation`, `InventoryAuditLog`, backfills existing records into `SiteLocation`, indexes `created_at`. |
| `monitoring` | `0001_initial`, `0002_alertnotificationsettings_networkalert_and_more`, `0003_zabbixhost_zabbix_host_status_avail_idx` | Creates Zabbix host/problem/mapping/sync models, persistent alert lifecycle & user notification models, and composite host availability index. |
| `reports` | *(None)* | Stateless analytics & export app querying `inventory` and `monitoring`. |
