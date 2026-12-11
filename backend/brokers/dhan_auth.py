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
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import requests

from backend.brokers.dhan_config import (
    SETTING_KEYS,
    get_dhan_status,
    is_dhan_token_known_invalid,
    load_dhan_config,
    mark_dhan_token_invalid,
    mark_dhan_token_valid,
    save_dhan_credentials,
    token_fingerprint,
)
from backend.db import get_setting, set_setting

_AUTO_REFRESH_LOCK = threading.Lock()
_AUTO_REFRESH_COOLDOWN_SECONDS = 130.0
_AUTO_REFRESH_FAILED_FPS: dict[str, float] = {}
_LAST_AUTH_FAILURE_MONOTONIC = 0.0
_CIRCUIT_RESET_SECONDS = 900.0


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
    global _LAST_AUTH_FAILURE_MONOTONIC
    if ok:
        set_setting(SETTING_KEYS["auth_failures"], "0")
        _LAST_AUTH_FAILURE_MONOTONIC = 0.0
    else:
        cur = int((get_setting(SETTING_KEYS["auth_failures"]) or "0") or 0)
        set_setting(SETTING_KEYS["auth_failures"], str(cur + 1))
        _LAST_AUTH_FAILURE_MONOTONIC = time.monotonic()


def _check_failure_budget() -> None:
    global _LAST_AUTH_FAILURE_MONOTONIC
    cfg = load_dhan_config()
    cur = int((get_setting(SETTING_KEYS["auth_failures"]) or "0") or 0)
    if cur >= cfg.auth_max_consecutive_failures:
        if _LAST_AUTH_FAILURE_MONOTONIC and (time.monotonic() - _LAST_AUTH_FAILURE_MONOTONIC) >= _CIRCUIT_RESET_SECONDS:
            set_setting(SETTING_KEYS["auth_failures"], "0")
            _LAST_AUTH_FAILURE_MONOTONIC = 0.0
            return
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
    auto_totp = False
    if not otp:
        if not cfg.totp_secret:
            raise DhanAuthError("Provide a 6-digit TOTP code or configure ATLASPRO_DHAN_TOTP_SECRET.")
        now_epoch = int(time.time())
        otp = generate_totp(cfg.totp_secret, for_time=now_epoch)
        auto_totp = True
    else:
        now_epoch = int(time.time())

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
    if (resp.status_code != 200 or not token) and auto_totp:
        err_text = str(data).lower()
        if any(k in err_text for k in ("totp", "otp", "invalid")):
            alt_offset = -30 if (now_epoch % 30) < 15 else 30
            alt_otp = generate_totp(cfg.totp_secret, for_time=now_epoch + alt_offset)
            if alt_otp != otp:
                try:
                    resp2 = requests.post(
                        url,
                        params={"dhanClientId": cid, "pin": user_pin, "totp": alt_otp},
                        timeout=cfg.auth_timeout_seconds,
                    )
                    data2 = resp2.json()
                    tok2 = data2.get("accessToken") or data2.get("access_token")
                    if resp2.status_code == 200 and tok2:
                        resp = resp2
                        data = data2
                        token = tok2
                except Exception:
                    pass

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
    """Renew an active DhanHQ v2 access token via GET /v2/RenewToken, falling back to PIN+TOTP."""
    cfg = load_dhan_config()
    can_totp = bool(cfg.client_id and cfg.pin and cfg.totp_secret and cfg.auth_mode in {"totp_pin", "auto"})
    if not cfg.client_id:
        raise DhanAuthError("Dhan client_id is required to renew.")
    if not cfg.access_token:
        if can_totp:
            res = generate_token_with_totp()
            return {"status": "renewed", "mode": "totp_pin_fallback", "dhan": res.get("dhan")}
        raise DhanAuthError("Dhan client_id and active access_token are required to renew.")

    url = f"{cfg.api_base_url}/RenewToken"
    data: dict[str, Any] = {}
    status_code = 0
    try:
        resp = requests.get(
            url,
            headers={"access-token": cfg.access_token, "dhanClientId": cfg.client_id},
            timeout=cfg.auth_timeout_seconds,
        )
        status_code = resp.status_code
        data = resp.json()
    except Exception as exc:
        if can_totp:
            res = generate_token_with_totp()
            return {"status": "renewed", "mode": "totp_pin_fallback", "dhan": res.get("dhan")}
        raise DhanAuthError(f"Dhan RenewToken failed: {exc}") from exc

    token = data.get("accessToken") or data.get("access_token") or data.get("token")
    if status_code != 200 or not token:
        if can_totp:
            res = generate_token_with_totp()
            return {"status": "renewed", "mode": "totp_pin_fallback", "dhan": res.get("dhan")}
        msg = data.get("errorMessage") or data.get("message") or str(data)
        if status_code in (400, 401):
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


def try_auto_refresh_totp(
    failed_token: Optional[str] = None,
    allow_missing: bool = False,
    force_in_test: bool = False,
) -> bool:
    """Attempt an automatic TOTP+PIN token generation/refresh when a token is expired or missing.

    Safe for concurrent requests: locks and applies a 130s cooldown per failed token
    fingerprint so Dhan's 2-minute TOTP rate limit is respected without permanent lockout.
    """
    if os.environ.get("PYTEST_CURRENT_TEST") and not force_in_test:
        return False
    cfg = load_dhan_config()
    if cfg.auth_mode not in {"totp_pin", "auto"}:
        return False
    if not (cfg.client_id and cfg.pin and cfg.totp_secret):
        return False
    target_tok = (failed_token or cfg.access_token or "").strip()
    if not target_tok and not allow_missing:
        return False
    fp = token_fingerprint(cfg.client_id, target_tok or "__missing__")

    with _AUTO_REFRESH_LOCK:
        # Another thread already generated/replaced the token while we were waiting
        latest = load_dhan_config()
        if latest.access_token and (not target_tok or latest.access_token != target_tok):
            known_bad, _ = is_dhan_token_known_invalid(latest)
            if not known_bad:
                return True
        now_m = time.monotonic()
        last_fail = _AUTO_REFRESH_FAILED_FPS.get(fp)
        if last_fail is not None and (now_m - last_fail) < _AUTO_REFRESH_COOLDOWN_SECONDS:
            return False
        try:
            generate_token_with_totp()
            _AUTO_REFRESH_FAILED_FPS.pop(fp, None)
            return True
        except Exception:
            _AUTO_REFRESH_FAILED_FPS[fp] = time.monotonic()
            return False


def verify_dhan_token_cached(force: bool = False) -> bool:
    """Verify current Dhan token via /v2/profile, attempting TOTP auto-refresh if expired."""
    cfg = load_dhan_config()
    if not (cfg.client_id and cfg.access_token):
        if cfg.client_id and cfg.pin and cfg.totp_secret and cfg.auth_mode in {"totp_pin", "auto"}:
            if try_auto_refresh_totp(allow_missing=True):
                try:
                    fetch_dhan_profile(timeout=4.0)
                    return True
                except Exception:
                    return False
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


def ensure_dhan_token_fresh(
    max_age_hours: float = 18.0,
    force_verify: bool = False,
    force_in_test: bool = False,
) -> bool:
    """Proactively refresh or auto-generate the Dhan 24h token before it expires.

    When totp_pin credentials are configured, refreshes silently if:
    - no access_token exists yet,
    - the active token was marked invalid, or
    - token_updated_at is missing or >= `max_age_hours` old (default 18h).
    """
    import logging

    if os.environ.get("PYTEST_CURRENT_TEST") and not force_in_test:
        return False

    logger = logging.getLogger("aquapro.dhan_auth")
    cfg = load_dhan_config()
    if cfg.auth_mode not in {"totp_pin", "auto"}:
        return bool(cfg.client_id and cfg.access_token)
    if not (cfg.client_id and cfg.pin and cfg.totp_secret):
        return bool(cfg.client_id and cfg.access_token)

    known_invalid, _ = is_dhan_token_known_invalid(cfg)
    needs_refresh = (not cfg.access_token) or known_invalid
    if not needs_refresh:
        updated_raw = (get_setting(SETTING_KEYS["token_updated_at"]) or "").strip()
        if not updated_raw:
            needs_refresh = True
        else:
            try:
                updated_dt = datetime.fromisoformat(updated_raw.replace("Z", "+00:00"))
                if updated_dt.tzinfo is None:
                    updated_dt = updated_dt.replace(tzinfo=timezone.utc)
                if datetime.now(timezone.utc) - updated_dt >= timedelta(hours=max_age_hours):
                    needs_refresh = True
            except Exception:
                needs_refresh = True

    if not needs_refresh and force_verify:
        try:
            fetch_dhan_profile(timeout=4.0)
            return True
        except DhanAuthError:
            needs_refresh = True
        except Exception:
            return True

    if not needs_refresh:
        return True

    # Prefer cheap /RenewToken first only if we have a token that isn't known invalid
    if cfg.access_token and not known_invalid:
        try:
            renew_access_token()
            logger.info("DhanHQ v2 access token proactively rotated.")
            return True
        except Exception:
            pass

    if try_auto_refresh_totp(failed_token=cfg.access_token, allow_missing=True, force_in_test=force_in_test):
        logger.info("DhanHQ v2 access token auto-authenticated via totp_pin.")
        return True

    logger.warning("DhanHQ v2 proactive totp_pin refresh skipped/failed.")
    return False


def ensure_dhan_ready(max_age_hours: float = 18.0, force_in_test: bool = False) -> bool:
    """Return True if DhanHQ v2 is ready, auto-healing expired tokens via TOTP+PIN if configured."""
    from backend.brokers.dhan import dhan_ready

    if dhan_ready():
        return True
    if os.environ.get("PYTEST_CURRENT_TEST") and not force_in_test:
        return False
    ensure_dhan_token_fresh(max_age_hours=max_age_hours, force_in_test=force_in_test)
    return bool(dhan_ready())


def ensure_dhan_token_on_startup() -> bool:
    """Auto-generate or refresh Dhan access token on startup when totp_pin credentials exist."""
    return ensure_dhan_token_fresh(max_age_hours=18.0, force_verify=True)


