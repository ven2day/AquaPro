# AquaPro Ubuntu Production Deployment & Security Guide

This directory contains production configuration templates for deploying AquaPro on **Ubuntu 22.04 / 24.04 LTS** behind **Nginx (HTTPS)** and **systemd**.

## Files Included
- `aquapro-backend.service` — FastAPI / Uvicorn systemd unit (`127.0.0.1:8000`, `--workers 1`, systemd sandboxing)
- `aquapro-frontend.service` — Next.js production server systemd unit (`127.0.0.1:3000`, `next start`)
- `nginx-aquapro.conf` — TLS reverse proxy with same-origin `/api/` HTTP + WebSocket upgrades, HSTS/security headers, and `/api/auth/login` brute-force rate limiting
- `.env.prod.example` — Production `.env` template (`TRADINGAGENTS_AUTH_MODE=public`)
- `preflight_prod.py` — Security & environment pre-flight validator
- `backup.sh` — Online-safe SQLite WAL backup + agent memory archive script
- `deploy.sh` — Reproducible build & test script

---

## 1. System Prerequisites & Dedicated User

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip nginx certbot python3-certbot-nginx ufw sqlite3

# Install Node.js 20+ LTS (if not installed)
curl -fsSL https://deb.nodesource.com/setup_20.x | sudo -E bash -
sudo apt install -y nodejs

# Create unprivileged service user & directories
sudo useradd --system --home /opt/aquapro --shell /usr/sbin/nologin aquapro
sudo mkdir -p /opt/aquapro /var/lib/aquapro
sudo chown -R aquapro:aquapro /opt/aquapro /var/lib/aquapro
sudo chmod 700 /var/lib/aquapro
```

---

## 2. Clone / Copy App & Configure `.env`

```bash
# Place repository in /opt/aquapro and ensure ownership:
sudo chown -R aquapro:aquapro /opt/aquapro

# Create production .env from template
sudo -u aquapro cp /opt/aquapro/deploy/.env.prod.example /opt/aquapro/.env
sudo chmod 600 /opt/aquapro/.env
```

Edit `/opt/aquapro/.env` with your real values:
1. `TRADINGAGENTS_AUTH_MODE=public`
2. `FRONTEND_URL=https://your-domain.com` (**must be `https://`**)
3. `TRADINGAGENTS_AUTH_USERNAME` and a strong random `TRADINGAGENTS_AUTH_PASSWORD` (`python3 -c "import secrets; print(secrets.token_urlsafe(32))"`)
4. `GOOGLE_API_KEY` and (optionally) `ATLASPRO_DHAN_*` credentials (`totp_pin` mode recommended on headless servers).

---

## 3. Build & Run Security Pre-Flight

```bash
sudo -u aquapro bash /opt/aquapro/deploy/deploy.sh
```

This creates `.venv`, validates `.env` permissions & auth configuration via `preflight_prod.py`, builds the Next.js production bundle (`NEXT_PUBLIC_API_URL=""` for same-origin `/api` + `wss://`), and runs `pytest`.

---

## 4. Install `systemd` Services (Backend Must Run `--workers 1`)

> **Important:** `aquapro-backend.service` intentionally sets `--workers 1` because background loops (`live_cache_refresher`, `auto_scanner`), in-memory OHLCV/news caches, and active WebSocket task state live inside the backend process.

```bash
sudo cp /opt/aquapro/deploy/aquapro-backend.service /etc/systemd/system/
sudo cp /opt/aquapro/deploy/aquapro-frontend.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now aquapro-backend aquapro-frontend

# Verify both services are active and bound only to 127.0.0.1
sudo systemctl status aquapro-backend aquapro-frontend --no-pager
ss -tulpn | grep -E '3000|8000'
```

---

## 5. Configure Nginx, TLS & Firewall (`ufw`)

```bash
# Update server_name & cert paths in nginx-aquapro.conf
sudo cp /opt/aquapro/deploy/nginx-aquapro.conf /etc/nginx/sites-available/aquapro
sudo nano /etc/nginx/sites-available/aquapro   # replace app.example.com with your domain
sudo ln -sf /etc/nginx/sites-available/aquapro /etc/nginx/sites-enabled/aquapro
sudo rm -f /etc/nginx/sites-enabled/default

# Obtain Let's Encrypt TLS certificate & reload Nginx
sudo certbot --nginx -d your-domain.com
sudo nginx -t && sudo systemctl reload nginx

# Firewall: expose only SSH, HTTP (redirect), and HTTPS
sudo ufw allow OpenSSH
sudo ufw allow 'Nginx Full'
sudo ufw --force enable
sudo ufw status
```

---

## 6. Daily Encrypted/Private Backups

Add a daily cron job for user `aquapro` (`sudo crontab -u aquapro -e`):

```cron
15 2 * * * AQUAPRO_HOME=/var/lib/aquapro /bin/bash /opt/aquapro/deploy/backup.sh >> /var/lib/aquapro/backups/backup.log 2>&1
```

---

## 7. Post-Deploy Verification

1. `curl -fsS http://127.0.0.1:8000/api/health` returns `{"status":"ok",...}`.
2. Visiting `https://your-domain.com` redirects to `/login` (HTTP redirects to HTTPS).
3. Submitting wrong credentials >5 times in 1 minute on `/api/auth/login` returns `429 Too Many Requests`.
4. Signing in establishes `HttpOnly; Secure; SameSite=Lax` cookies, WebSocket streams (`/analysis` / `/backtest`) connect over `wss://`, and the Next.js dev badge (`N`) is absent.
