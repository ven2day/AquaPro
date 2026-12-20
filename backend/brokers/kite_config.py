"""Zerodha Kite Connect v3 configuration loader & masked status helper (server-side only).

Supports KITE_API_KEY, KITE_API_SECRET, ZERODHA_CLIENT_ID / KITE_USER_ID
(plus ATLASPRO_KITE_* / AQUAPRO_KITE_* aliases) and SQLite settings.
Credentials and access tokens are NEVER returned unmasked to browser clients.
"""

from __future__ import annotations

import hashlib
import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from backend.db import get_setting, set_setting

IST = timezone(timedelta(hours=5, minutes=30))

KITE_SETTING_KEYS = {
    "api_key": "kite_api_key",
    "api_secret": "kite_api_secret",
    "user_id": "kite_user_id",
    "user_name": "kite_user_name",
    "access_token": "kite_access_token",
    "token_date": "kite_access_token_date",
    "token_updated_at": "kite_token_updated_at",
    "token_invalid_fp": "kite_token_invalid_fp",
    "token_error": "kite_token_error",
}

_KITE_STATUS_LOCK = threading.Lock()
_KITE_VERIFY_TTL_SECONDS = 60.0
_KITE_VERIFY_CACHE: dict[str, dict[str, Any]] = {}


def _env(*names: str, default: str = "") -> str:
    for name in names:
        val = (os.getenv(name) or "").strip()
        if val:
            return val
    return default


def _mask(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 6:
        return "****"
    return f"{value[:2]}...{value[-4:]}"


def current_ist_date() -> str:
    return datetime.now(IST).date().isoformat()


def kite_token_fingerprint(api_key: str, access_token: str) -> str:
    raw = f"{(api_key or '').strip()}:{(access_token or '').strip()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def clear_kite_token_verification_cache() -> None:
    with _KITE_STATUS_LOCK:
        _KITE_VERIFY_CACHE.clear()
    try:
        set_setting(KITE_SETTING_KEYS["token_invalid_fp"], "")
        set_setting(KITE_SETTING_KEYS["token_error"], "")
    except Exception:
        pass


def mark_kite_token_valid(
    access_token: str,
    api_key: str = "",
    profile: dict[str, Any] | None = None,
) -> None:
    if not access_token:
        return
    fp = kite_token_fingerprint(api_key, access_token)
    with _KITE_STATUS_LOCK:
        _KITE_VERIFY_CACHE[fp] = {
            "valid": True,
            "verified": True,
            "error": "",
            "checked_at": time.monotonic(),
            "profile": profile or {},
        }
    try:
        cur_fp = (get_setting(KITE_SETTING_KEYS["token_invalid_fp"]) or "").strip()
        if cur_fp:
            set_setting(KITE_SETTING_KEYS["token_invalid_fp"], "")
            set_setting(KITE_SETTING_KEYS["token_error"], "")
    except Exception:
        pass


def mark_kite_token_invalid(access_token: str, reason: str, api_key: str = "") -> None:
    if not access_token:
        return
    fp = kite_token_fingerprint(api_key, access_token)
    clean_reason = (reason or "Kite access token is invalid or expired").strip()
    with _KITE_STATUS_LOCK:
        _KITE_VERIFY_CACHE[fp] = {
            "valid": False,
            "verified": True,
            "error": clean_reason,
            "checked_at": time.monotonic(),
            "profile": {},
        }
    try:
        set_setting(KITE_SETTING_KEYS["token_invalid_fp"], fp)
        set_setting(KITE_SETTING_KEYS["token_error"], clean_reason[:500])
    except Exception:
        pass


def is_kite_token_known_invalid(cfg: "KiteConfig | None" = None) -> tuple[bool, str]:
    c = cfg or load_kite_config()
    if not (c.api_key and c.access_token):
        return False, ""
    fp = kite_token_fingerprint(c.api_key, c.access_token)
    with _KITE_STATUS_LOCK:
        cached = _KITE_VERIFY_CACHE.get(fp)
        if cached is not None:
            if cached.get("valid") is False:
                return True, str(cached.get("error") or "Kite access token is invalid or expired")
            if cached.get("valid") is True:
                return False, ""
    try:
        invalid_fp = (get_setting(KITE_SETTING_KEYS["token_invalid_fp"]) or "").strip()
        if invalid_fp and invalid_fp == fp:
            return True, (get_setting(KITE_SETTING_KEYS["token_error"]) or "Kite access token is invalid or expired").strip()
    except Exception:
        pass
    return False, ""


@dataclass
class KiteConfig:
    api_base_url: str
    login_base_url: str
    api_key: str
    api_secret: str
    user_id: str
    user_name: str
    access_token: str
    token_date: str
    timeout_seconds: float


def load_kite_config() -> KiteConfig:
    """Resolve active Kite Connect v3 config (.env takes precedence when non-empty, else SQLite)."""
    api_key = _env("KITE_API_KEY", "ATLASPRO_KITE_API_KEY", "AQUAPRO_KITE_API_KEY") or (
        get_setting(KITE_SETTING_KEYS["api_key"]) or ""
    ).strip()
    api_secret = _env("KITE_API_SECRET", "ATLASPRO_KITE_API_SECRET", "AQUAPRO_KITE_API_SECRET") or (
        get_setting(KITE_SETTING_KEYS["api_secret"]) or ""
    ).strip()
    user_id = (
        _env("ZERODHA_CLIENT_ID", "KITE_USER_ID", "KITE_CLIENT_ID", "ATLASPRO_KITE_USER_ID", "AQUAPRO_KITE_CLIENT_ID")
        or (get_setting(KITE_SETTING_KEYS["user_id"]) or "").strip()
    ).upper()
    user_name = (get_setting(KITE_SETTING_KEYS["user_name"]) or "").strip()
    access_token = _env("KITE_ACCESS_TOKEN", "ATLASPRO_KITE_ACCESS_TOKEN", "AQUAPRO_KITE_ACCESS_TOKEN") or (
        get_setting(KITE_SETTING_KEYS["access_token"]) or ""
    ).strip()
    token_date = _env("KITE_ACCESS_TOKEN_DATE") or (get_setting(KITE_SETTING_KEYS["token_date"]) or "").strip()
    return KiteConfig(
        api_base_url=_env("KITE_API_BASE_URL", default="https://api.kite.trade").rstrip("/"),
        login_base_url=_env("KITE_LOGIN_URL", default="https://kite.zerodha.com/connect/login").rstrip("/"),
        api_key=api_key,
        api_secret=api_secret,
        user_id=user_id,
        user_name=user_name,
        access_token=access_token,
        token_date=token_date,
        timeout_seconds=10.0,
    )


def save_kite_credentials(
    api_key: str | None = None,
    api_secret: str | None = None,
    user_id: str | None = None,
    user_name: str | None = None,
    access_token: str | None = None,
    token_date: str | None = None,
    token_updated_at: str | None = None,
) -> None:
    """Persist user-supplied Kite credentials/session in SQLite settings (server-side only)."""
    updates = {
        "api_key": api_key,
        "api_secret": api_secret,
        "user_id": user_id.strip().upper() if isinstance(user_id, str) else user_id,
        "user_name": user_name,
        "access_token": access_token,
        "token_date": token_date,
        "token_updated_at": token_updated_at,
    }
    for field, value in updates.items():
        if value is not None:
            set_setting(KITE_SETTING_KEYS[field], value.strip())
    if access_token is not None or api_key is not None or api_secret is not None:
        clear_kite_token_verification_cache()


def clear_kite_session() -> None:
    save_kite_credentials(access_token="", token_date="", token_updated_at="")


def is_kite_configured() -> bool:
    cfg = load_kite_config()
    return bool(cfg.api_key and cfg.api_secret and cfg.access_token)


def get_kite_status(verify: bool | None = None) -> dict[str, Any]:
    """Return masked Kite Connect v3 status safe for browser UI display."""
    cfg = load_kite_config()
    has_app = bool(cfg.api_key and cfg.api_secret)
    has_token = bool(cfg.api_key and cfg.access_token)

    should_verify = has_token and (
        verify is True or (verify is None and not os.environ.get("PYTEST_CURRENT_TEST"))
    )
    if should_verify:
        fp = kite_token_fingerprint(cfg.api_key, cfg.access_token)
        need_probe = True
        with _KITE_STATUS_LOCK:
            cached = _KITE_VERIFY_CACHE.get(fp)
            if cached and (time.monotonic() - float(cached.get("checked_at", 0.0))) < _KITE_VERIFY_TTL_SECONDS:
                need_probe = False
        if need_probe:
            try:
                from backend.brokers._loop import run_sync
                from backend.brokers.kite import verify_kite_token_cached

                run_sync(verify_kite_token_cached())
                cfg = load_kite_config()
            except Exception:
                pass

    known_invalid, invalid_reason = is_kite_token_known_invalid(cfg)
    verified = False
    if has_token:
        fp = kite_token_fingerprint(cfg.api_key, cfg.access_token)
        with _KITE_STATUS_LOCK:
            cached = _KITE_VERIFY_CACHE.get(fp)
            if cached:
                verified = bool(cached.get("verified"))

    token_active = bool(has_token and has_app and not known_invalid)
    return {
        "configured": has_app,
        "has_api_key": bool(cfg.api_key),
        "has_api_secret": bool(cfg.api_secret),
        "has_client_id": bool(cfg.user_id),
        "has_token": has_token,
        "token_active": token_active,
        "token_valid": token_active,
        "token_verified": verified,
        "token_error": invalid_reason if known_invalid else "",
        "masked_api_key": _mask(cfg.api_key),
        "masked_client_id": _mask(cfg.user_id) if cfg.user_id else "",
        "user_name": cfg.user_name,
        "token_date": cfg.token_date,
        "token_updated_at": get_setting(KITE_SETTING_KEYS["token_updated_at"]) or "",
        "read_only": True,
    }
