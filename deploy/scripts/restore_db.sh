#!/usr/bin/env bash
# EDL Network Management Portal - MongoDB Atlas Restore Script (Ubuntu Server)
# Usage: ./deploy/scripts/restore_db.sh <backup_file.archive.gz>
# WARNING: Restoring drops and replaces collections in MONGODB_DB_NAME. Stop edl-portal.service before restoring.

set -euo pipefail

if [[ $# -lt 1 ]]; then
    echo "Usage: $0 <path_to_backup_file.archive.gz>" >&2
    exit 1
fi

BACKUP_FILE="$1"
APP_DIR="${APP_DIR:-/opt/edl-portal}"

if [[ ! -f "${BACKUP_FILE}" ]]; then
    echo "ERROR: Backup file not found: ${BACKUP_FILE}" >&2
    exit 1
fi

if [[ -f "${BACKUP_FILE}.sha256" ]]; then
    echo "Verifying SHA-256 checksum..."
    (cd "$(dirname "${BACKUP_FILE}")" && sha256sum -c "$(basename "${BACKUP_FILE}.sha256")")
fi

if [[ -f "${APP_DIR}/.env" ]]; then
    set -a
    # shellcheck disable=SC1091
    source "${APP_DIR}/.env"
    set +a
fi

: "${MONGODB_URI:?MONGODB_URI must be set in .env}"
DB_NAME="${MONGODB_DB_NAME:-edl_network_portal}"

mongorestore \
    --uri="${MONGODB_URI}" \
    --archive="${BACKUP_FILE}" \
    --gzip \
    --drop \
    --nsInclude="${DB_NAME}.*"

echo "MongoDB restore completed successfully for ${DB_NAME} from ${BACKUP_FILE}"
