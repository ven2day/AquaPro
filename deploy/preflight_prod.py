#!/usr/bin/env python3
"""Production security & environment pre-flight check for Ubuntu deployments.

Run before starting systemd services:
    /opt/aquapro/.venv/bin/python deploy/preflight_prod.py
"""

from __future__ import annotations

import os
from pathlib import Path
import stat
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv

WEAK_PASSWORDS = {
    "",
    "localadmin",
    "admin",
    "password",
    "123456",
    "change-this-public-password",
    "change-this-password",
    "replace-with-strong-32-char-random-password",
    "choose-a-local-secret",
}
PLACEHOLDER_DOMAINS = {"app.example.com", "portfolio.example", "example.com"}


def _check_posix_private(path: Path, expected_max_mode: int, label: str, errors: list[str]) -> None:
    if os.name == "nt" or not path.exists():
        return
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077:
        errors.append(
            f"{label} ({path}) has overly permissive mode {oct(mode)}; run `chmod {oct(expected_max_mode)[2:]} {path}`"
        )


def main() -> int:
    env_path = ROOT / ".env"
    if not env_path.exists():
        print(f"[FAIL] Missing {env_path}. Copy deploy/.env.prod.example to .env first.")
        return 1

    load_dotenv(env_path, override=True)

    errors: list[str] = []
    warnings: list[str] = []

    auth_mode = (os.getenv("TRADINGAGENTS_AUTH_MODE") or "").strip().lower()
    if auth_mode not in {"public", "production", "prod"}:
        errors.append("TRADINGAGENTS_AUTH_MODE must be 'public' for server deployment.")

    frontend_url = (os.getenv("FRONTEND_URL") or "").strip()
    if not frontend_url.startswith("https://"):
        errors.append("FRONTEND_URL must start with 'https://' in public/production mode.")
    else:
        from urllib.parse import urlsplit

        host = (urlsplit(frontend_url).hostname or "").lower()
        if host in PLACEHOLDER_DOMAINS:
            errors.append(f"FRONTEND_URL still uses placeholder host '{host}'.")

    username = (os.getenv("TRADINGAGENTS_AUTH_USERNAME") or "").strip()
    if not username or username.startswith("replace-with"):
        errors.append("TRADINGAGENTS_AUTH_USERNAME must be set to a non-placeholder username.")

    password = (os.getenv("TRADINGAGENTS_AUTH_PASSWORD") or "").strip()
    if password.lower() in WEAK_PASSWORDS or len(password) < 16:
        errors.append("TRADINGAGENTS_AUTH_PASSWORD must be >= 16 characters and non-default.")

    next_public_api = (os.getenv("NEXT_PUBLIC_API_URL") or "").strip()
    if next_public_api:
        warnings.append(
            "NEXT_PUBLIC_API_URL is set; leave it empty for same-origin Nginx/Caddy proxying to avoid CORS/cookie issues."
        )

    google_key = (os.getenv("GOOGLE_API_KEY") or "").strip()
    if not google_key or google_key.startswith("your_") or google_key.startswith("replace-with"):
        warnings.append("GOOGLE_API_KEY is not set in .env (can still be configured in UI Settings -> SQLite).")

    _check_posix_private(env_path, 0o600, ".env", errors)

    data_home = Path(
        os.path.expanduser(os.getenv("AQUAPRO_HOME") or os.getenv("TRADINGAGENTS_HOME") or "~/.tradingagents")
    ).resolve()
    if data_home.exists():
        _check_posix_private(data_home, 0o700, "Data directory", errors)
        db_path = data_home / "trading_agent.db"
        _check_posix_private(db_path, 0o600, "SQLite database", errors)
    else:
        warnings.append(f"Data directory {data_home} does not exist yet (will be created on first start).")

    # Verify backend auth module validates config cleanly without RuntimeError
    try:
        from backend import auth as _auth

        if not _auth.public_mode():
            errors.append("backend.auth.public_mode() evaluated to False.")
        if not _auth.auth_required():
            errors.append("backend.auth.auth_required() evaluated to False.")
        _auth.frontend_url()
    except Exception as exc:
        errors.append(f"backend.auth configuration check failed: {exc}")

    for w in warnings:
        print(f"[WARN] {w}")

    if errors:
        for e in errors:
            print(f"[FAIL] {e}")
        return 1

    print("[OK] AquaPro Ubuntu production pre-flight checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
