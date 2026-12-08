#!/usr/bin/env bash
# One-button stopper: cleanly stops AquaPro start.sh, backend, and frontend.
#
# Usage:
#   ./stop.sh                    # default: backend :8000, frontend :3000
#   FRONTEND_PORT=3001 ./stop.sh # override frontend port

set -euo pipefail

# --- Configuration ---
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_PORT="${BACKEND_PORT:-8000}"
FRONTEND_PORT="${FRONTEND_PORT:-3000}"

# --- Colors ---
if [[ -t 1 ]]; then
  C_RED=$'\033[0;31m'
  C_GREEN=$'\033[0;32m'
  C_YELLOW=$'\033[0;33m'
  C_BLUE=$'\033[0;34m'
  C_BOLD=$'\033[1m'
  C_RESET=$'\033[0m'
else
  C_RED='' C_GREEN='' C_YELLOW='' C_BLUE='' C_BOLD='' C_RESET=''
fi

log()  { echo "${C_BLUE}[stop]${C_RESET} $*"; }
ok()   { echo "${C_GREEN}[ok]${C_RESET}   $*"; }
warn() { echo "${C_YELLOW}[warn]${C_RESET} $*"; }

stopped_any=0

# Build set of ancestor PIDs (so e.g. `bash -c "./stop.sh && ./start.sh"` never kills itself)
declare -A ANCESTOR_PIDS=()
_pid="$$"
while [[ -n "$_pid" && "$_pid" -gt 1 ]]; do
  ANCESTOR_PIDS["$_pid"]=1
  _pid="$(ps -o ppid= -p "$_pid" 2>/dev/null | tr -d ' ' || true)"
done

kill_pids() {
  local label="$1"
  shift
  local pids=()
  local pid
  for pid in "$@"; do
    [[ -n "$pid" && -z "${ANCESTOR_PIDS[$pid]:-}" ]] || continue
    if kill -0 "$pid" 2>/dev/null; then
      pids+=("$pid")
    fi
  done

  if (( ${#pids[@]} == 0 )); then
    return 0
  fi

  stopped_any=1
  log "Stopping ${label} (PIDs: ${pids[*]})..."
  kill "${pids[@]}" 2>/dev/null || true

  local elapsed=0
  while (( elapsed < 5 )); do
    local alive=()
    for pid in "${pids[@]}"; do
      if kill -0 "$pid" 2>/dev/null; then
        alive+=("$pid")
      fi
    done
    if (( ${#alive[@]} == 0 )); then
      ok "${label} stopped."
      return 0
    fi
    sleep 1
    elapsed=$((elapsed + 1))
  done

  local remaining=()
  for pid in "${pids[@]}"; do
    if kill -0 "$pid" 2>/dev/null; then
      remaining+=("$pid")
    fi
  done
  if (( ${#remaining[@]} > 0 )); then
    warn "Force-killing ${label} (PIDs: ${remaining[*]})..."
    kill -9 "${remaining[@]}" 2>/dev/null || true
    sleep 1
  fi
  ok "${label} stopped."
}

port_pids() {
  local port="$1"
  if command -v lsof >/dev/null 2>&1; then
    lsof -ti ":${port}" 2>/dev/null || true
  elif command -v ss >/dev/null 2>&1; then
    ss -tlnp "sport = :${port}" 2>/dev/null | grep -oE 'pid=[0-9]+' | cut -d= -f2 | sort -u || true
  elif command -v fuser >/dev/null 2>&1; then
    fuser "${port}/tcp" 2>/dev/null | tr -s ' ' '\n' | grep -E '^[0-9]+$' || true
  fi
}

# 1. Stop any running start.sh wrapper (triggers its cleanup trap too)
mapfile -t start_pids < <(pgrep -f "(^|[ /])start\.sh($| )" 2>/dev/null || true)
if (( ${#start_pids[@]} > 0 )); then
  kill_pids "start.sh" "${start_pids[@]}"
fi

# 2. Stop any lingering AquaPro backend / frontend processes in this workspace
mapfile -t backend_proc_pids < <(pgrep -f "${ROOT_DIR}/venv/.*uvicorn" 2>/dev/null || true)
if (( ${#backend_proc_pids[@]} > 0 )); then
  kill_pids "Backend (uvicorn)" "${backend_proc_pids[@]}"
fi

mapfile -t frontend_proc_pids < <(pgrep -f "${ROOT_DIR}/frontend/(node_modules|\.next)" 2>/dev/null || true)
if (( ${#frontend_proc_pids[@]} > 0 )); then
  kill_pids "Frontend (Next.js)" "${frontend_proc_pids[@]}"
fi

# 3. Sweep configured ports in case child/worker processes are still bound
mapfile -t port_backend_pids < <(port_pids "$BACKEND_PORT")
if (( ${#port_backend_pids[@]} > 0 )); then
  kill_pids "Backend port :${BACKEND_PORT}" "${port_backend_pids[@]}"
fi

mapfile -t port_frontend_pids < <(port_pids "$FRONTEND_PORT")
if (( ${#port_frontend_pids[@]} > 0 )); then
  kill_pids "Frontend port :${FRONTEND_PORT}" "${port_frontend_pids[@]}"
fi

# 4. Stop any leftover log tailer launched by start.sh
mapfile -t tail_pids < <(pgrep -f "tail -F /tmp/trading-agent-backend\.log /tmp/trading-agent-frontend\.log" 2>/dev/null || true)
if (( ${#tail_pids[@]} > 0 )); then
  kill_pids "log tailer" "${tail_pids[@]}"
fi

if (( stopped_any == 0 )); then
  ok "No running AquaPro servers found on :${BACKEND_PORT} or :${FRONTEND_PORT}."
else
  ok "${C_BOLD}AquaPro stopped.${C_RESET}"
fi
