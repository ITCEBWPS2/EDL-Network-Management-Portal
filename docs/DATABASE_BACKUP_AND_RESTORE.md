# EDL Network Management Portal — Database Backup & Restore Guide

## 1. Backup Scope

Database backups capture all persistent MongoDB collections in `edl_network_portal` (`MONGODB_DB_NAME`) and Django migration history:
- `accounts_user` (portal accounts, hashed passwords, RBAC roles)
- `inventory_sitelocation` and `inventory_networkinventory` (sites, coordinates, subnets, gateways)
- `inventory_inventoryauditlog` and `core_portalauditlog` (security and operational audit trails)
- `monitoring_zabbixhost`, `monitoring_zabbixproblem`, `monitoring_zabbixhostmapping`, `monitoring_networkalert`, `monitoring_useralertnotification`, `monitoring_alertnotificationsettings`, `monitoring_notificationpreference`, `monitoring_deviceinventory`
- `django_migrations` and Django session/admin collections

> Zabbix API tokens, `DJANGO_SECRET_KEY`, and `MONGODB_URI` live in `.env` (not the database). Back up `.env` separately in an encrypted secrets vault.

---

## 2. Automated Backup Procedure (`backup_db.sh` / `backup_db.ps1`)

- **Linux / Ubuntu:** [deploy/scripts/backup_db.sh](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/deploy/scripts/backup_db.sh)
- **Windows:** [deploy/windows/scripts/backup_db.ps1](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/deploy/windows/scripts/backup_db.ps1)

- **MongoDB Atlas (`MONGODB_URI`, `MONGODB_DB_NAME=edl_network_portal`):** Uses `mongodump --uri=... --db=... --archive=... --gzip` written atomically to a `.tmp` file before final rename.
- **Integrity Verification:** Generates a matching `.sha256` checksum file alongside every `.archive.gz`.
- **Retention:** Prunes backups older than `RETENTION_DAYS` (default `14` days).

Run manually on Ubuntu:

```bash
sudo /opt/edl-portal/deploy/scripts/backup_db.sh /var/backups/edl-portal
```

---

## 3. Database Restore Procedure (`restore_db.sh` / `restore_db.ps1`)

- **Linux / Ubuntu:** [deploy/scripts/restore_db.sh](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/deploy/scripts/restore_db.sh)
- **Windows:** [deploy/windows/scripts/restore_db.ps1](file:///d:/UOK%20FCT%20lec/4th%20year/EDL/deploy/windows/scripts/restore_db.ps1)

> **Warning:** Restoring drops and replaces collections in `MONGODB_DB_NAME` (`edl_network_portal`). Always stop the application service first and retain a pre-restore snapshot.

```bash
# 1. Stop application writes before restoring
sudo systemctl stop edl-portal.service

# 2. Verify backup archive checksum and restore
sudo /opt/edl-portal/deploy/scripts/restore_db.sh /var/backups/edl-portal/edl_portal_edl_network_portal_YYYYMMDD_HHMMSS.archive.gz

# 3. Ensure migrations match installed code and run Django checks
cd /opt/edl-portal
sudo -u edlportal /opt/edl-portal/.venv/bin/python backend/manage.py migrate --check
sudo -u edlportal /opt/edl-portal/.venv/bin/python backend/manage.py check

# 4. Restart the application
sudo systemctl start edl-portal.service
sudo systemctl status edl-portal.service
```

---

## 4. Portable JSON Export / Migration (`dumpdata` / `loaddata`)

To transfer application data across environments cleanly:

```bash
# Export from source environment (excluding ephemeral contenttypes/sessions)
python backend/manage.py dumpdata \
  --natural-foreign --natural-primary \
  --exclude contenttypes --exclude auth.permission --exclude sessions.session \
  --indent 2 > edl_portal_fixture.json

# On target MongoDB Atlas environment (after running `python backend/manage.py migrate`):
python backend/manage.py loaddata edl_portal_fixture.json
```
