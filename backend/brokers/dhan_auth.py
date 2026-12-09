"""DhanHQ v2 Authentication Manager (manual_token, totp_pin, api_key_consent, RenewToken).

Implements all authentication modes against https://auth.dhan.co and https://api.dhan.co/v2
without requiring external TOTP packages.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import struct
import threading
import time
from datetime import datetime, timezone
from typing import Any, Optional

import requests

from backend.brokers.dhan_config import (
    SETTING_KEYS,
    get_dhan_status,
    load_dhan_config,
    mark_dhan_token_invalid,
    mark_dhan_token_valid,
    save_dhan_credentials,
    token_fingerprint,
)
from backend.db import get_setting, set_setting

_AUTO_REFRESH_LOCK = threading.Lock()
_AUTO_REFRESH_FAILED_FPS: set[str] = set()


class DhanAuthError(RuntimeError):
    """Raised when DhanHQ authentication or token generation fails."""


def generate_totp(secret: str, interval: int = 30, digits: int = 6, for_time: Optional[int] = None) -> str:
    """Pure-Python RFC 6238 TOTP generator compatible with Google/Dhan authenticator seeds."""
    cleaned = secret.strip().replace(" ", "").upper()
    if not cleaned:
        raise DhanAuthError("TOTP secret is empty.")
    padding = "=" * ((8 - len(cleaned) % 8) % 8)
    try:
        key = base64.b32decode(cleaned + padding, casefold=True)
    except Exception as exc:
        raise DhanAuthError(f"Invalid base32 TOTP secret: {exc}") from exc

    counter = int((for_time if for_time is not None else time.time()) // interval)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = struct.unpack(">I", digest[offset: offset + 4])[0] & 0x7FFFFFFF
    return str(code_int % (10 ** digits)).zfill(digits)


def _record_auth_result(ok: bool) -> None:
    if ok:
        set_setting(SETTING_KEYS["auth_failures"], "0")
    else:
        cur = int((get_setting(SETTING_KEYS["auth_failures"]) or "0") or 0)
        set_setting(SETTING_KEYS["auth_failures"], str(cur + 1))


def _check_failure_budget() -> None:
    cfg = load_dhan_config()
    cur = int((get_setting(SETTING_KEYS["auth_failures"]) or "0") or 0)
    if cur >= cfg.auth_max_consecutive_failures:
        raise DhanAuthError(
            f"Dhan auth circuit open after {cur} consecutive failures. Reset or provide a valid token manually."
        )


def generate_token_with_totp(
    totp_code: Optional[str] = None,
    pin: Optional[str] = None,
    client_id: Optional[str] = None,
) -> dict[str, Any]:
    """Generate a 24h DhanHQ v2 access token via POST https://auth.dhan.co/app/generateAccessToken."""
    cfg = load_dhan_config()
    _check_failure_budget()

    cid = (client_id or cfg.client_id).strip()
    user_pin = (pin or cfg.pin).strip()
    if not cid:
        raise DhanAuthError("Dhan Client ID is required (ATLASPRO_DHAN_CLIENT_ID).")
    if not user_pin:
        raise DhanAuthError("Dhan PIN is required for totp_pin mode (ATLASPRO_DHAN_PIN).")

    otp = (totp_code or "").strip()
    if not otp:
        if not cfg.totp_secret:
            raise DhanAuthError("Provide a 6-digit TOTP code or configure ATLASPRO_DHAN_TOTP_SECRET.")
        otp = generate_totp(cfg.totp_secret)

    url = f"{cfg.auth_base_url}/app/generateAccessToken"
    try:
        resp = requests.post(
            url,
            params={"dhanClientId": cid, "pin": user_pin, "totp": otp},
            timeout=cfg.auth_timeout_seconds,
        )
        data = resp.json()
    except Exception as exc:
        _record_auth_result(False)
        raise DhanAuthError(f"Dhan TOTP login request failed: {exc}") from exc

    token = data.get("accessToken") or data.get("access_token")
    if resp.status_code != 200 or not token:
        _record_auth_result(False)
        raise DhanAuthError(f"Dhan TOTP login rejected: {data}")

    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    save_dhan_credentials(client_id=cid, access_token=token, token_updated_at=now_iso)
    _record_auth_result(True)
    with _AUTO_REFRESH_LOCK:
        _AUTO_REFRESH_FAILED_FPS.clear()
    return {
        "status": "authenticated",
        "mode": "totp_pin",
        "expiryTime": data.get("expiryTime"),
        "dhanClientName": data.get("dhanClientName"),
        "dhan": get_dhan_status(verify=False),
    }


def generate_consent_url(
    client_id: Optional[str] = None,
    api_key: Optional[str] = None,
    api_secret: Optional[str] = None,
) -> dict[str, Any]:
    """Step 1 of api_key_consent flow: generate consentAppId & browser login URL."""
    cfg = load_dhan_config()
    cid = (client_id or cfg.client_id).strip()
    app_id = (api_key or cfg.api_key).strip()
    app_secret = (api_secret or cfg.api_secret).strip()
    if not (cid and app_id and app_secret):
        raise DhanAuthError("client_id, api_key (app_id), and api_secret (app_secret) are required.")

    url = f"{cfg.auth_base_url}/app/generate-consent"
    try:
        resp = requests.post(
            url,
            params={"client_id": cid},
            headers={"app_id": app_id, "app_secret": app_secret},
            timeout=cfg.auth_timeout_seconds,
        )
        data = resp.json()
    except Exception as exc:
        raise DhanAuthError(f"Dhan generate-consent failed: {exc}") from exc

    consent_id = data.get("consentAppId")
    if resp.status_code != 200 or not consent_id:
        raise DhanAuthError(f"Dhan generate-consent rejected: {data}")

    login_url = f"{cfg.auth_base_url}/login/consentApp-login?consentAppId={consent_id}"
    return {
        "consentAppId": consent_id,
        "login_url": login_url,
    }


def consume_consent_token(
    token_id: str,
    client_id: Optional[str] = None,
    api_key: Optional[str] = None,
    api_secret: Optional[str] = None,
) -> dict[str, Any]:
    """Step 3 of api_key_consent flow: exchange tokenId for a 24h accessToken."""
    cfg = load_dhan_config()
    cid = (client_id or cfg.client_id).strip()
    app_id = (api_key or cfg.api_key).strip()
    app_secret = (api_secret or cfg.api_secret).strip()
    if not (token_id and app_id and app_secret):
        raise DhanAuthError("tokenId, api_key, and api_secret are required.")

    url = f"{cfg.auth_base_url}/app/consumeApp-consent"
    try:
        resp = requests.get(
            url,
            params={"tokenId": token_id.strip()},
            headers={"app_id": app_id, "app_secret": app_secret},
            timeout=cfg.auth_timeout_seconds,
        )
        data = resp.json()
    except Exception as exc:
        _record_auth_result(False)
        raise DhanAuthError(f"Dhan consumeApp-consent failed: {exc}") from exc

    token = data.get("accessToken") or data.get("access_token")
    if resp.status_code != 200 or not token:
        _record_auth_result(False)
        raise DhanAuthError(f"Dhan consumeApp-consent rejected: {data}")

    resolved_cid = str(data.get("dhanClientId") or cid).strip()
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    save_dhan_credentials(client_id=resolved_cid, access_token=token, token_updated_at=now_iso)
    _record_auth_result(True)
    with _AUTO_REFRESH_LOCK:
        _AUTO_REFRESH_FAILED_FPS.clear()
    return {
        "status": "authenticated",
        "mode": "api_key_consent",
        "expiryTime": data.get("expiryTime"),
        "dhanClientName": data.get("dhanClientName"),
        "dhan": get_dhan_status(verify=False),
    }


def renew_access_token() -> dict[str, Any]:
    """Renew an active DhanHQ v2 access token via GET /v2/RenewToken."""
    cfg = load_dhan_config()
    if not (cfg.client_id and cfg.access_token):
        raise DhanAuthError("Dhan client_id and active access_token are required to renew.")

    url = f"{cfg.api_base_url}/RenewToken"
    try:
        resp = requests.get(
            url,
            headers={"access-token": cfg.access_token, "dhanClientId": cfg.client_id},
            timeout=cfg.auth_timeout_seconds,
        )
        data = resp.json()
    except Exception as exc:
        raise DhanAuthError(f"Dhan RenewToken failed: {exc}") from exc

    token = data.get("accessToken") or data.get("access_token") or data.get("token")
    if resp.status_code != 200 or not token:
        msg = data.get("errorMessage") or data.get("message") or str(data)
        if resp.status_code in (400, 401):
            mark_dhan_token_invalid(cfg.access_token, f"Dhan RenewToken rejected: {msg}", client_id=cfg.client_id)
        raise DhanAuthError(f"Dhan RenewToken rejected: {data}")

    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    save_dhan_credentials(access_token=token, token_updated_at=now_iso)
    _record_auth_result(True)
    with _AUTO_REFRESH_LOCK:
        _AUTO_REFRESH_FAILED_FPS.clear()
    return {"status": "renewed", "dhan": get_dhan_status(verify=False)}


def fetch_dhan_profile(timeout: Optional[float] = None) -> dict[str, Any]:
    """Verify active token and return subscription/validity info via GET /v2/profile."""
    cfg = load_dhan_config()
    if not (cfg.client_id and cfg.access_token):
        raise DhanAuthError("Dhan credentials are not active.")

    url = f"{cfg.api_base_url}/profile"
    resp = requests.get(
        url,
        headers={"access-token": cfg.access_token, "dhanClientId": cfg.client_id},
        timeout=timeout if timeout is not None else min(cfg.auth_timeout_seconds, 5.0),
    )
    try:
        data = resp.json()
    except Exception:
        data = {"raw": resp.text}
    if resp.status_code != 200:
        msg = data.get("errorMessage") or data.get("message") or str(data)
        if resp.status_code in (400, 401):
            mark_dhan_token_invalid(cfg.access_token, f"Invalid Token ({resp.status_code}): {msg}", client_id=cfg.client_id)
        raise DhanAuthError(f"Dhan profile check failed: {data}")
    mark_dhan_token_valid(cfg.access_token, client_id=cfg.client_id, profile=data if isinstance(data, dict) else {})
    return data if isinstance(data, dict) else {}


def try_auto_refresh_totp(failed_token: Optional[str] = None) -> bool:
    """Attempt a single automatic TOTP+PIN token refresh when an active token is rejected.

    Safe for concurrent requests: locks and records attempted failed token fingerprints
    so an invalid/open-circuit TOTP configuration does not hammer auth.dhan.co.
    """
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    cfg = load_dhan_config()
    if cfg.auth_mode not in {"totp_pin", "auto"}:
        return False
    if not (cfg.client_id and cfg.pin and cfg.totp_secret):
        return False
    target_tok = failed_token or cfg.access_token
    if not target_tok:
        return False
    fp = token_fingerprint(cfg.client_id, target_tok)

    with _AUTO_REFRESH_LOCK:
        # Another thread already replaced the token while we were waiting
        latest = load_dhan_config()
        if latest.access_token and latest.access_token != target_tok:
            return True
        if fp in _AUTO_REFRESH_FAILED_FPS:
            return False
        try:
            generate_token_with_totp()
            return True
        except Exception:
            _AUTO_REFRESH_FAILED_FPS.add(fp)
            return False


def verify_dhan_token_cached(force: bool = False) -> bool:
    """Verify current Dhan token via /v2/profile, attempting TOTP auto-refresh if expired."""
    cfg = load_dhan_config()
    if not (cfg.client_id and cfg.access_token):
        return False
    try:
        fetch_dhan_profile(timeout=4.0)
        return True
    except DhanAuthError as exc:
        # Try automatic TOTP refresh once if configured
        if try_auto_refresh_totp(failed_token=cfg.access_token):
            try:
                fetch_dhan_profile(timeout=4.0)
                return True
            except Exception:
                return False
        mark_dhan_token_invalid(cfg.access_token, str(exc), client_id=cfg.client_id)
        return False
    except Exception:
        # Network timeout / transient connectivity issue — don't falsely mark credentials revoked
        return False


def ensure_dhan_token_on_startup() -> bool:
    """Auto-generate or refresh Dhan access token on startup when totp_pin credentials exist.

    Returns True if an active token is available after the check, False otherwise.
    """
    import logging
    from datetime import timedelta

    if os.environ.get("PYTEST_CURRENT_TEST"):
        return False

    logger = logging.getLogger("aquapro.dhan_auth")
    cfg = load_dhan_config()
    if cfg.auth_mode not in {"totp_pin", "auto"}:
        return bool(cfg.client_id and cfg.access_token)
    if not (cfg.client_id and cfg.pin and cfg.totp_secret):
        return bool(cfg.client_id and cfg.access_token)

    needs_refresh = not cfg.access_token
    if not needs_refresh:
        updated_raw = (get_setting(SETTING_KEYS["token_updated_at"]) or "").strip()
        if updated_raw:
            try:
                updated_dt = datetime.fromisoformat(updated_raw.replace("Z", "+00:00"))
                if updated_dt.tzinfo is None:
                    updated_dt = updated_dt.replace(tzinfo=timezone.utc)
                if datetime.now(timezone.utc) - updated_dt >= timedelta(hours=20):
                    needs_refresh = True
            except Exception:
                pass

    if not needs_refresh:
        try:
            fetch_dhan_profile(timeout=4.0)
            return True
        except DhanAuthError:
            needs_refresh = True
        except Exception:
            return True

    try:
        generate_token_with_totp()
        logger.info("DhanHQ v2 access token auto-authenticated via totp_pin on startup.")
        return True
    except Exception as exc:
        logger.warning("DhanHQ v2 startup totp_pin authentication skipped/failed: %s", exc)
        return False

