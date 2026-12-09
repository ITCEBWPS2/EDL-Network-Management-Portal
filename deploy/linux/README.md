# Linux / Ubuntu Production Deployment Index

All existing Linux / Ubuntu production deployment files remain in their original paths under `deploy/` so existing documentation, systemd units, Nginx paths, and cron jobs continue to work without breaking path references:

| Component | File Path | Purpose |
| :--- | :--- | :--- |
| **Python Production Dependencies** | `backend/requirements-prod.txt` | Base dependencies + `gunicorn>=23.0,<24.0` |
| **Environment Template** | `.env.production.example` | Production MongoDB Atlas, TLS, and Zabbix variables |
| **Gunicorn Config** | `deploy/gunicorn/gunicorn.conf.py` | Sync WSGI workers binding `unix:/run/edl-portal/edl-portal.sock` with `chdir` to `backend/` |
| **Systemd Service Unit** | `deploy/systemd/edl-portal.service` | Non-root `edlportal:www-data` daemon running Gunicorn (`--chdir /opt/edl-portal/backend`) |
| **Nginx Reverse Proxy** | `deploy/nginx/edl-portal.conf` | HTTP-to-HTTPS redirect, TLSv1.2/1.3, `/static/`, `/media/`, security headers |
| **Database Backup Script** | `deploy/scripts/backup_db.sh` | MongoDB Atlas `mongodump` archive + SHA-256 + 14-day pruning |
| **Database Restore Script** | `deploy/scripts/restore_db.sh` | SHA-256 verification + `mongorestore` archive restore |
| **Ubuntu Deployment Guide** | `docs/UBUNTU_DEPLOYMENT_GUIDE.md` | Full Ubuntu Server installation, firewall, TLS, and verification guide |

For Windows Server deployment configurations, scripts, and guides sharing the same common Django codebase, see `deploy/windows/`.
