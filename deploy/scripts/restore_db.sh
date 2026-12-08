#!/usr/bin/env bash
# EDL Network Management Portal - Database Restore Script (Ubuntu Server)
# Usage: ./deploy/scripts/restore_db.sh <backup_file>
# WARNING: Restoring overwrites current database state. Stop edl-portal.service before restoring.

set -euo pipefail

if [[ $# -lt 1 ]]; then
    echo "Usage: $0 <path_to_backup_file (.dump or .sqlite3.gz)>" >&2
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

DB_ENGINE_VAL="${DB_ENGINE:-sqlite3}"

if [[ "${DB_ENGINE_VAL}" == "postgresql" ]]; then
    : "${DB_NAME:?DB_NAME must be set}"
    : "${DB_USER:?DB_USER must be set}"
    export PGPASSWORD="${DB_PASSWORD:-}"
    pg_restore \
        --host="${DB_HOST:-127.0.0.1}" \
        --port="${DB_PORT:-5432}" \
        --username="${DB_USER}" \
        --dbname="${DB_NAME}" \
        --clean \
        --if-exists \
        --no-owner \
        "${BACKUP_FILE}"
    unset PGPASSWORD
else
    SQLITE_PATH="${DB_NAME:-db.sqlite3}"
    if [[ "${SQLITE_PATH}" != /* ]]; then
        SQLITE_PATH="${APP_DIR}/${SQLITE_PATH}"
    fi
    TMP_RESTORE="${SQLITE_PATH}.restoring.$$"
    if [[ "${BACKUP_FILE}" == *.gz ]]; then
        gzip -dc "${BACKUP_FILE}" > "${TMP_RESTORE}"
    else
        cp "${BACKUP_FILE}" "${TMP_RESTORE}"
    fi
    sqlite3 "${TMP_RESTORE}" "PRAGMA integrity_check;" | grep -qx "ok"
    mv "${TMP_RESTORE}" "${SQLITE_PATH}"
    chmod 640 "${SQLITE_PATH}"
fi

echo "Database restore completed successfully from ${BACKUP_FILE}"
