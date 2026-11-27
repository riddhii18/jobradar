#!/usr/bin/env bash
# Nightly Postgres backup. Runs inside the `backup` container (see docker-compose.yml).
#   bash backup.sh      loop: dump every night at BACKUP_HOUR_UTC, keep BACKUP_KEEP_DAYS days
#   bash backup.sh now  one dump right away, then exit
# Connection settings come from PGHOST/PGUSER/PGPASSWORD/PGDATABASE.
# Restore: see docs/deploy-oracle.md ("Backups").
set -euo pipefail # pipefail: a failing pg_dump fails the whole "pg_dump | gzip"

BACKUP_DIR=/backups
HOUR=${BACKUP_HOUR_UTC:-3}
KEEP_DAYS=${BACKUP_KEEP_DAYS:-14}
umask 077 # dumps contain your data: readable by the owner only

dump() {
    file="$BACKUP_DIR/jobradar-$(date -u +%Y-%m-%d_%H%M).sql.gz"
    # --clean --if-exists: the dump drops and recreates objects, so restoring over an
    # existing database works. Written to .tmp first so a failed dump never looks complete.
    if pg_dump --clean --if-exists --no-owner | gzip > "$file.tmp"; then
        mv "$file.tmp" "$file"
        # Hand the file to whoever owns the backups folder (the deploy user), so it can
        # be copied off the server without sudo.
        chown "$(stat -c %u:%g "$BACKUP_DIR")" "$file"
        echo "backup: wrote $file ($(du -h "$file" | cut -f1))"
    else
        rm -f "$file.tmp"
        echo "backup: pg_dump FAILED" >&2
    fi
    # Delete dumps older than KEEP_DAYS days.
    find "$BACKUP_DIR" -name 'jobradar-*.sql.gz' -mtime +"$((KEEP_DAYS - 1))" -print -delete
}

if [ "${1:-}" = "now" ]; then
    dump
    exit 0
fi

while true; do
    now=$(date -u +%s)
    next=$(date -u -d "today ${HOUR}:00" +%s)
    [ "$next" -le "$now" ] && next=$(date -u -d "tomorrow ${HOUR}:00" +%s)
    echo "backup: next dump at $(date -u -d "@$next" '+%Y-%m-%d %H:%M') UTC"
    sleep $((next - now))
    dump
done
