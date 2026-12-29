#!/usr/bin/env bash
#
# deploy.sh — Back up the SQLite DB, pull latest main, rebuild, and verify.
# Preserves the live VPS database across git resets and auto-rolls back if
# the updated containers fail to start cleanly.
#
# This script is called by the forced-command SSH key from GitHub Actions.
# It should live on the VPS at ~/vinyl-recorder/scripts/deploy.sh and be executable.

set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
DB_FILE="${REPO_DIR}/data/vinyl_collection.db"
BACKUP_DIR="${BACKUP_DIR:-$HOME/vinyl-recorder-backups}"
KEEP_BACKUPS="${KEEP_BACKUPS:-30}"
STATE_FILE="${REPO_DIR}/.last-good-sha"
COMPOSE=(docker compose -f docker-compose.yml -f docker-compose.prod.yml)
HEALTH_WAIT=10
HEALTH_RETRIES=6

BACKUP_FILE=""
BEFORE_COUNTS=""
STOPPED=0
ROLLED_BACK=0

cd "$REPO_DIR"

db_counts() {
    python3 - "$1" <<'PY'
import sqlite3, sys

db_path = sys.argv[1]
conn = sqlite3.connect(db_path)
try:
    albums = conn.execute("SELECT COUNT(*) FROM albums").fetchone()[0]
    tables = {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    to_buy = conn.execute("SELECT COUNT(*) FROM to_buy").fetchone()[0] if "to_buy" in tables else 0
    print(f"albums={albums} to_buy={to_buy}")
finally:
    conn.close()
PY
}

backup_db() {
    mkdir -p "$BACKUP_DIR"
    local ts
    ts="$(date +%Y%m%d-%H%M%S)"
    BACKUP_FILE="${BACKUP_DIR}/vinyl_collection-${ts}.db"

    echo "==> Backing up database to ${BACKUP_FILE}..."
    python3 - "$DB_FILE" "$BACKUP_FILE" <<'PY'
import sqlite3, sys

src_path, dst_path = sys.argv[1], sys.argv[2]
src = sqlite3.connect(src_path)
dst = sqlite3.connect(dst_path)
try:
    src.backup(dst)
    result = dst.execute("PRAGMA integrity_check").fetchone()[0]
    if result != "ok":
        raise RuntimeError(f"Backup integrity check failed: {result}")
finally:
    dst.close()
    src.close()
PY

    BEFORE_COUNTS="$(db_counts "$BACKUP_FILE")"
    echo "==> Backup verified (${BEFORE_COUNTS})."

    # Keep only the most recent KEEP_BACKUPS snapshots
    local old_backups
    old_backups="$(ls -1t "${BACKUP_DIR}"/vinyl_collection-*.db 2>/dev/null | tail -n +$((KEEP_BACKUPS + 1)) || true)"
    if [ -n "$old_backups" ]; then
        echo "$old_backups" | xargs -r rm -f
    fi
}

restore_db() {
    if [ -z "$BACKUP_FILE" ] || [ ! -f "$BACKUP_FILE" ]; then
        return 0
    fi
    echo "==> Restoring live database from verified backup..."
    mkdir -p "$(dirname "$DB_FILE")"
    cp "$BACKUP_FILE" "$DB_FILE"
    rm -f "${DB_FILE}-wal" "${DB_FILE}-shm"

    local after_counts
    after_counts="$(db_counts "$DB_FILE")"
    if [ "$after_counts" != "$BEFORE_COUNTS" ]; then
        echo "==> ERROR: DB count mismatch after restore! Before: ${BEFORE_COUNTS}, After: ${after_counts}" >&2
        return 1
    fi
    echo "==> Database intact (${after_counts})."
}

service_status() {
    local service="$1"
    local field="$2"
    "${COMPOSE[@]}" ps --format json 2>/dev/null | python3 -c '
import json, sys

service, field = sys.argv[1], sys.argv[2]
raw = sys.stdin.read().strip()
if not raw:
    print("unknown")
    raise SystemExit(0)

items = json.loads(raw) if raw.startswith("[") else [json.loads(line) for line in raw.splitlines() if line.strip()]

for item in items:
    if item.get("Service") == service:
        print(item.get(field) or item.get("State") or "unknown")
        raise SystemExit(0)
print("unknown")
' "$service" "$field"
}

on_unexpected_exit() {
    local rc=$?
    if [ "$rc" -ne 0 ] && [ "$STOPPED" -eq 1 ] && [ "$ROLLED_BACK" -eq 0 ]; then
        echo "==> Deploy exited unexpectedly; ensuring previous containers are running..." >&2
        restore_db || true
        "${COMPOSE[@]}" up -d || true
    fi
}
trap on_unexpected_exit EXIT

PREV_SHA=$(git rev-parse HEAD)
echo "==> Current commit: ${PREV_SHA:0:7}"

echo "==> Fetching latest main..."
git fetch origin main
NEW_SHA=$(git rev-parse origin/main)
echo "==> Target commit: ${NEW_SHA:0:7}"

if [ "$PREV_SHA" = "$NEW_SHA" ]; then
    echo "==> Already up to date. Nothing to deploy."
    exit 0
fi

echo "$PREV_SHA" > "$STATE_FILE"

echo "==> Stopping containers for clean database backup..."
"${COMPOSE[@]}" stop
STOPPED=1

if [ -f "$DB_FILE" ]; then
    backup_db
else
    echo "==> WARNING: ${DB_FILE} not found; skipping backup."
fi

echo "==> Updating code to ${NEW_SHA:0:7}..."
git reset --hard "$NEW_SHA"

# Always preserve the live VPS DB even while data/vinyl_collection.db is tracked in git
# (or if a future commit untracks it).
restore_db

echo "==> Rebuilding and starting containers..."
"${COMPOSE[@]}" up -d --build
STOPPED=0

echo "==> Waiting for services to become healthy..."
for i in $(seq 1 "$HEALTH_RETRIES"); do
    sleep "$HEALTH_WAIT"

    WEB_HEALTH="$(service_status "vinyl-web" "Health")"
    WEB_STATE="$(service_status "vinyl-web" "State")"
    BOT_STATE="$(service_status "vinyl-bot" "State")"

    echo "==> Check ${i}/${HEALTH_RETRIES}: vinyl-web=${WEB_HEALTH} (${WEB_STATE}), vinyl-bot=${BOT_STATE}"

    if [ "$WEB_HEALTH" = "healthy" ] && [ "$BOT_STATE" = "running" ]; then
        echo "==> Deploy successful! ${NEW_SHA:0:7} is live."
        exit 0
    fi

    if [ "$WEB_STATE" = "exited" ] || [ "$WEB_STATE" = "dead" ] || [ "$BOT_STATE" = "exited" ] || [ "$BOT_STATE" = "dead" ]; then
        echo "==> A container has stopped. Triggering rollback."
        break
    fi
done

echo "==> Deploy FAILED. Rolling back to ${PREV_SHA:0:7}..."
ROLLED_BACK=1
"${COMPOSE[@]}" stop || true
git checkout "$PREV_SHA"
restore_db || true
"${COMPOSE[@]}" up -d --build
echo "==> Rollback complete."
exit 1
