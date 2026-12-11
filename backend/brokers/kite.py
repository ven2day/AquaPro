"""Zerodha Kite Connect v3 Read-Only Client — Auth Session & Portfolio Holdings.

Strictly read-only: implements OAuth session token exchange, profile verification,
and GET /portfolio/holdings (+ GET /portfolio/positions). Never implements order
placement, modification, cancellation, or fund transfer endpoints.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import parse_qs, urlsplit

import requests

from backend.brokers.kite_config import (
    KiteConfig,
    clear_kite_session,
    current_ist_date,
    get_kite_status,
    load_kite_config,
    mark_kite_token_invalid,
    mark_kite_token_valid,
    save_kite_credentials,
)


class KiteApiError(RuntimeError):
    """Raised when a Kite Connect v3 API request fails."""


class KiteAuthError(RuntimeError):
    """Raised when Kite Connect authentication or session exchange fails."""


def extract_request_token(raw_input: str) -> str:
    """Accept either a bare Kite request_token or a full redirect URL containing ?request_token=..."""
    text = (raw_input or "").strip()
    if not text:
        return ""
    if "request_token=" in text:
        try:
            parsed = urlsplit(text if "://" in text else f"https://dummy.local/?{text.lstrip('?')}")
            qs = parse_qs(parsed.query)
            vals = qs.get("request_token") or []
            if vals:
                return vals[0].strip()
        except Exception:
            pass
    return text


def get_kite_login_url(redirect_params: Optional[str] = None) -> dict[str, str]:
    """Return the Zerodha Kite Connect v3 OAuth login URL."""
    cfg = load_kite_config()
    if not cfg.api_key:
        raise KiteAuthError("Kite API key is not configured (set KITE_API_KEY in .env or save credentials).")
    url = f"{cfg.login_base_url}?v=3&api_key={cfg.api_key}"
    if redirect_params:
        url = f"{url}&redirect_params={redirect_params}"
    return {"login_url": url}


def exchange_kite_request_token(
    request_token_or_url: str,
    api_key: Optional[str] = None,
    api_secret: Optional[str] = None,
    expected_user_id: Optional[str] = None,
) -> dict[str, Any]:
    """Exchange a one-time Kite request_token for a daily access_token via POST /session/token."""
    cfg = load_kite_config()
    key = (api_key or cfg.api_key).strip()
    secret = (api_secret or cfg.api_secret).strip()
    req_tok = extract_request_token(request_token_or_url)
    target_uid = (expected_user_id or cfg.user_id).strip().upper()

    if not (key and secret):
        raise KiteAuthError("Kite API Key and API Secret are required (set KITE_API_KEY and KITE_API_SECRET in .env).")
    if not req_tok:
        raise KiteAuthError("A Kite request_token is required.")

    checksum = hashlib.sha256(f"{key}{req_tok}{secret}".encode("utf-8")).hexdigest()
    url = f"{cfg.api_base_url}/session/token"
    try:
        resp = requests.post(
            url,
            headers={"X-Kite-Version": "3"},
            data={
                "api_key": key,
                "request_token": req_tok,
                "checksum": checksum,
            },
            timeout=cfg.timeout_seconds,
        )
        payload = resp.json()
    except Exception as exc:
        raise KiteAuthError(f"Kite session exchange failed: {exc}") from exc

    data = payload.get("data") if isinstance(payload, dict) else None
    access_token = (data or {}).get("access_token") if isinstance(data, dict) else None
    if resp.status_code != 200 or not access_token:
        msg = (payload.get("message") if isinstance(payload, dict) else None) or str(payload)
        raise KiteAuthError(f"Kite session rejected: {msg}")

    returned_uid = str(data.get("user_id") or "").strip().upper()
    if target_uid and returned_uid and returned_uid != target_uid:
        raise KiteAuthError(
            f"Logged-in Zerodha account ({returned_uid}) does not match configured ZERODHA_CLIENT_ID ({target_uid})."
        )

    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    save_kite_credentials(
        user_id=returned_uid or target_uid or None,
        user_name=str(data.get("user_name") or data.get("user_shortname") or "").strip() or None,
        access_token=access_token,
        token_date=current_ist_date(),
        token_updated_at=now_iso,
    )
    mark_kite_token_valid(access_token, api_key=key, profile=data)
    return {
        "status": "authenticated",
        "kite": get_kite_status(verify=False),
    }


class KiteClient:
    """Read-only HTTP client for Zerodha Kite Connect v3."""

    def __init__(self, cfg: Optional[KiteConfig] = None) -> None:
        self.cfg = cfg or load_kite_config()
        self.session = requests.Session()

    def _headers(self) -> dict[str, str]:
        return {
            "X-Kite-Version": "3",
            "Authorization": f"token {self.cfg.api_key}:{self.cfg.access_token}",
            "Accept": "application/json",
        }

    def _require_auth(self) -> None:
        if not (self.cfg.api_key and self.cfg.access_token):
            raise KiteAuthError("Zerodha Kite session is not active. Complete Kite login in Portfolio.")

    def _request_get(self, endpoint: str, timeout: Optional[float] = None) -> Any:
        self._require_auth()
        url = f"{self.cfg.api_base_url}{endpoint}"
        try:
            resp = self.session.get(
                url,
                headers=self._headers(),
                timeout=timeout if timeout is not None else self.cfg.timeout_seconds,
            )
            payload = resp.json()
        except Exception as exc:
            raise KiteApiError(f"Kite request failed ({endpoint}): {exc}") from exc

        if 200 <= resp.status_code < 300 and isinstance(payload, dict) and payload.get("status") != "error":
            return payload.get("data")

        msg = (payload.get("message") if isinstance(payload, dict) else None) or str(payload)
        err_type = str((payload.get("error_type") if isinstance(payload, dict) else "") or "")
        if resp.status_code in (401, 403) or err_type == "TokenException":
            mark_kite_token_invalid(self.cfg.access_token, f"Kite session expired ({resp.status_code}): {msg}", api_key=self.cfg.api_key)
            raise KiteAuthError(f"Kite session expired or invalid: {msg}")
        raise KiteApiError(f"Kite API error {resp.status_code} ({endpoint}): {msg}")

    def get_profile(self, timeout: Optional[float] = None) -> dict[str, Any]:
        data = self._request_get("/user/profile", timeout=timeout)
        return data if isinstance(data, dict) else {}

    def get_holdings(self) -> list[dict[str, Any]]:
        data = self._request_get("/portfolio/holdings")
        return data if isinstance(data, list) else []

    def get_positions(self) -> dict[str, Any]:
        data = self._request_get("/portfolio/positions")
        return data if isinstance(data, dict) else {}


def get_kite_client() -> KiteClient:
    return KiteClient(load_kite_config())


def verify_kite_token_cached() -> bool:
    """Verify current Kite token via GET /user/profile."""
    cfg = load_kite_config()
    if not (cfg.api_key and cfg.access_token):
        return False
    try:
        prof = KiteClient(cfg).get_profile(timeout=4.0)
        mark_kite_token_valid(cfg.access_token, api_key=cfg.api_key, profile=prof)
        return True
    except KiteAuthError as exc:
        mark_kite_token_invalid(cfg.access_token, str(exc), api_key=cfg.api_key)
        return False
    except Exception:
        return False


def disconnect_kite_session() -> dict[str, Any]:
    """Invalidate active Kite session token if present and clear local session state."""
    cfg = load_kite_config()
    if cfg.api_key and cfg.access_token:
        try:
            requests.delete(
                f"{cfg.api_base_url}/session/token",
                params={"api_key": cfg.api_key, "access_token": cfg.access_token},
                headers={"X-Kite-Version": "3"},
                timeout=4.0,
            )
        except Exception:
            pass
    clear_kite_session()
    return {"status": "disconnected", "kite": get_kite_status(verify=False)}
