"""DhanHQ v2 configuration loader & masked status helper (server-side only).

Supports ATLASPRO_DHAN_*, ATLASPRO_CANDLE_*, ATLASPRO_LIVE_* environment variables
(and AQUAPRO_DHAN_* aliases) plus encrypted/local SQLite settings for UI-configured tokens.
Credentials are NEVER returned unmasked to browser clients.
"""

from __future__ import annotations

import hashlib
import os
import threading
import time
from dataclasses import dataclass
from typing import Any

from backend.db import get_setting, set_setting

SETTING_KEYS = {
    "client_id": "dhan_client_id",
    "access_token": "dhan_access_token",
    "token_expires_at": "dhan_token_expires_at",
    "token_updated_at": "dhan_token_updated_at",
    "auth_mode": "dhan_auth_mode",
    "api_key": "dhan_api_key",
    "api_secret": "dhan_api_secret",
    "pin": "dhan_pin",
    "totp_secret": "dhan_totp_secret",
    "auth_failures": "dhan_auth_consecutive_failures",
    "token_invalid_fp": "dhan_token_invalid_fp",
    "token_error": "dhan_token_error",
}

_TOKEN_STATUS_LOCK = threading.Lock()
_TOKEN_VERIFY_TTL_SECONDS = 60.0
_TOKEN_VERIFY_CACHE: dict[str, dict[str, Any]] = {}


def token_fingerprint(client_id: str, access_token: str) -> str:
    raw = f"{(client_id or '').strip()}:{(access_token or '').strip()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def clear_dhan_token_verification_cache() -> None:
    with _TOKEN_STATUS_LOCK:
        _TOKEN_VERIFY_CACHE.clear()
    try:
        set_setting(SETTING_KEYS["token_invalid_fp"], "")
        set_setting(SETTING_KEYS["token_error"], "")
    except Exception:
        pass


def mark_dhan_token_valid(
    access_token: str,
    client_id: str = "",
    profile: dict[str, Any] | None = None,
) -> None:
    if not access_token:
        return
    fp = token_fingerprint(client_id, access_token)
    with _TOKEN_STATUS_LOCK:
        _TOKEN_VERIFY_CACHE[fp] = {
            "valid": True,
            "verified": True,
            "error": "",
            "checked_at": time.monotonic(),
            "profile": profile or {},
        }
    try:
        cur_fp = (get_setting(SETTING_KEYS["token_invalid_fp"]) or "").strip()
        if cur_fp == fp or cur_fp:
            set_setting(SETTING_KEYS["token_invalid_fp"], "")
            set_setting(SETTING_KEYS["token_error"], "")
    except Exception:
        pass


def mark_dhan_token_invalid(access_token: str, reason: str, client_id: str = "") -> None:
    if not access_token:
        return
    fp = token_fingerprint(client_id, access_token)
    clean_reason = (reason or "Invalid or expired DhanHQ access token").strip()
    with _TOKEN_STATUS_LOCK:
        _TOKEN_VERIFY_CACHE[fp] = {
            "valid": False,
            "verified": True,
            "error": clean_reason,
            "checked_at": time.monotonic(),
            "profile": {},
        }
    try:
        set_setting(SETTING_KEYS["token_invalid_fp"], fp)
        set_setting(SETTING_KEYS["token_error"], clean_reason[:500])
    except Exception:
        pass


def is_dhan_token_known_invalid(cfg: "DhanConfig | None" = None) -> tuple[bool, str]:
    c = cfg or load_dhan_config()
    if not (c.client_id and c.access_token):
        return False, ""
    fp = token_fingerprint(c.client_id, c.access_token)
    with _TOKEN_STATUS_LOCK:
        cached = _TOKEN_VERIFY_CACHE.get(fp)
        if cached is not None:
            if cached.get("valid") is False:
                return True, str(cached.get("error") or "DhanHQ access token is invalid or expired")
            if cached.get("valid") is True:
                return False, ""
    try:
        invalid_fp = (get_setting(SETTING_KEYS["token_invalid_fp"]) or "").strip()
        if invalid_fp and invalid_fp == fp:
            return True, (get_setting(SETTING_KEYS["token_error"]) or "DhanHQ access token is invalid or expired").strip()
    except Exception:
        pass
    return False, ""


def _env(*names: str, default: str = "") -> str:
    for name in names:
        val = (os.getenv(name) or "").strip()
        if val:
            return val
    return default


def _env_int(*names: str, default: int) -> int:
    raw = _env(*names)
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def _env_float(*names: str, default: float) -> float:
    raw = _env(*names)
    try:
        return float(raw) if raw else default
    except ValueError:
        return default


def _mask(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 8:
        return "****"
    return f"{value[:4]}...{value[-4:]}"


@dataclass
class DhanConfig:
    api_base_url: str
    auth_base_url: str
    ws_url: str
    auth_mode: str
    client_id: str
    access_token: str
    api_key: str
    api_secret: str
    pin: str
    totp_secret: str
    timeout_seconds: float
    connect_timeout_seconds: float
    auth_timeout_seconds: float
    max_attempts: int
    max_requests_per_second: float
    max_concurrent_requests: int
    intraday_window_days: int
    daily_window_days: int
    intraday_history_days: int
    candle_max_windows_per_request: int
    candle_request_deadline_seconds: float
    candle_settle_grace_minutes: int
    live_feed_mode: str
    live_max_subscriptions: int
    live_reconnect_initial_seconds: float
    live_reconnect_max_seconds: float
    live_reconnect_max_attempts: int
    auth_max_consecutive_failures: int


def load_dhan_config() -> DhanConfig:
    """Resolve active DhanHQ v2 config (env vars take precedence when non-empty, else SQLite)."""
    client_id = _env("ATLASPRO_DHAN_CLIENT_ID", "AQUAPRO_DHAN_CLIENT_ID", "DHAN_CLIENT_ID") or (
        get_setting(SETTING_KEYS["client_id"]) or ""
    ).strip()
    access_token = _env("ATLASPRO_DHAN_ACCESS_TOKEN", "AQUAPRO_DHAN_ACCESS_TOKEN", "DHAN_ACCESS_TOKEN") or (
        get_setting(SETTING_KEYS["access_token"]) or ""
    ).strip()
    api_key = _env("ATLASPRO_DHAN_API_KEY", "AQUAPRO_DHAN_API_KEY") or (
        get_setting(SETTING_KEYS["api_key"]) or ""
    ).strip()
    api_secret = _env("ATLASPRO_DHAN_API_SECRET", "AQUAPRO_DHAN_API_SECRET") or (
        get_setting(SETTING_KEYS["api_secret"]) or ""
    ).strip()
    pin = _env("ATLASPRO_DHAN_PIN", "AQUAPRO_DHAN_PIN") or (
        get_setting(SETTING_KEYS["pin"]) or ""
    ).strip()
    totp_secret = _env("ATLASPRO_DHAN_TOTP_SECRET", "AQUAPRO_DHAN_TOTP_SECRET") or (
        get_setting(SETTING_KEYS["totp_secret"]) or ""
    ).strip()
    auth_mode = (
        _env("ATLASPRO_DHAN_AUTH_MODE", "AQUAPRO_DHAN_AUTH_MODE")
        or (get_setting(SETTING_KEYS["auth_mode"]) or "auto").strip()
    ).lower()
    if auth_mode not in {"auto", "manual_token", "totp_pin", "api_key_consent"}:
        auth_mode = "auto"

    return DhanConfig(
        api_base_url=_env("ATLASPRO_DHAN_API_BASE_URL", "AQUAPRO_DHAN_API_BASE_URL", default="https://api.dhan.co/v2").rstrip("/"),
        auth_base_url=_env("ATLASPRO_DHAN_AUTH_BASE_URL", "AQUAPRO_DHAN_AUTH_BASE_URL", default="https://auth.dhan.co").rstrip("/"),
        ws_url=_env("ATLASPRO_DHAN_WS_URL", "AQUAPRO_DHAN_WS_URL", default="wss://api-feed.dhan.co"),
        auth_mode=auth_mode,
        client_id=client_id,
        access_token=access_token,
        api_key=api_key,
        api_secret=api_secret,
        pin=pin,
        totp_secret=totp_secret,
        timeout_seconds=_env_float("ATLASPRO_DHAN_TIMEOUT_SECONDS", default=10.0),
        connect_timeout_seconds=_env_float("ATLASPRO_DHAN_CONNECT_TIMEOUT_SECONDS", default=5.0),
        auth_timeout_seconds=_env_float("ATLASPRO_DHAN_AUTH_TIMEOUT_SECONDS", default=10.0),
        max_attempts=max(1, _env_int("ATLASPRO_DHAN_MAX_ATTEMPTS", default=3)),
        max_requests_per_second=max(0.5, _env_float("ATLASPRO_DHAN_MAX_REQUESTS_PER_SECOND", default=4.0)),
        max_concurrent_requests=max(1, _env_int("ATLASPRO_DHAN_MAX_CONCURRENT_REQUESTS", default=2)),
        intraday_window_days=max(1, _env_int("ATLASPRO_DHAN_INTRADAY_WINDOW_DAYS", default=90)),
        daily_window_days=max(1, _env_int("ATLASPRO_DHAN_DAILY_WINDOW_DAYS", default=1830)),
        intraday_history_days=max(1, _env_int("ATLASPRO_DHAN_INTRADAY_HISTORY_DAYS", default=1825)),
        candle_max_windows_per_request=max(1, _env_int("ATLASPRO_CANDLE_MAX_WINDOWS_PER_REQUEST", default=4)),
        candle_request_deadline_seconds=max(5.0, _env_float("ATLASPRO_CANDLE_REQUEST_DEADLINE_SECONDS", default=20.0)),
        candle_settle_grace_minutes=max(0, _env_int("ATLASPRO_CANDLE_SETTLE_GRACE_MINUTES", default=15)),
        live_feed_mode=_env("ATLASPRO_LIVE_FEED_MODE", default="quote").lower(),
        live_max_subscriptions=max(1, _env_int("ATLASPRO_LIVE_MAX_SUBSCRIPTIONS", default=100)),
        live_reconnect_initial_seconds=max(0.5, _env_float("ATLASPRO_LIVE_RECONNECT_INITIAL_SECONDS", default=1.0)),
        live_reconnect_max_seconds=max(1.0, _env_float("ATLASPRO_LIVE_RECONNECT_MAX_SECONDS", default=60.0)),
        live_reconnect_max_attempts=max(1, _env_int("ATLASPRO_LIVE_RECONNECT_MAX_ATTEMPTS", default=10)),
        auth_max_consecutive_failures=max(1, _env_int("ATLASPRO_DHAN_AUTH_MAX_CONSECUTIVE_FAILURES", default=3)),
    )


def save_dhan_credentials(
    client_id: str | None = None,
    access_token: str | None = None,
    auth_mode: str | None = None,
    api_key: str | None = None,
    api_secret: str | None = None,
    pin: str | None = None,
    totp_secret: str | None = None,
    token_updated_at: str | None = None,
) -> None:
    """Persist user-supplied Dhan credentials in SQLite settings (server-side only)."""
    updates = {
        "client_id": client_id,
        "access_token": access_token,
        "auth_mode": auth_mode,
        "api_key": api_key,
        "api_secret": api_secret,
        "pin": pin,
        "totp_secret": totp_secret,
        "token_updated_at": token_updated_at,
    }
    changed_auth = False
    for field, value in updates.items():
        if value is not None:
            set_setting(SETTING_KEYS[field], value.strip())
            if field in {"client_id", "access_token", "auth_mode", "api_key", "api_secret", "pin", "totp_secret"}:
                changed_auth = True
    if changed_auth:
        set_setting(SETTING_KEYS["auth_failures"], "0")
    if access_token is not None or client_id is not None or pin is not None or totp_secret is not None:
        clear_dhan_token_verification_cache()


def is_dhan_configured() -> bool:
    cfg = load_dhan_config()
    return bool(cfg.client_id and cfg.access_token)


def get_dhan_status(verify: bool | None = None) -> dict[str, Any]:
    """Return masked DhanHQ v2 configuration status safe for UI display.

    When `verify` is True (or None outside pytest), validates the token against
    GET /v2/profile using a 60s in-memory cache so expired/invalid tokens are
    truthfully reported instead of falsely appearing green, and auto-generates
    or refreshes via TOTP+PIN whenever configured.
    """
    cfg = load_dhan_config()
    has_creds = bool(cfg.client_id and cfg.access_token)
    can_totp = bool(cfg.client_id and cfg.pin and cfg.totp_secret and cfg.auth_mode in {"totp_pin", "auto"})
    failures = int((get_setting(SETTING_KEYS["auth_failures"]) or "0") or 0)

    allow_probe = verify is True or (verify is None and not os.environ.get("PYTEST_CURRENT_TEST"))
    if allow_probe:
        if not has_creds and can_totp:
            try:
                from backend.brokers.dhan_auth import try_auto_refresh_totp

                if try_auto_refresh_totp(allow_missing=True):
                    cfg = load_dhan_config()
                    has_creds = bool(cfg.client_id and cfg.access_token)
                    failures = int((get_setting(SETTING_KEYS["auth_failures"]) or "0") or 0)
            except Exception:
                pass

        if has_creds:
            fp = token_fingerprint(cfg.client_id, cfg.access_token)
            need_probe = True
            with _TOKEN_STATUS_LOCK:
                cached = _TOKEN_VERIFY_CACHE.get(fp)
                if cached and (time.monotonic() - float(cached.get("checked_at", 0.0))) < _TOKEN_VERIFY_TTL_SECONDS:
                    need_probe = bool(cached.get("valid") is False and can_totp)
            if need_probe:
                try:
                    from backend.brokers.dhan_auth import verify_dhan_token_cached

                    verify_dhan_token_cached(force=False)
                    cfg = load_dhan_config()
                    has_creds = bool(cfg.client_id and cfg.access_token)
                    failures = int((get_setting(SETTING_KEYS["auth_failures"]) or "0") or 0)
                except Exception:
                    pass

    known_invalid, invalid_reason = is_dhan_token_known_invalid(cfg)
    verified = False
    token_validity = ""
    if has_creds:
        fp = token_fingerprint(cfg.client_id, cfg.access_token)
        with _TOKEN_STATUS_LOCK:
            cached = _TOKEN_VERIFY_CACHE.get(fp)
            if cached:
                verified = bool(cached.get("verified"))
                prof = cached.get("profile") or {}
                token_validity = str(prof.get("tokenValidity") or "")

    token_active = bool(has_creds and not known_invalid)
    return {
        "configured": bool(cfg.client_id),
        "has_token": has_creds,
        "token_active": token_active,
        "token_valid": token_active,
        "token_verified": verified,
        "token_error": invalid_reason if known_invalid else "",
        "token_validity": token_validity,
        "can_auto_refresh": bool(cfg.client_id and cfg.pin and cfg.totp_secret),
        "auth_mode": cfg.auth_mode,
        "masked_client_id": _mask(cfg.client_id),
        "masked_access_token": _mask(cfg.access_token),
        "has_api_key": bool(cfg.api_key and cfg.api_secret),
        "has_pin": bool(cfg.pin),
        "has_totp_secret": bool(cfg.totp_secret),
        "token_updated_at": get_setting(SETTING_KEYS["token_updated_at"]) or "",
        "api_base_url": cfg.api_base_url,
        "ws_url": cfg.ws_url,
        "consecutive_auth_failures": failures,
    }
