#!/usr/bin/env bash
# Build & deploy AquaPro on Ubuntu behind Nginx + systemd.
# Usage: sudo -u aquapro bash deploy/deploy.sh (followed by sudo systemctl restart aquapro-backend aquapro-frontend)
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

echo "[1/5] Updating Python dependencies..."
if [[ ! -d ".venv" ]]; then
  python3 -m venv .venv
fi
.venv/bin/pip install --upgrade pip -q
.venv/bin/pip install -r requirements.txt -q
.venv/bin/pip install -e . --no-deps -q

echo "[2/5] Running production security pre-flight..."
.venv/bin/python deploy/preflight_prod.py

echo "[3/5] Building Next.js production bundle (same-origin /api)..."
pushd frontend >/dev/null
npm ci --no-audit --no-fund
NEXT_PUBLIC_API_URL="" npm run build
popd >/dev/null

echo "[4/5] Running backend test suite..."
.venv/bin/python -m pytest -q

echo "[5/5] Build & checks complete."
echo "Next, restart services as root/sudo:"
echo "  sudo systemctl restart aquapro-backend aquapro-frontend"
echo "  curl -fsS http://127.0.0.1:8000/api/health"
