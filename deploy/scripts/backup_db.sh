#!/usr/bin/env bash
# EDL Network Management Portal - MongoDB Atlas Backup Script (Ubuntu Server)
# Reads MONGODB_URI and MONGODB_DB_NAME from APP_DIR/.env and creates an atomic mongodump archive.
# Usage: ./deploy/scripts/backup_db.sh [backup_directory]

set -euo pipefail

APP_DIR="${APP_DIR:-/opt/edl-portal}"
BACKUP_DIR="${1:-/var/backups/edl-portal}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
TIMESTAMP="$(date +%Y%m%d_%H%M%S)"

if [[ -f "${APP_DIR}/.env" ]]; then
    set -a
    # shellcheck disable=SC1091
    source "${APP_DIR}/.env"
    set +a
fi

: "${MONGODB_URI:?MONGODB_URI must be set in .env}"
DB_NAME="${MONGODB_DB_NAME:-edl_network_portal}"

mkdir -p "${BACKUP_DIR}"
chmod 700 "${BACKUP_DIR}"

OUT_FILE="${BACKUP_DIR}/edl_portal_${DB_NAME}_${TIMESTAMP}.archive.gz"
TMP_OUT="${OUT_FILE}.tmp"
trap 'rm -f "${TMP_OUT}"' EXIT

mongodump \
    --uri="${MONGODB_URI}" \
    --db="${DB_NAME}" \
    --archive="${TMP_OUT}" \
    --gzip

if [[ ! -s "${TMP_OUT}" ]]; then
    echo "ERROR: mongodump produced an empty archive" >&2
    exit 1
fi

mv -f "${TMP_OUT}" "${OUT_FILE}"
sha256sum "${OUT_FILE}" > "${OUT_FILE}.sha256"
chmod 600 "${OUT_FILE}" "${OUT_FILE}.sha256"

# Prune backups older than RETENTION_DAYS
find "${BACKUP_DIR}" -type f \( -name "edl_portal_*.archive.gz*" -o -name "edl_portal_*.dump*" \) -mtime +"${RETENTION_DAYS}" -delete

echo "MongoDB backup completed successfully for ${DB_NAME}: ${OUT_FILE}"
