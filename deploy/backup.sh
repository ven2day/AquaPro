#!/usr/bin/env bash
# Online-safe backup for AquaPro SQLite DB (WAL-safe) & agent BM25 memories.
# Run as user `aquapro` (e.g., daily cron/systemd timer).
set -euo pipefail

umask 0077

AQUAPRO_HOME="${AQUAPRO_HOME:-/var/lib/aquapro}"
BACKUP_DIR="${AQUAPRO_HOME}/backups"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
DB_PATH="${AQUAPRO_HOME}/trading_agent.db"
MEMORY_DIR="${AQUAPRO_HOME}/memory"

mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"

if [[ -f "$DB_PATH" ]]; then
  OUT_DB="${BACKUP_DIR}/trading_agent_${STAMP}.db"
  python3 - "$DB_PATH" "$OUT_DB" <<'PY'
import sqlite3
import sys

src_path, dst_path = sys.argv[1], sys.argv[2]
with sqlite3.connect(src_path, timeout=30.0) as src, sqlite3.connect(dst_path) as dst:
    src.backup(dst)
PY
  chmod 600 "$OUT_DB"
  echo "[backup] SQLite backed up -> ${OUT_DB}"
else
  echo "[backup] No SQLite DB found at ${DB_PATH}; skipping."
fi

if [[ -d "$MEMORY_DIR" ]]; then
  OUT_MEM="${BACKUP_DIR}/memory_${STAMP}.tar.gz"
  tar -czf "$OUT_MEM" -C "$AQUAPRO_HOME" memory
  chmod 600 "$OUT_MEM"
  echo "[backup] Agent memories backed up -> ${OUT_MEM}"
fi

# Retain last 14 days of backups
find "$BACKUP_DIR" -maxdepth 1 -type f \( -name "trading_agent_*.db" -o -name "memory_*.tar.gz" \) -mtime +14 -delete
