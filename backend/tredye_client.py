"""Optional Pure-Python Tredye Order-Flow Connector (zero Node.js required).

Supports optional Tredye session cookie or email/password credentials saved in
SQLite settings or .env (`TREDYE_EMAIL`, `TREDYE_PASSWORD`, `TREDYE_COOKIE`), plus
optional public Tredye data-feed polling (`data.tredye.com/data/orderflow.json`).
Credentials/cookies are NEVER returned unmasked to browser clients.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime, timezone
from typing import Any, Optional

import requests

from backend.db import get_setting, set_setting
from tradingagents.utils.market_calendar import IST, is_market_open

logger = logging.getLogger("aquapro.tredye")

BASE_URL = "https://www.tredye.com"
DATA_BASE_URL = "https://data.tredye.com/data"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36"
)

SETTING_KEYS = {
    "email": "tredye_email",
    "password": "tredye_password",
    "cookie": "tredye_cookie",
    "enabled": "tredye_enabled",
}

_LOCK = threading.Lock()
_FLOW_CACHE: dict[str, Any] = {"ts": 0.0, "data": {}, "meta": {}}
_LAST_ERROR: Optional[str] = None
_LAST_SYNC_IST: Optional[str] = None
_BACKOFF_UNTIL: float = 0.0
_SESSION = requests.Session()


def _clean_symbol(raw: Any) -> str:
    s = str(raw or "").strip().upper()
    for suffix in (".NS", ".BO", "-EQ", "-BE"):
        if s.endswith(suffix):
            s = s[: -len(suffix)]
    if " " in s:
        s = s.split()[0].strip()
    return s


def _to_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
        return f if f == f else None
    except Exception:
        return None


def _normalize_buildup(bu: Any) -> Optional[str]:
    if not bu:
        return None
    s = str(bu).strip().upper()
    return s.replace("BUILDUP", "BUILD-UP") if "BUILD-UP" not in s and "BUILDUP" in s else s


def _mask_email(email: str) -> Optional[str]:
    e = (email or "").strip()
    if not e:
        return None
    if "@" not in e:
        return f"{e[:2]}***"
    user, dom = e.split("@", 1)
    head = user[:2] if len(user) >= 2 else user[:1]
    return f"{head}***@{dom}"


def load_tredye_config() -> dict[str, Any]:
    email = (get_setting(SETTING_KEYS["email"]) or os.getenv("TREDYE_EMAIL") or "").strip()
    password = get_setting(SETTING_KEYS["password"]) or os.getenv("TREDYE_PASSWORD") or ""
    cookie = (get_setting(SETTING_KEYS["cookie"]) or os.getenv("TREDYE_COOKIE") or "").strip()
    enabled_raw = get_setting(SETTING_KEYS["enabled"])
    if enabled_raw is None:
        enabled = bool(email or cookie)
    else:
        enabled = str(enabled_raw).strip().lower() in ("1", "true", "yes", "on")
    return {
        "email": email,
        "password": password,
        "cookie": cookie,
        "enabled": enabled,
    }


def save_tredye_config(
    email: Optional[str] = None,
    password: Optional[str] = None,
    cookie: Optional[str] = None,
    enabled: Optional[bool] = None,
) -> dict[str, Any]:
    if email is not None:
        set_setting(SETTING_KEYS["email"], email.strip() or None)
    if password is not None and password != "":
        set_setting(SETTING_KEYS["password"], password)
    if cookie is not None:
        set_setting(SETTING_KEYS["cookie"], cookie.strip() or None)
    if enabled is not None:
        set_setting(SETTING_KEYS["enabled"], "true" if enabled else "false")
    elif (email and email.strip()) or (cookie and cookie.strip()):
        set_setting(SETTING_KEYS["enabled"], "true")

    clear_tredye_cache()
    return get_tredye_status()


def clear_tredye_config() -> dict[str, Any]:
    for k in SETTING_KEYS.values():
        set_setting(k, None)
    clear_tredye_cache()
    return get_tredye_status()


def clear_tredye_cache() -> None:
    global _LAST_ERROR, _BACKOFF_UNTIL
    with _LOCK:
        _FLOW_CACHE["ts"] = 0.0
        _FLOW_CACHE["data"] = {}
        _FLOW_CACHE["meta"] = {}
        _LAST_ERROR = None
        _BACKOFF_UNTIL = 0.0


def get_tredye_status() -> dict[str, Any]:
    cfg = load_tredye_config()
    mode = "cookie" if cfg["cookie"] else ("credentials" if (cfg["email"] and cfg["password"]) else "public_cdn" if cfg["enabled"] else "off")
    with _LOCK:
        cached_count = len(_FLOW_CACHE.get("data") or {})
        last_err = _LAST_ERROR
        last_sync = _LAST_SYNC_IST
    return {
        "configured": bool(cfg["cookie"] or (cfg["email"] and cfg["password"])),
        "enabled": bool(cfg["enabled"]),
        "mode": mode,
        "email_masked": _mask_email(cfg["email"]),
        "has_cookie": bool(cfg["cookie"]),
        "has_password": bool(cfg["password"]),
        "cached_stocks": cached_count,
        "last_synced_ist": last_sync,
        "last_error": last_err,
    }


def _login_session(email: str, password: str) -> bool:
    global _BACKOFF_UNTIL, _LAST_ERROR
    if time.monotonic() < _BACKOFF_UNTIL:
        return False
    norm = email.strip().lower()
    resp = _SESSION.post(
        f"{BASE_URL}/api/auth/login",
        json={"email": norm, "username": norm, "password": password},
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
            "Origin": BASE_URL,
            "Referer": f"{BASE_URL}/login/",
        },
        timeout=8,
    )
    if resp.status_code == 429:
        retry_after = int(resp.headers.get("Retry-After") or 30)
        _BACKOFF_UNTIL = time.monotonic() + retry_after
        _LAST_ERROR = f"Tredye login rate-limited (retry after {retry_after}s)"
        return False
    if not resp.ok:
        _LAST_ERROR = f"Tredye login failed (HTTP {resp.status_code})"
        return False
    _LAST_ERROR = None
    return True


def _normalize_tredye_stocks(of_data: Any, flow_data: Any = None) -> dict[str, dict[str, Any]]:
    stocks = of_data.get("stocks") if isinstance(of_data, dict) else None
    if not isinstance(stocks, list):
        return {}

    flow_map: dict[str, dict[str, Any]] = {}
    if isinstance(flow_data, dict) and isinstance(flow_data.get("stocks"), list):
        for fs in flow_data["stocks"]:
            if isinstance(fs, dict) and fs.get("s"):
                flow_map[_clean_symbol(fs["s"])] = fs

    out: dict[str, dict[str, Any]] = {}
    for row in stocks:
        if not isinstance(row, dict):
            continue
        sym = _clean_symbol(row.get("symbol") or row.get("s"))
        if not sym:
            continue
        fm = flow_map.get(sym) or {}
        depth = row.get("depth") if isinstance(row.get("depth"), dict) else {}
        imb = _to_float(row.get("imb"))
        if imb is None and depth:
            imb = _to_float(depth.get("imb"))
            if imb is None:
                tbq = _to_float(depth.get("tbq")) or 0.0
                tsq = _to_float(depth.get("tsq")) or 0.0
                if tbq + tsq > 0:
                    imb = round((tbq - tsq) / (tbq + tsq) * 100.0, 1)
        if imb is not None and abs(imb) <= 1.0 and imb != 0:
            # Some Tredye snapshots report fraction -1..1
            imb = round(imb * 100.0, 1)

        out[sym] = {
            "symbol": sym,
            "ltp": _to_float(row.get("ltp")),
            "chg_pct": _to_float(row.get("chg_pct") or row.get("chgPct")),
            "vwap": _to_float(row.get("vwap")),
            "poc": _to_float(row.get("poc")),
            "buy_pct": _to_float(row.get("buy_pct")),
            "cvd": _to_float(row.get("cvd")),
            "volume": _to_float(row.get("volume") or row.get("v")),
            "book_imbalance_pct": round(imb, 1) if imb is not None else None,
            "sector": str(fm.get("g") or row.get("sector") or "").strip() or None,
            "buildup": _normalize_buildup(fm.get("bu") or row.get("buildup") or row.get("bu")),
            "doi": _to_float(fm.get("doi") if fm else row.get("doi")),
            "rv": _to_float(fm.get("rv") if fm else row.get("rv")),
            "flow_score": _to_float(fm.get("f") if fm else row.get("flowScore")),
            "source": "tredye",
        }
    return out


def fetch_orderflow_map(force_refresh: bool = False, allow_public_cdn: bool = False) -> dict[str, dict[str, Any]]:
    """Return symbol -> Tredye orderflow metrics dict, or {} if disabled/unavailable."""
    global _LAST_ERROR, _LAST_SYNC_IST

    cfg = load_tredye_config()
    if not cfg["enabled"] and not allow_public_cdn:
        return {}

    ttl = 45.0 if is_market_open() else 300.0
    now = time.monotonic()
    with _LOCK:
        if not force_refresh and _FLOW_CACHE["data"] and (now - float(_FLOW_CACHE["ts"])) < ttl:
            return dict(_FLOW_CACHE["data"])

    if now < _BACKOFF_UNTIL:
        return dict(_FLOW_CACHE.get("data") or {})

    of_data: Any = None
    flow_data: Any = None
    err: Optional[str] = None

    # 1. Try authenticated /api/orderflow if user provided cookie or email+password
    if cfg["cookie"] or (cfg["email"] and cfg["password"]):
        headers = {
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
            "Referer": f"{BASE_URL}/pulse/?view=orderflow",
        }
        if cfg["cookie"]:
            headers["Cookie"] = cfg["cookie"]
        elif not _SESSION.cookies:
            try:
                _login_session(cfg["email"], cfg["password"])
            except Exception as exc:
                err = str(exc)

        try:
            r = _SESSION.get(f"{BASE_URL}/api/orderflow", headers=headers, timeout=8)
            if r.status_code == 401 and cfg["email"] and cfg["password"]:
                if _login_session(cfg["email"], cfg["password"]):
                    r = _SESSION.get(f"{BASE_URL}/api/orderflow", headers=headers, timeout=8)
            if r.ok:
                of_data = r.json()
        except Exception as exc:
            err = str(exc)

    # 2. Try data.tredye.com JSON feed (matches tredye-noti's primary fast feed)
    if of_data is None:
        cdn_headers = {
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
            "Origin": BASE_URL,
            "Referer": f"{BASE_URL}/pulse/?view=orderflow",
        }
        try:
            r_of = _SESSION.get(f"{DATA_BASE_URL}/orderflow.json", headers=cdn_headers, timeout=6)
            if r_of.ok:
                of_data = r_of.json()
                try:
                    r_fl = _SESSION.get(f"{DATA_BASE_URL}/flow.json", headers=cdn_headers, timeout=5)
                    if r_fl.ok:
                        flow_data = r_fl.json()
                except Exception:
                    pass
            else:
                err = f"Tredye feed HTTP {r_of.status_code}"
        except Exception as exc:
            err = f"Tredye feed unreachable: {str(exc)[:100]}"

    normalized = _normalize_tredye_stocks(of_data, flow_data)
    with _LOCK:
        if normalized:
            _FLOW_CACHE["ts"] = now
            _FLOW_CACHE["data"] = normalized
            _LAST_ERROR = None
            _LAST_SYNC_IST = datetime.now(timezone.utc).astimezone(IST).strftime("%Y-%m-%d %H:%M:%S IST")
            return dict(normalized)
        _LAST_ERROR = err or "No Tredye orderflow records returned"
    return {}
