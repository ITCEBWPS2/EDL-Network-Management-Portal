# EDL Network Management Portal — Database Backup & Restore Guide

## 1. Backup Scope

Database backups capture all persistent portal records and migration history:
- `accounts_user` (portal accounts, hashed passwords, RBAC roles)
- `inventory_sitelocation` and `inventory_networkinventory` (sites, coordinates, subnets, gateways)
- `inventory_inventoryauditlog` and `core_portalauditlog` (security and operational audit trails)
- `monitoring_zabbixhost`, `monitoring_zabbixproblem`, `monitoring_zabbixhostmapping`, `monitoring_networkalert`, `monitoring_useralertnotification`, `monitoring_alertnotificationsettings`, `monitoring_notificationpreference`
- `django_migrations` and Django session/admin metadata

> Zabbix API tokens and `DJANGO_SECRET_KEY` live in `.env` (not the database). Back up `/opt/edl-portal/.env` separately in your encrypted secrets vault.

---

## 2. Automated Backup Procedure (`backup_db.sh`)

Script location: [deploy/scripts/backup_db.sh](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/deploy/scripts/backup_db.sh)

- **PostgreSQL (`DB_ENGINE=postgresql`):** Uses `pg_dump --format=custom --compress=9` for consistent point-in-time snapshots without locking readers.
- **SQLite (`DB_ENGINE=sqlite3`):** Uses `sqlite3 .backup` (online transaction-safe backup API) followed by `gzip -9`.
- **Integrity Verification:** Generates a matching `.sha256` checksum file alongside every archive.
- **Retention:** Prunes backups older than `RETENTION_DAYS` (default `14` days).

Run manually on Ubuntu:

```bash
sudo /opt/edl-portal/deploy/scripts/backup_db.sh /var/backups/edl-portal
```

---

## 3. Database Restore Procedure (`restore_db.sh`)

Script location: [deploy/scripts/restore_db.sh](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/deploy/scripts/restore_db.sh)

> **Warning:** Restoring replaces current tables in the target database. Always stop the Gunicorn service first and take a pre-restore snapshot of the current database.

```bash
# 1. Stop application writes before restoring
sudo systemctl stop edl-portal.service

# 2. Verify backup archive checksum and restore
sudo /opt/edl-portal/deploy/scripts/restore_db.sh /var/backups/edl-portal/edl_portal_edl_network_portal_YYYYMMDD_HHMMSS.dump

# 3. Ensure migrations match installed code and run Django checks
cd /opt/edl-portal
sudo -u edlportal /opt/edl-portal/.venv/bin/python manage.py migrate --check
sudo -u edlportal /opt/edl-portal/.venv/bin/python manage.py check

# 4. Restart the application
sudo systemctl start edl-portal.service
sudo systemctl status edl-portal.service
```

---

## 4. Portable JSON Export / Migration (`dumpdata` / `loaddata`)

To transfer data between SQLite (development) and PostgreSQL (production Ubuntu server):

```bash
# Export from source environment (excluding ephemeral contenttypes/sessions)
python manage.py dumpdata \
  --natural-foreign --natural-primary \
  --exclude contenttypes --exclude auth.permission --exclude sessions.session \
  --indent 2 > edl_portal_fixture.json

# On target PostgreSQL environment (after running `python manage.py migrate`):
python manage.py loaddata edl_portal_fixture.json
```
