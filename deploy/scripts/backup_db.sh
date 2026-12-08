#!/usr/bin/env bash
# EDL Network Management Portal - Database Backup Script (Ubuntu Server)
# Supports PostgreSQL (production) and SQLite3 (dev/staging).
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

mkdir -p "${BACKUP_DIR}"
chmod 700 "${BACKUP_DIR}"

DB_ENGINE_VAL="${DB_ENGINE:-sqlite3}"

if [[ "${DB_ENGINE_VAL}" == "postgresql" ]]; then
    : "${DB_NAME:?DB_NAME must be set}"
    : "${DB_USER:?DB_USER must be set}"
    export PGPASSWORD="${DB_PASSWORD:-}"
    OUT_FILE="${BACKUP_DIR}/edl_portal_${DB_NAME}_${TIMESTAMP}.dump"
    pg_dump \
        --host="${DB_HOST:-127.0.0.1}" \
        --port="${DB_PORT:-5432}" \
        --username="${DB_USER}" \
        --format=custom \
        --compress=9 \
        --no-owner \
        --file="${OUT_FILE}" \
        "${DB_NAME}"
    unset PGPASSWORD
else
    SQLITE_PATH="${DB_NAME:-db.sqlite3}"
    if [[ "${SQLITE_PATH}" != /* ]]; then
        SQLITE_PATH="${APP_DIR}/${SQLITE_PATH}"
    fi
    if [[ ! -f "${SQLITE_PATH}" ]]; then
        echo "ERROR: SQLite database not found at ${SQLITE_PATH}" >&2
        exit 1
    fi
    OUT_FILE="${BACKUP_DIR}/edl_portal_sqlite_${TIMESTAMP}.sqlite3"
    sqlite3 "${SQLITE_PATH}" ".backup '${OUT_FILE}'"
    gzip -9 "${OUT_FILE}"
    OUT_FILE="${OUT_FILE}.gz"
fi

sha256sum "${OUT_FILE}" > "${OUT_FILE}.sha256"
chmod 600 "${OUT_FILE}" "${OUT_FILE}.sha256"

# Prune backups older than RETENTION_DAYS
find "${BACKUP_DIR}" -type f \( -name "edl_portal_*.dump*" -o -name "edl_portal_*.sqlite3.gz*" \) -mtime +"${RETENTION_DAYS}" -delete

echo "Backup completed successfully: ${OUT_FILE}"
