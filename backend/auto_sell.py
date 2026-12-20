"""Automated Daily Dhan & Zerodha Kite Sell-Order Rules Engine & Scheduler.

NSE/Dhan/Zerodha cancel unfilled regular DAY sell orders at market close (~15:30 IST).
This module persists user-defined daily sell rules for BOTH DhanHQ v2 (`DHAN`) and
Zerodha Kite Connect v3 (`KITE`):
- Supports `ALL` (100%), `PERCENT` (% of remaining unallocated shares), and `FIXED` qty modes
- Supports `MARKET_OPEN_DAY` (09:15:15 IST CNC LIMIT DAY), `AMO` (08:45 IST), and
  `GTT` (Zerodha Kite 365-day Good-Till-Triggered single-leg CNC LIMIT SELL)
- Computes quantities sequentially per `(broker, symbol)` from remaining unallocated
  `availableQty` (excludes unsettled T+1 shares)
- Prevents duplicate orders against live `/orders`, Kite `/gtt/triggers`, and same-day logs
- For Dhan: runs TOTP+PIN token refresh before market open (`ensure_dhan_token_fresh`)
- For Kite: executes at 09:15:15 IST if Kite OAuth is active, or immediately when the user
  completes 1-click Kite OAuth login on a trading day (`execute_pending_kite_on_login`)
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import threading
import uuid
from datetime import datetime, time as dtime, timezone
from typing import Any, Optional

from backend.brokers._base import assert_live_enabled
from backend.brokers._loop import run_sync
from backend.brokers.dhan import get_dhan_client
from backend.brokers.dhan_auth import ensure_dhan_token_fresh
from backend.brokers.dhan_config import get_dhan_status
from backend.brokers.dhan_instruments import resolve_instrument, round_to_tick
from backend.brokers.kite import KiteAuthError, get_kite_client
from backend.brokers.kite_config import get_kite_status
from backend.db import ensure_db, get_db, get_db_path, get_setting, list_positions, set_setting
from tradingagents.utils.market_calendar import IST, is_trading_day, next_trading_day

logger = logging.getLogger("aquapro.auto_sell")

AUTO_SELL_CONFIG_KEY = "dhan_auto_sell_config"
_RUNTIME_STATE_KEY = "dhan_auto_sell_runtime"

DEFAULT_AUTO_SELL_CONFIG: dict[str, Any] = {
    "enabled": False,
    "dry_run": True,
    "execution_time_ist": "09:15:15",
    "amo_time_ist": "08:45:00",
    "telegram_alerts": False,
}

VALID_BROKERS = {"DHAN", "KITE"}
VALID_QTY_MODES = {"ALL", "PERCENT", "FIXED"}
VALID_ORDER_TIMINGS = {"MARKET_OPEN_DAY", "AMO", "GTT"}
VALID_SEGMENTS = {"NSE_EQ", "BSE_EQ"}

_TERMINAL_ORDER_STATUSES = {"CANCELLED", "REJECTED", "EXPIRED"}

_EXEC_LOCK = threading.Lock()
_LOOP_LOCK = threading.Lock()
_STOP_EVENT = threading.Event()
_WAKE_EVENT = threading.Event()
_WORKER_THREAD: Optional[threading.Thread] = None
_HYDRATED_PATH: Optional[str] = None

_RUNTIME_STATUS: dict[str, Any] = {
    "running": False,
    "last_run_at": None,
    "last_run_at_ist": None,
    "last_run_id": None,
    "last_run_market_date": None,
    "last_run_amo_date": None,
    "last_run_kite_date": None,
    "last_auth_refresh_date": None,
    "last_error": None,
    "last_summary": None,
}


class AutoSellValidationError(ValueError):
    """Raised when an auto-sell rule or configuration input is invalid."""


def _num(val: Any, default: float = 0.0) -> float:
    try:
        if val is None or val == "":
            return default
        n = float(val)
        return n if math.isfinite(n) else default
    except (TypeError, ValueError):
        return default


def _parse_hms(raw: str, fallback: dtime) -> dtime:
    txt = (raw or "").strip()
    m = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", txt)
    if not m:
        return fallback
    hh, mm, ss = int(m.group(1)), int(m.group(2)), int(m.group(3) or "0")
    if not (0 <= hh <= 23 and 0 <= mm <= 59 and 0 <= ss <= 59):
        return fallback
    return dtime(hh, mm, ss)


def _clean_symbol(raw: str) -> tuple[str, Optional[str]]:
    sym = (raw or "").strip().upper()
    inferred_seg: Optional[str] = None
    if sym.startswith("NSE:") or sym.startswith("NSE/"):
        sym = sym[4:]
        inferred_seg = "NSE_EQ"
    elif sym.startswith("BSE:") or sym.startswith("BSE/"):
        sym = sym[4:]
        inferred_seg = "BSE_EQ"
    if sym.endswith(".NS"):
        sym = sym[:-3]
        inferred_seg = inferred_seg or "NSE_EQ"
    elif sym.endswith(".BO"):
        sym = sym[:-3]
        inferred_seg = inferred_seg or "BSE_EQ"
    sym = sym.removesuffix("-EQ").removesuffix("-BE").strip()
    return sym, inferred_seg


def _ensure_hydrated() -> None:
    global _HYDRATED_PATH
    try:
        cur_path = os.path.abspath(get_db_path())
    except Exception:
        return
    if _HYDRATED_PATH == cur_path:
        return
    raw = get_setting(_RUNTIME_STATE_KEY)
    defaults = {
        "last_run_at": None,
        "last_run_at_ist": None,
        "last_run_id": None,
        "last_run_market_date": None,
        "last_run_amo_date": None,
        "last_run_kite_date": None,
        "last_auth_refresh_date": None,
        "last_error": None,
        "last_summary": None,
    }
    _RUNTIME_STATUS.update(defaults)
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                for k in defaults:
                    if k in parsed:
                        _RUNTIME_STATUS[k] = parsed[k]
        except Exception:
            pass
    _HYDRATED_PATH = cur_path


def _persist_runtime() -> None:
    try:
        payload = {k: v for k, v in _RUNTIME_STATUS.items() if k != "running"}
        set_setting(_RUNTIME_STATE_KEY, json.dumps(payload))
    except Exception:
        pass


def get_auto_sell_config() -> dict[str, Any]:
    """Return global Dhan & Kite auto-sell configuration."""
    ensure_db()
    cfg = dict(DEFAULT_AUTO_SELL_CONFIG)
    raw = get_setting(AUTO_SELL_CONFIG_KEY)
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                cfg.update({k: v for k, v in parsed.items() if k in DEFAULT_AUTO_SELL_CONFIG})
        except Exception:
            pass
    cfg["enabled"] = bool(cfg.get("enabled"))
    cfg["dry_run"] = bool(cfg.get("dry_run"))
    cfg["telegram_alerts"] = bool(cfg.get("telegram_alerts"))
    exec_t = _parse_hms(str(cfg.get("execution_time_ist") or ""), dtime(9, 15, 15))
    if exec_t < dtime(9, 15, 0) or exec_t > dtime(15, 28, 0):
        exec_t = dtime(9, 15, 15)
    amo_t = _parse_hms(str(cfg.get("amo_time_ist") or ""), dtime(8, 45, 0))
    if amo_t >= dtime(9, 0, 0):
        amo_t = dtime(8, 45, 0)
    cfg["execution_time_ist"] = exec_t.strftime("%H:%M:%S")
    cfg["amo_time_ist"] = amo_t.strftime("%H:%M:%S")
    return cfg


def save_auto_sell_config(updates: dict[str, Any]) -> dict[str, Any]:
    """Validate and persist global auto-sell settings."""
    cur = get_auto_sell_config()
    if "enabled" in updates and updates["enabled"] is not None:
        cur["enabled"] = bool(updates["enabled"])
    if "dry_run" in updates and updates["dry_run"] is not None:
        cur["dry_run"] = bool(updates["dry_run"])
    if "telegram_alerts" in updates and updates["telegram_alerts"] is not None:
        cur["telegram_alerts"] = bool(updates["telegram_alerts"])
    if "execution_time_ist" in updates and updates["execution_time_ist"]:
        t = _parse_hms(str(updates["execution_time_ist"]), dtime(0, 0, 0))
        if t == dtime(0, 0, 0) or t < dtime(9, 15, 0) or t > dtime(15, 28, 0):
            raise AutoSellValidationError("execution_time_ist must be between 09:15:00 and 15:28:00 IST.")
        cur["execution_time_ist"] = t.strftime("%H:%M:%S")
    if "amo_time_ist" in updates and updates["amo_time_ist"]:
        t = _parse_hms(str(updates["amo_time_ist"]), dtime(23, 59, 59))
        if t >= dtime(9, 0, 0):
            raise AutoSellValidationError("amo_time_ist must be before 09:00:00 IST.")
        cur["amo_time_ist"] = t.strftime("%H:%M:%S")
    set_setting(AUTO_SELL_CONFIG_KEY, json.dumps(cur))
    _WAKE_EVENT.set()
    return cur


def _row_to_rule(row: Any) -> dict[str, Any]:
    d = dict(row)
    d["broker"] = str(d.get("broker") or "DHAN").upper()
    d["enabled"] = bool(d.get("enabled", 1))
    d["priority"] = int(d.get("priority", 100))
    d["qty_value"] = float(d.get("qty_value", 100.0))
    d["limit_price"] = float(d.get("limit_price", 0.0))
    return d


def list_auto_sell_rules(enabled_only: bool = False, broker: Optional[str] = None) -> list[dict[str, Any]]:
    """List auto-sell rules ordered by broker, symbol, priority, and id."""
    ensure_db()
    clauses: list[str] = []
    params: list[Any] = []
    if enabled_only:
        clauses.append("enabled = 1")
    if broker:
        clauses.append("UPPER(broker) = ?")
        params.append(broker.strip().upper())
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with get_db() as conn:
        rows = conn.execute(
            f"SELECT * FROM dhan_auto_sell_rules {where_sql} ORDER BY broker ASC, symbol ASC, priority ASC, id ASC",
            params,
        ).fetchall()
    return [_row_to_rule(r) for r in rows]


def get_auto_sell_rule(rule_id: int) -> Optional[dict[str, Any]]:
    ensure_db()
    with get_db() as conn:
        row = conn.execute("SELECT * FROM dhan_auto_sell_rules WHERE id = ?", (int(rule_id),)).fetchone()
    return _row_to_rule(row) if row else None


def _extract_ltp_from_payload(payload: Any) -> float:
    """Recursively scan broker quote/LTP dict for a positive last_price/ltp value."""
    if isinstance(payload, dict):
        for key in ("last_price", "lastTradedPrice", "ltp", "LTP", "close"):
            val = _num(payload.get(key), 0.0)
            if val > 0:
                return val
        for sub in payload.values():
            val = _extract_ltp_from_payload(sub)
            if val > 0:
                return val
    elif isinstance(payload, list):
        for item in payload:
            val = _extract_ltp_from_payload(item)
            if val > 0:
                return val
    return 0.0


def _fetch_symbol_ltp(broker: str, symbol: str, exchange_segment: str) -> float:
    """Resolve current LTP from local OHLCV cache first, then synchronous broker/quote fetch."""
    try:
        from backend.market_cache import get_cached_history_only, get_history

        for per in ("1mo", "1y", "5d"):
            cached = get_cached_history_only(symbol, period=per, interval="1d")
            if cached is not None and not cached.empty and "Close" in cached.columns:
                last_c = _num(cached["Close"].iloc[-1], 0.0)
                if last_c > 0:
                    return last_c
    except Exception:
        pass

    brk = (broker or "DHAN").strip().upper()
    try:
        if brk == "DHAN":
            from backend.brokers.dhan import dhan_ready

            if dhan_ready():
                raw = run_sync(get_dhan_client().get_ltp([symbol], exchange_segment=exchange_segment))
                val = _extract_ltp_from_payload(raw)
                if val > 0:
                    return val
        elif brk == "KITE":
            if get_kite_status(verify=False).get("session_valid"):
                exch = "BSE" if exchange_segment == "BSE_EQ" else "NSE"
                raw = run_sync(get_kite_client().get_ltp([f"{exch}:{symbol}"]))
                val = _extract_ltp_from_payload(raw)
                if val > 0:
                    return val
    except Exception:
        pass

    try:
        from backend.market_cache import get_history

        hist = get_history(symbol, period="5d", interval="1d")
        if hist is not None and not hist.empty and "Close" in hist.columns:
            last_c = _num(hist["Close"].iloc[-1], 0.0)
            if last_c > 0:
                return last_c
    except Exception:
        pass
    return 0.0


def _validate_rule_payload(
    *,
    broker: str,
    symbol: str,
    exchange_segment: Optional[str],
    qty_mode: Optional[str],
    qty_value: Optional[float],
    limit_price: float,
    order_timing: str,
    priority: int,
) -> dict[str, Any]:
    brk = (broker or "DHAN").strip().upper()
    if brk not in VALID_BROKERS:
        raise AutoSellValidationError("broker must be DHAN or KITE.")

    clean_sym, inferred_seg = _clean_symbol(symbol)
    if not clean_sym or not re.fullmatch(r"[A-Z0-9&._-]{1,25}", clean_sym):
        raise AutoSellValidationError("Enter a valid NSE/BSE equity symbol (e.g., AVANTIFEED).")

    seg = (exchange_segment or inferred_seg or "NSE_EQ").strip().upper()
    if seg in {"NSE", "NSE_EQ"}:
        seg = "NSE_EQ"
    elif seg in {"BSE", "BSE_EQ"}:
        seg = "BSE_EQ"
    if seg not in VALID_SEGMENTS:
        raise AutoSellValidationError("exchange_segment must be NSE_EQ or BSE_EQ.")

    mode = str(qty_mode or "").strip().upper()
    if not mode or mode not in VALID_QTY_MODES:
        raise AutoSellValidationError("qty_mode is required and must be ALL, PERCENT, or FIXED.")

    if qty_value is None:
        raise AutoSellValidationError("qty_value is required.")
    qval = _num(qty_value, 0.0)
    if mode == "ALL":
        qval = 100.0
    elif mode == "PERCENT":
        if qval <= 0 or qval > 100:
            raise AutoSellValidationError("Percentage quantity must be > 0 and <= 100.")
        qval = round(qval, 2)
    elif mode == "FIXED":
        if qval < 1:
            raise AutoSellValidationError("Fixed quantity must be at least 1 share.")
        qval = float(int(round(qval)))

    price = _num(limit_price, 0.0)
    if price <= 0:
        raise AutoSellValidationError("Target sell price must be greater than zero.")

    inst = resolve_instrument(clean_sym, exchange_segment=seg)
    tick = inst.tick_size if inst else 0.05
    clean_price = round_to_tick(price, tick)
    if clean_price <= 0:
        clean_price = round(price, 2)

    ltp = _fetch_symbol_ltp(brk, clean_sym, seg)
    if ltp > 0:
        band_pct = max(0.1, _num(os.getenv("AQUAPRO_AUTOSELL_LTP_BAND_PCT", "5.0"), 5.0))
        deviation_pct = abs(clean_price - ltp) / ltp * 100.0
        if deviation_pct > band_pct:
            raise AutoSellValidationError(
                f"LTP_BAND: limit_price ₹{clean_price:.2f} deviates {deviation_pct:.1f}% from LTP ₹{ltp:.2f} (max ±{band_pct:.1f}%)."
            )

    timing = (order_timing or "MARKET_OPEN_DAY").strip().upper()
    if timing not in VALID_ORDER_TIMINGS:
        raise AutoSellValidationError("order_timing must be MARKET_OPEN_DAY, AMO, or GTT.")
    if timing == "GTT" and brk != "KITE":
        raise AutoSellValidationError("GTT (365-day trigger) mode is currently supported for Zerodha KITE rules; use MARKET_OPEN_DAY or AMO for Dhan.")

    prio = max(1, min(9999, int(priority)))
    return {
        "broker": brk,
        "symbol": clean_sym,
        "exchange_segment": seg,
        "qty_mode": mode,
        "qty_value": qval,
        "limit_price": clean_price,
        "order_timing": timing,
        "priority": prio,
    }


def create_auto_sell_rule(data: dict[str, Any]) -> dict[str, Any]:
    """Create a new automated daily sell rule for Dhan or Zerodha Kite."""
    ensure_db()
    clean = _validate_rule_payload(
        broker=str(data.get("broker") or "DHAN"),
        symbol=str(data.get("symbol") or ""),
        exchange_segment=data.get("exchange_segment"),
        qty_mode=data.get("qty_mode"),
        qty_value=data.get("qty_value"),
        limit_price=_num(data.get("limit_price"), 0.0),
        order_timing=str(data.get("order_timing") or "MARKET_OPEN_DAY"),
        priority=int(data["priority"] if data.get("priority") is not None else 100),
    )
    enabled = 1 if data.get("enabled", True) else 0
    notes = (str(data.get("notes") or "")).strip()[:240] or None
    with get_db() as conn:
        cur = conn.execute(
            """
            INSERT INTO dhan_auto_sell_rules
                (broker, symbol, exchange_segment, qty_mode, qty_value, limit_price, order_timing, priority, enabled, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                clean["broker"],
                clean["symbol"],
                clean["exchange_segment"],
                clean["qty_mode"],
                clean["qty_value"],
                clean["limit_price"],
                clean["order_timing"],
                clean["priority"],
                enabled,
                notes,
            ),
        )
        new_id = cur.lastrowid
    return get_auto_sell_rule(int(new_id))  # type: ignore[return-value]


def update_auto_sell_rule(rule_id: int, updates: dict[str, Any]) -> dict[str, Any]:
    """Update an existing automated daily sell rule."""
    existing = get_auto_sell_rule(rule_id)
    if not existing:
        raise AutoSellValidationError(f"Auto-sell rule #{rule_id} not found.")

    clean = _validate_rule_payload(
        broker=str(updates.get("broker") if updates.get("broker") is not None else existing["broker"]),
        symbol=str(updates.get("symbol") if updates.get("symbol") is not None else existing["symbol"]),
        exchange_segment=updates.get("exchange_segment") if updates.get("exchange_segment") is not None else existing["exchange_segment"],
        qty_mode=str(updates.get("qty_mode") if updates.get("qty_mode") is not None else existing["qty_mode"]),
        qty_value=_num(updates.get("qty_value") if updates.get("qty_value") is not None else existing["qty_value"]),
        limit_price=_num(updates.get("limit_price") if updates.get("limit_price") is not None else existing["limit_price"]),
        order_timing=str(updates.get("order_timing") if updates.get("order_timing") is not None else existing["order_timing"]),
        priority=int(updates["priority"] if updates.get("priority") is not None else existing["priority"]),
    )
    enabled = 1 if (updates["enabled"] if updates.get("enabled") is not None else existing["enabled"]) else 0
    notes = (
        (str(updates["notes"]).strip()[:240] or None)
        if "notes" in updates
        else existing.get("notes")
    )
    with get_db() as conn:
        conn.execute(
            """
            UPDATE dhan_auto_sell_rules
               SET broker = ?, symbol = ?, exchange_segment = ?, qty_mode = ?, qty_value = ?,
                   limit_price = ?, order_timing = ?, priority = ?, enabled = ?,
                   notes = ?, updated_at = datetime('now')
             WHERE id = ?
            """,
            (
                clean["broker"],
                clean["symbol"],
                clean["exchange_segment"],
                clean["qty_mode"],
                clean["qty_value"],
                clean["limit_price"],
                clean["order_timing"],
                clean["priority"],
                enabled,
                notes,
                int(rule_id),
            ),
        )
    return get_auto_sell_rule(rule_id)  # type: ignore[return-value]


def delete_auto_sell_rule(rule_id: int) -> bool:
    ensure_db()
    with get_db() as conn:
        cur = conn.execute("DELETE FROM dhan_auto_sell_rules WHERE id = ?", (int(rule_id),))
        return cur.rowcount > 0


def list_auto_sell_logs(limit: int = 100) -> list[dict[str, Any]]:
    ensure_db()
    lim = max(1, min(500, int(limit)))
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM dhan_auto_sell_logs ORDER BY id DESC LIMIT ?",
            (lim,),
        ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        d["broker"] = str(d.get("broker") or "DHAN").upper()
        d["dry_run"] = bool(d.get("dry_run", 0))
        out.append(d)
    return out


def _normalize_dhan_holdings(raw_holdings: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    by_sym: dict[str, dict[str, Any]] = {}
    for h in raw_holdings:
        sym, _ = _clean_symbol(str(h.get("tradingSymbol") or h.get("symbol") or ""))
        if not sym:
            continue
        raw_avail = h.get("availableQty")
        dp_qty = int(max(0, math.floor(_num(h.get("dpQty")))))
        coll_qty = int(max(0, math.floor(_num(h.get("collateralQty")))))
        avail_qty = int(max(0, math.floor(_num(raw_avail if raw_avail is not None else dp_qty))))
        t1_qty = int(max(0, math.floor(_num(h.get("t1Qty")))))
        total_qty = int(max(0, math.floor(_num(h.get("totalQty") or (dp_qty + t1_qty) or avail_qty))))
        avg_cost = round(_num(h.get("avgCostPrice")), 2)
        ltp = round(_num(h.get("lastTradedPrice")) or avg_cost, 2)
        exch_raw = str(h.get("exchange") or "NSE").upper()
        seg = "BSE_EQ" if "BSE" in exch_raw else "NSE_EQ"
        sec_id = str(h.get("securityId") or "").strip()
        if not sec_id:
            inst = resolve_instrument(sym, exchange_segment=seg)
            sec_id = inst.security_id if inst else ""

        prev = by_sym.get(sym)
        if prev:
            prev["available_qty"] += avail_qty
            prev["dp_qty"] += dp_qty
            prev["collateral_qty"] += coll_qty
            prev["t1_qty"] += t1_qty
            prev["total_qty"] += total_qty
        else:
            pnl_pct = round(((ltp - avg_cost) / avg_cost) * 100, 2) if avg_cost > 0 and ltp > 0 else 0.0
            by_sym[sym] = {
                "broker": "DHAN",
                "symbol": sym,
                "exchange_segment": seg,
                "security_id": sec_id,
                "isin": (h.get("isin") or "").strip().upper() or None,
                "available_qty": avail_qty,
                "dp_qty": dp_qty,
                "collateral_qty": coll_qty,
                "t1_qty": t1_qty,
                "total_qty": total_qty,
                "avg_cost_price": avg_cost,
                "ltp": ltp,
                "pnl_pct": pnl_pct,
            }
    return by_sym


def _normalize_kite_holdings(raw_holdings: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    by_sym: dict[str, dict[str, Any]] = {}
    for h in raw_holdings:
        sym, _ = _clean_symbol(str(h.get("tradingsymbol") or h.get("symbol") or ""))
        if not sym:
            continue
        settled_qty = int(max(0, math.floor(_num(h.get("quantity")))))
        t1_qty = int(max(0, math.floor(_num(h.get("t1_quantity")))))
        coll_qty = int(max(0, math.floor(_num(h.get("collateral_quantity")))))
        used_qty = int(max(0, math.floor(_num(h.get("used_quantity")))))
        avail_qty = max(0, settled_qty - coll_qty - used_qty)
        if avail_qty == 0 and settled_qty == 0 and _num(h.get("authorised_quantity")) > 0:
            avail_qty = int(math.floor(_num(h.get("authorised_quantity"))))
        total_qty = settled_qty + t1_qty
        avg_cost = round(_num(h.get("average_price")), 2)
        ltp = round(_num(h.get("last_price")) or avg_cost, 2)
        exch_raw = str(h.get("exchange") or "NSE").upper()
        seg = "BSE_EQ" if "BSE" in exch_raw else "NSE_EQ"

        prev = by_sym.get(sym)
        if prev:
            prev["available_qty"] += avail_qty
            prev["dp_qty"] += settled_qty
            prev["collateral_qty"] += coll_qty
            prev["t1_qty"] += t1_qty
            prev["total_qty"] += total_qty
        else:
            pnl_pct = round(((ltp - avg_cost) / avg_cost) * 100, 2) if avg_cost > 0 and ltp > 0 else 0.0
            by_sym[sym] = {
                "broker": "KITE",
                "symbol": sym,
                "exchange_segment": seg,
                "security_id": str(h.get("instrument_token") or ""),
                "isin": (h.get("isin") or "").strip().upper() or None,
                "available_qty": avail_qty,
                "dp_qty": settled_qty,
                "collateral_qty": coll_qty,
                "t1_qty": t1_qty,
                "total_qty": total_qty,
                "avg_cost_price": avg_cost,
                "ltp": ltp,
                "pnl_pct": pnl_pct,
            }
    return by_sym


def _cached_holdings_fallback(broker: str) -> dict[str, dict[str, Any]]:
    src = broker.strip().lower()
    by_sym: dict[str, dict[str, Any]] = {}
    for p in list_positions(source=src):
        sym, _ = _clean_symbol(str(p.get("tradingsymbol") or ""))
        if not sym:
            continue
        t1_qty = int(max(0, math.floor(_num(p.get("t1_quantity")))))
        tot_qty = int(max(0, math.floor(_num(p.get("quantity")))))
        avail_qty = max(0, tot_qty - t1_qty)
        exch_raw = str(p.get("exchange") or "NSE").upper()
        seg = "BSE_EQ" if "BSE" in exch_raw else "NSE_EQ"
        inst = resolve_instrument(sym, exchange_segment=seg)
        avg = round(_num(p.get("average_price")), 2)
        ltp = round(_num(p.get("last_price")) or avg, 2)
        pnl_pct = round(((ltp - avg) / avg) * 100, 2) if avg > 0 and ltp > 0 else 0.0
        by_sym[sym] = {
            "broker": broker.upper(),
            "symbol": sym,
            "exchange_segment": seg,
            "security_id": inst.security_id if inst else "",
            "isin": p.get("isin"),
            "available_qty": avail_qty,
            "dp_qty": avail_qty,
            "collateral_qty": 0,
            "t1_qty": t1_qty,
            "total_qty": tot_qty,
            "avg_cost_price": avg,
            "ltp": ltp,
            "pnl_pct": pnl_pct,
        }
    return by_sym


def _normalize_dhan_sell_orders(raw_orders: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for o in raw_orders:
        tx = str(o.get("transactionType") or "").upper()
        if tx != "SELL":
            continue
        prod = str(o.get("productType") or "CNC").upper()
        if prod and prod != "CNC":
            continue
        sym, _ = _clean_symbol(str(o.get("tradingSymbol") or ""))
        status = str(o.get("orderStatus") or "").upper()
        qty = int(max(0, math.floor(_num(o.get("quantity")))))
        filled = int(max(0, math.floor(_num(o.get("filledQty")))))
        rem_raw = o.get("remainingQuantity")
        rem = int(max(0, math.floor(_num(rem_raw)))) if rem_raw is not None else max(0, qty - filled)
        out.append(
            {
                "broker": "DHAN",
                "order_id": str(o.get("orderId") or ""),
                "correlation_id": str(o.get("correlationId") or ""),
                "symbol": sym,
                "exchange_segment": str(o.get("exchangeSegment") or "NSE_EQ").upper(),
                "security_id": str(o.get("securityId") or ""),
                "order_status": status,
                "order_type": str(o.get("orderType") or "LIMIT").upper(),
                "variety": "amo" if o.get("afterMarketOrder") else "regular",
                "quantity": qty,
                "remaining_qty": rem,
                "filled_qty": filled,
                "price": round(_num(o.get("price")), 2),
                "after_market_order": bool(o.get("afterMarketOrder")),
                "create_time": o.get("createTime"),
                "is_gtt": False,
                "is_terminal": status in _TERMINAL_ORDER_STATUSES,
                "is_open": status not in _TERMINAL_ORDER_STATUSES and status != "TRADED",
            }
        )
    return out


def _normalize_kite_sell_orders(
    raw_orders: list[dict[str, Any]],
    raw_gtts: Optional[list[dict[str, Any]]] = None,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for o in raw_orders:
        tx = str(o.get("transaction_type") or "").upper()
        if tx != "SELL":
            continue
        prod = str(o.get("product") or "CNC").upper()
        if prod and prod != "CNC":
            continue
        sym, _ = _clean_symbol(str(o.get("tradingsymbol") or ""))
        exch = str(o.get("exchange") or "NSE").upper()
        seg = "BSE_EQ" if "BSE" in exch else "NSE_EQ"
        status = str(o.get("status") or "").upper()
        qty = int(max(0, math.floor(_num(o.get("quantity")))))
        filled = int(max(0, math.floor(_num(o.get("filled_quantity")))))
        rem_raw = o.get("pending_quantity")
        rem = int(max(0, math.floor(_num(rem_raw)))) if rem_raw is not None else max(0, qty - filled)
        variety = str(o.get("variety") or "regular").lower()
        out.append(
            {
                "broker": "KITE",
                "order_id": str(o.get("order_id") or ""),
                "correlation_id": str(o.get("tag") or ""),
                "symbol": sym,
                "exchange_segment": seg,
                "security_id": str(o.get("instrument_token") or ""),
                "order_status": status,
                "order_type": str(o.get("order_type") or "LIMIT").upper(),
                "variety": variety,
                "quantity": qty,
                "remaining_qty": rem,
                "filled_qty": filled,
                "price": round(_num(o.get("price")), 2),
                "after_market_order": variety == "amo",
                "create_time": o.get("order_timestamp"),
                "is_gtt": False,
                "is_terminal": status in _TERMINAL_ORDER_STATUSES,
                "is_open": status not in _TERMINAL_ORDER_STATUSES and status != "COMPLETE",
            }
        )

    for g in raw_gtts or []:
        g_status = str(g.get("status") or "").lower()
        cond = g.get("condition") if isinstance(g.get("condition"), dict) else {}
        orders = g.get("orders") if isinstance(g.get("orders"), list) else []
        for idx, ord_leg in enumerate(orders or []):
            if not isinstance(ord_leg, dict):
                continue
            if str(ord_leg.get("transaction_type") or "").upper() != "SELL":
                continue
            if str(ord_leg.get("product") or "CNC").upper() != "CNC":
                continue
            sym, _ = _clean_symbol(str(ord_leg.get("tradingsymbol") or (cond or {}).get("tradingsymbol") or ""))
            exch = str(ord_leg.get("exchange") or (cond or {}).get("exchange") or "NSE").upper()
            seg = "BSE_EQ" if "BSE" in exch else "NSE_EQ"
            qty = int(max(0, math.floor(_num(ord_leg.get("quantity")))))
            is_active = g_status == "active"
            out.append(
                {
                    "broker": "KITE",
                    "order_id": f"GTT-{g.get('id')}",
                    "gtt_id": str(g.get("id") or ""),
                    "correlation_id": "",
                    "symbol": sym,
                    "exchange_segment": seg,
                    "security_id": "",
                    "order_status": f"GTT_{g_status.upper() or 'ACTIVE'}",
                    "order_type": "GTT_LIMIT",
                    "variety": f"gtt_{idx}",
                    "quantity": qty,
                    "remaining_qty": qty if is_active else 0,
                    "filled_qty": 0,
                    "price": round(_num(ord_leg.get("price")), 2),
                    "after_market_order": False,
                    "create_time": g.get("created_at"),
                    "is_gtt": True,
                    "is_terminal": g_status in {"cancelled", "deleted", "rejected", "expired"},
                    "is_open": is_active,
                }
            )
    return out


def _correlation_id_for(broker: str, rule_id: int, trade_date: str) -> str:
    if broker == "KITE":
        return f"ap_as_{int(rule_id)}"[:20]
    compact = trade_date.replace("-", "")
    return f"ap_as_{int(rule_id)}_{compact}"[:25]


def _todays_placed_orders_by_rule(trade_date: str) -> dict[int, str]:
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT rule_id, dhan_order_id
              FROM dhan_auto_sell_logs
             WHERE trade_date = ?
               AND dry_run = 0
               AND status = 'PLACED'
               AND rule_id IS NOT NULL
             ORDER BY id DESC
            """,
            (trade_date,),
        ).fetchall()
    out: dict[int, str] = {}
    for r in rows:
        rid = int(r["rule_id"])
        if rid not in out and r["dhan_order_id"]:
            out[rid] = str(r["dhan_order_id"])
    return out


def _compute_plan(
    *,
    rules: list[dict[str, Any]],
    holdings_by_broker_sym: dict[tuple[str, str], dict[str, Any]],
    sell_orders: list[dict[str, Any]],
    trade_date: str,
    broker_auth_ready: Optional[dict[str, bool]] = None,
    timing_filter: Optional[str] = None,
    broker_filter: Optional[str] = None,
    rule_ids: Optional[list[int]] = None,
    include_disabled: bool = False,
) -> list[dict[str, Any]]:
    """Compute exact per-rule sell quantities sequentially per (broker, symbol), capped at availableQty."""
    active_orders = [o for o in sell_orders if not o["is_terminal"]]
    open_orders_by_key = {(o["broker"], o["order_id"]): o for o in sell_orders if o["order_id"]}
    logged_today_by_rule = _todays_placed_orders_by_rule(trade_date)

    # Track unblocked open-sell qty per (broker, symbol)
    open_rem_by_key: dict[tuple[str, str], int] = {}
    for o in active_orders:
        if o["is_open"] and o["symbol"]:
            k = (o["broker"], o["symbol"])
            open_rem_by_key[k] = open_rem_by_key.get(k, 0) + int(o["remaining_qty"])

    remaining_by_key: dict[tuple[str, str], int] = {}
    for (brk, sym), h_item in holdings_by_broker_sym.items():
        avail = int(h_item["available_qty"])
        dp_minus_coll = max(0, int(h_item["dp_qty"]) - int(h_item["collateral_qty"]))
        already_blocked = max(0, dp_minus_coll - avail) if dp_minus_coll > 0 else 0
        unblocked_open = max(0, open_rem_by_key.get((brk, sym), 0) - already_blocked)
        remaining_by_key[(brk, sym)] = max(0, avail - unblocked_open)

    wanted_ids = set(int(i) for i in rule_ids) if rule_ids else None
    ordered = sorted(rules, key=lambda r: (r["broker"], r["symbol"], int(r["priority"]), int(r["id"])))

    plan: list[dict[str, Any]] = []
    for r in ordered:
        rid = int(r["id"])
        brk = str(r.get("broker") or "DHAN").upper()
        if not include_disabled and not r["enabled"]:
            continue
        if wanted_ids is not None and rid not in wanted_ids:
            continue
        if broker_filter and brk != broker_filter.strip().upper():
            continue
        if timing_filter and r["order_timing"] != timing_filter:
            continue

        sym = r["symbol"]
        h: Optional[dict[str, Any]] = holdings_by_broker_sym.get((brk, sym))
        avail_qty = int(h["available_qty"]) if h else 0
        rem_before = remaining_by_key.get((brk, sym), 0) if h else 0
        seg = r["exchange_segment"]
        inst = resolve_instrument(sym, exchange_segment=seg)
        sec_id = (h.get("security_id") if h else "") or (inst.security_id if inst else "")
        tick = inst.tick_size if inst else 0.05
        limit_price = round_to_tick(float(r["limit_price"]), tick)

        corr_id = _correlation_id_for(brk, rid, trade_date)
        want_gtt = r["order_timing"] == "GTT"
        dup_order: Optional[dict[str, Any]] = next(
            (
                o
                for o in active_orders
                if o["broker"] == brk
                and (
                    (corr_id and o["correlation_id"] and o["correlation_id"] == corr_id)
                    or (
                        o["symbol"] == sym
                        and o["exchange_segment"] == seg
                        and bool(o.get("is_gtt")) == want_gtt
                        and abs(float(o["price"]) - limit_price) <= max(tick, 0.05)
                    )
                )
            ),
            None,
        )
        if not dup_order and rid in logged_today_by_rule:
            prev_oid = logged_today_by_rule[rid]
            prev_o = open_orders_by_key.get((brk, prev_oid))
            if prev_o and not prev_o["is_terminal"]:
                dup_order = prev_o

        base_entry = {
            "rule_id": rid,
            "broker": brk,
            "symbol": sym,
            "exchange_segment": seg,
            "security_id": sec_id,
            "qty_mode": r["qty_mode"],
            "qty_value": r["qty_value"],
            "limit_price": limit_price,
            "ltp": float(h["ltp"]) if h else limit_price,
            "order_timing": r["order_timing"],
            "priority": r["priority"],
            "enabled": r["enabled"],
            "available_qty": avail_qty,
            "t1_qty": int(h["t1_qty"]) if h else 0,
            "remaining_before": rem_before,
            "remaining_after": rem_before,
            "calculated_qty": 0,
            "est_value": 0.0,
            "correlation_id": corr_id,
            "existing_order_id": dup_order["order_id"] if dup_order else None,
        }

        if not r["enabled"]:
            base_entry["action"] = "DISABLED"
            base_entry["reason"] = "Rule is paused"
            plan.append(base_entry)
            continue

        if broker_auth_ready is not None and not broker_auth_ready.get(brk, True):
            base_entry["action"] = f"SKIPPED_{brk}_LOGIN_NEEDED"
            base_entry["reason"] = (
                "Kite daily OAuth not active — click Connect Kite (1-Click) to sync & execute"
                if brk == "KITE"
                else "Dhan session inactive — check Connection & Sync / TOTP+PIN"
            )
            plan.append(base_entry)
            continue

        if dup_order:
            base_entry["action"] = "SKIPPED_DUPLICATE"
            base_entry["reason"] = f"Already active ({dup_order['order_status']} #{dup_order['order_id']})"
            plan.append(base_entry)
            continue

        if not h or avail_qty <= 0:
            t1_note = f" ({h['t1_qty']} unsettled T+1 shares)" if h and h.get("t1_qty", 0) > 0 else ""
            if not h:
                logger.info("Auto-sell skipped %s (%s): skipped: not_held", sym, brk)
                reason_text = f"skipped: not_held — symbol {sym} is not in {brk} holdings with qty > 0"
            else:
                logger.info("Auto-sell skipped %s (%s): no settled availableQty", sym, brk)
                reason_text = f"No settled availableQty in {brk} holdings{t1_note}"
            base_entry["action"] = "SKIPPED_NO_HOLDING"
            base_entry["reason"] = reason_text
            plan.append(base_entry)
            continue

        if rem_before <= 0:
            base_entry["action"] = "SKIPPED_ZERO_QTY"
            base_entry["reason"] = "All available shares already allocated by higher-priority rules/orders"
            plan.append(base_entry)
            continue

        if r["qty_mode"] == "ALL":
            calc_qty = rem_before
        elif r["qty_mode"] == "PERCENT":
            calc_qty = int(math.floor(rem_before * (float(r["qty_value"]) / 100.0) + 1e-9))
        else:
            calc_qty = min(int(math.floor(float(r["qty_value"]))), rem_before)

        calc_qty = max(0, min(calc_qty, rem_before))
        if calc_qty <= 0:
            base_entry["action"] = "SKIPPED_ZERO_QTY"
            base_entry["reason"] = f"{r['qty_value']}% of {rem_before} remaining shares rounds down to 0"
            plan.append(base_entry)
            continue

        if brk == "DHAN" and not sec_id:
            base_entry["action"] = "ERROR"
            base_entry["reason"] = f"Could not resolve securityId for {sym} ({seg})"
            plan.append(base_entry)
            continue

        remaining_by_key[(brk, sym)] = rem_before - calc_qty
        base_entry["calculated_qty"] = calc_qty
        base_entry["remaining_after"] = rem_before - calc_qty
        base_entry["est_value"] = round(calc_qty * limit_price, 2)
        base_entry["action"] = "READY"
        base_entry["reason"] = f"[{brk}] Sell {calc_qty} of {rem_before} remaining @ ₹{limit_price:.2f}"
        plan.append(base_entry)

    return plan


def _insert_log(conn: Any, entry: dict[str, Any]) -> None:
    conn.execute(
        """
        INSERT INTO dhan_auto_sell_logs (
            broker, run_id, trade_date, rule_id, symbol, exchange_segment, security_id,
            available_qty, remaining_qty, calculated_qty, limit_price, order_timing,
            dry_run, status, dhan_order_id, order_status, message, raw_response_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            entry.get("broker", "DHAN"),
            entry["run_id"],
            entry["trade_date"],
            entry.get("rule_id"),
            entry["symbol"],
            entry["exchange_segment"],
            entry.get("security_id"),
            entry.get("available_qty"),
            entry.get("remaining_qty"),
            entry.get("calculated_qty"),
            entry.get("limit_price"),
            entry.get("order_timing"),
            1 if entry.get("dry_run") else 0,
            entry["status"],
            entry.get("dhan_order_id"),
            entry.get("order_status"),
            entry.get("message"),
            entry.get("raw_response_json"),
        ),
    )


def _is_edis_error(msg: str) -> bool:
    low = (msg or "").lower()
    return any(tok in low for tok in ("edis", "tpin", "ddpi", "poa", "cdsl", "authoris", "authoriz", "debit"))


def get_auto_sell_overview(live: bool = True) -> dict[str, Any]:
    """Return full Auto-Sell UI payload across BOTH Dhan & Zerodha Kite."""
    ensure_db()
    _ensure_hydrated()
    cfg = get_auto_sell_config()
    rules = list_auto_sell_rules(enabled_only=False)
    logs = list_auto_sell_logs(limit=60)
    dhan_st = get_dhan_status(verify=False)
    kite_st = get_kite_status(verify=False)

    now_ist = datetime.now(IST)
    today_ist = now_ist.date()
    today_str = today_ist.isoformat()

    holdings_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    sell_orders: list[dict[str, Any]] = []
    sources_used: list[str] = []
    broker_errors: list[str] = []

    # 1. Dhan holdings & orders
    if live and dhan_st.get("configured") and dhan_st.get("token_active"):
        try:
            client = get_dhan_client()
            d_hold = _normalize_dhan_holdings(run_sync(client.get_holdings()))
            for sym, row in d_hold.items():
                holdings_by_key[("DHAN", sym)] = row
            sell_orders.extend(_normalize_dhan_sell_orders(run_sync(client.get_orders())))
            sources_used.append("live_dhan")
        except Exception as exc:
            broker_errors.append(f"Dhan: {exc}")
            for sym, row in _cached_holdings_fallback("DHAN").items():
                holdings_by_key[("DHAN", sym)] = row
            if any(k[0] == "DHAN" for k in holdings_by_key):
                sources_used.append("cached_dhan")
    else:
        for sym, row in _cached_holdings_fallback("DHAN").items():
            holdings_by_key[("DHAN", sym)] = row
        if any(k[0] == "DHAN" for k in holdings_by_key):
            sources_used.append("cached_dhan")

    # 2. Kite holdings, orders & GTT triggers
    if live and kite_st.get("configured") and kite_st.get("token_active"):
        try:
            kclient = get_kite_client()
            k_hold = _normalize_kite_holdings(run_sync(kclient.get_holdings()))
            for sym, row in k_hold.items():
                holdings_by_key[("KITE", sym)] = row
            k_gtts = []
            try:
                k_gtts = run_sync(kclient.get_gtt_triggers())
            except Exception:
                k_gtts = []
            sell_orders.extend(_normalize_kite_sell_orders(run_sync(kclient.get_orders()), k_gtts))
            sources_used.append("live_kite")
        except Exception as exc:
            broker_errors.append(f"Kite: {exc}")
            for sym, row in _cached_holdings_fallback("KITE").items():
                holdings_by_key[("KITE", sym)] = row
            if any(k[0] == "KITE" for k in holdings_by_key):
                sources_used.append("cached_kite")
    else:
        for sym, row in _cached_holdings_fallback("KITE").items():
            holdings_by_key[("KITE", sym)] = row
        if any(k[0] == "KITE" for k in holdings_by_key):
            sources_used.append("cached_kite")

    preview = _compute_plan(
        rules=rules,
        holdings_by_broker_sym=holdings_by_key,
        sell_orders=sell_orders,
        trade_date=today_str,
        include_disabled=True,
    )

    next_td = (
        today_ist
        if (is_trading_day(today_ist) and now_ist.time() < _parse_hms(cfg["execution_time_ist"], dtime(9, 15, 15)))
        else next_trading_day(today_ist)
    )

    return {
        "config": cfg,
        "runtime": dict(_RUNTIME_STATUS),
        "dhan_status": {
            "configured": bool(dhan_st.get("configured")),
            "token_active": bool(dhan_st.get("token_active")),
            "can_auto_refresh": bool(dhan_st.get("can_auto_refresh")),
            "has_pin": bool(dhan_st.get("has_pin")),
            "has_totp_secret": bool(dhan_st.get("has_totp_secret")),
            "masked_client_id": dhan_st.get("masked_client_id"),
            "token_error": dhan_st.get("token_error"),
        },
        "kite_status": {
            "configured": bool(kite_st.get("configured")),
            "token_active": bool(kite_st.get("token_active")),
            "masked_client_id": kite_st.get("masked_client_id"),
            "user_name": kite_st.get("user_name"),
            "token_error": kite_st.get("token_error"),
        },
        "market_context": {
            "now_ist": now_ist.strftime("%Y-%m-%d %H:%M:%S IST"),
            "is_trading_day": is_trading_day(today_ist),
            "next_scheduled_run_ist": f"{next_td.isoformat()} {cfg['execution_time_ist']} IST",
        },
        "holdings_source": ", ".join(sources_used) if sources_used else "unavailable",
        "broker_error": " | ".join(broker_errors) if broker_errors else None,
        "holdings": sorted(holdings_by_key.values(), key=lambda x: (x["broker"], x["symbol"])),
        "open_sell_orders": [o for o in sell_orders if not o["is_terminal"]],
        "all_sell_orders": sell_orders,
        "rules": rules,
        "preview": preview,
        "logs": logs,
    }


def execute_auto_sell(
    *,
    dry_run: Optional[bool] = None,
    timing_filter: Optional[str] = None,
    broker_filter: Optional[str] = None,
    rule_ids: Optional[list[int]] = None,
    trigger: str = "manual",
) -> dict[str, Any]:
    """Evaluate enabled auto-sell rules across Dhan & Kite and place/simulate sell orders or GTT triggers."""
    ensure_db()
    _ensure_hydrated()

    with _EXEC_LOCK:
        cfg = get_auto_sell_config()
        # config.dry_run acts as an upper-bound paper safety lock (never allows request to force live over paper config)
        req_dry = True if dry_run is None else bool(dry_run)
        is_dry = bool(cfg["dry_run"]) or req_dry
        now_ist = datetime.now(IST)
        today_str = now_ist.date().isoformat()
        run_id = f"as_{now_ist.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"

        rules = list_auto_sell_rules(enabled_only=True, broker=broker_filter)
        if rule_ids:
            wanted = set(int(i) for i in rule_ids)
            rules = [r for r in rules if int(r["id"]) in wanted]
        if timing_filter:
            tf = timing_filter.strip().upper()
            rules = [r for r in rules if r["order_timing"] == tf]

        if not rules:
            return {
                "run_id": run_id,
                "trade_date": today_str,
                "dry_run": is_dry,
                "trigger": trigger,
                "counts": {"total": 0, "placed": 0, "dry_run": 0, "skipped": 0, "errors": 0, "needs_edis": 0},
                "results": [],
                "message": "No matching enabled auto-sell rules.",
            }

        has_dhan = any(r["broker"] == "DHAN" for r in rules)
        has_kite = any(r["broker"] == "KITE" for r in rules)

        holdings_by_key: dict[tuple[str, str], dict[str, Any]] = {}
        sell_orders: list[dict[str, Any]] = []
        broker_ready: dict[str, bool] = {"DHAN": True, "KITE": True}
        broker_fetch_err: dict[str, str] = {}

        dhan_client = None
        kite_client = None

        if has_dhan:
            if not is_dry or get_dhan_status(verify=False).get("can_auto_refresh"):
                try:
                    ensure_dhan_token_fresh(max_age_hours=12.0, force_verify=True)
                except Exception:
                    pass
            try:
                dhan_client = get_dhan_client()
                for sym, row in _normalize_dhan_holdings(run_sync(dhan_client.get_holdings())).items():
                    holdings_by_key[("DHAN", sym)] = row
            except Exception as exc:
                _RUNTIME_STATUS["last_error"] = str(exc)
                _persist_runtime()
                logger.error("Aborting auto-sell execution: DHAN live holdings read failed (%s)", exc)
                return {
                    "status": "aborted",
                    "reason": "live_order_read_failed",
                    "error": str(exc),
                    "run_id": run_id,
                    "trade_date": today_str,
                    "dry_run": is_dry,
                    "trigger": trigger,
                    "counts": {"total": len(rules), "placed": 0, "dry_run": 0, "skipped": 0, "errors": 0, "needs_edis": 0},
                    "results": [],
                }
            try:
                sell_orders.extend(_normalize_dhan_sell_orders(run_sync(dhan_client.get_orders())))
            except Exception as exc:
                _RUNTIME_STATUS["last_error"] = str(exc)
                _persist_runtime()
                logger.error("Aborting auto-sell execution: DHAN live /orders read failed (%s)", exc)
                return {
                    "status": "aborted",
                    "reason": "live_order_read_failed",
                    "error": str(exc),
                    "run_id": run_id,
                    "trade_date": today_str,
                    "dry_run": is_dry,
                    "trigger": trigger,
                    "counts": {"total": len(rules), "placed": 0, "dry_run": 0, "skipped": 0, "errors": 0, "needs_edis": 0},
                    "results": [],
                }

        if has_kite:
            try:
                kite_client = get_kite_client()
                for sym, row in _normalize_kite_holdings(run_sync(kite_client.get_holdings())).items():
                    holdings_by_key[("KITE", sym)] = row
            except Exception as exc:
                if isinstance(exc, KiteAuthError):
                    broker_ready["KITE"] = False
                    broker_fetch_err["KITE"] = str(exc)
                else:
                    _RUNTIME_STATUS["last_error"] = str(exc)
                    _persist_runtime()
                    logger.error("Aborting auto-sell execution: KITE live holdings read failed (%s)", exc)
                    return {
                        "status": "aborted",
                        "reason": "live_order_read_failed",
                        "error": str(exc),
                        "run_id": run_id,
                        "trade_date": today_str,
                        "dry_run": is_dry,
                        "trigger": trigger,
                        "counts": {"total": len(rules), "placed": 0, "dry_run": 0, "skipped": 0, "errors": 0, "needs_edis": 0},
                        "results": [],
                    }
            if broker_ready.get("KITE", True) and kite_client is not None:
                try:
                    k_orders = run_sync(kite_client.get_orders())
                    k_gtts = run_sync(kite_client.get_gtt_triggers())
                    sell_orders.extend(_normalize_kite_sell_orders(k_orders, k_gtts))
                except Exception as exc:
                    _RUNTIME_STATUS["last_error"] = str(exc)
                    _persist_runtime()
                    logger.error("Aborting auto-sell execution: KITE live /orders read failed (%s)", exc)
                    return {
                        "status": "aborted",
                        "reason": "live_order_read_failed",
                        "error": str(exc),
                        "run_id": run_id,
                        "trade_date": today_str,
                        "dry_run": is_dry,
                        "trigger": trigger,
                        "counts": {"total": len(rules), "placed": 0, "dry_run": 0, "skipped": 0, "errors": 0, "needs_edis": 0},
                        "results": [],
                    }

        plan = _compute_plan(
            rules=rules,
            holdings_by_broker_sym=holdings_by_key,
            sell_orders=sell_orders,
            trade_date=today_str,
            broker_auth_ready=None if is_dry else broker_ready,
            timing_filter=timing_filter,
            broker_filter=broker_filter,
            rule_ids=rule_ids,
            include_disabled=False,
        )

        counts = {"total": len(plan), "placed": 0, "dry_run": 0, "skipped": 0, "errors": 0, "needs_edis": 0}
        results: list[dict[str, Any]] = []

        with get_db() as conn:
            for item in plan:
                brk = item["broker"]
                action = item["action"]
                msg_text = item.get("reason")
                if action in {"SKIPPED_DHAN_LOGIN_NEEDED", "SKIPPED_KITE_LOGIN_NEEDED"} and brk in broker_fetch_err:
                    msg_text = f"{msg_text} ({broker_fetch_err[brk]})"

                log_entry: dict[str, Any] = {
                    "broker": brk,
                    "run_id": run_id,
                    "trade_date": today_str,
                    "rule_id": item["rule_id"],
                    "symbol": item["symbol"],
                    "exchange_segment": item["exchange_segment"],
                    "security_id": item.get("security_id"),
                    "available_qty": item.get("available_qty"),
                    "remaining_qty": item.get("remaining_before"),
                    "calculated_qty": item.get("calculated_qty"),
                    "limit_price": item.get("limit_price"),
                    "order_timing": item.get("order_timing"),
                    "dry_run": is_dry,
                    "status": action,
                    "dhan_order_id": item.get("existing_order_id"),
                    "order_status": None,
                    "message": msg_text,
                    "raw_response_json": None,
                }

                if action != "READY":
                    if action.startswith("SKIPPED"):
                        counts["skipped"] += 1
                    elif action == "ERROR":
                        counts["errors"] += 1
                    _insert_log(conn, log_entry)
                    results.append(log_entry)
                    continue

                if is_dry:
                    log_entry["status"] = "DRY_RUN"
                    log_entry["order_status"] = "SIMULATED"
                    log_entry["message"] = (
                        f"[Dry-Run · {brk}] Would SELL {item['calculated_qty']} {item['symbol']} @ "
                        f"₹{item['limit_price']:.2f} ({item['order_timing']})"
                    )
                    counts["dry_run"] += 1
                    _insert_log(conn, log_entry)
                    results.append(log_entry)
                    continue

                # Live Order Placement per Broker
                assert_live_enabled("auto_sell.execute_live")
                try:
                    if brk == "KITE":
                        assert kite_client is not None
                        exch = "BSE" if item["exchange_segment"] == "BSE_EQ" else "NSE"
                        if item["order_timing"] == "GTT":
                            resp = run_sync(
                                kite_client.place_gtt_single_sell(
                                    tradingsymbol=item["symbol"],
                                    exchange=exch,
                                    quantity=int(item["calculated_qty"]),
                                    limit_price=float(item["limit_price"]),
                                    last_price=float(item.get("ltp") or item["limit_price"]),
                                    product="CNC",
                                )
                            )
                            tid = str(resp.get("trigger_id") or "")
                            oid = f"GTT-{tid}" if tid else ""
                            ost = "GTT_ACTIVE"
                        else:
                            variety = "amo" if item["order_timing"] == "AMO" else "regular"
                            resp = run_sync(
                                kite_client.place_order(
                                    tradingsymbol=item["symbol"],
                                    exchange=exch,
                                    transaction_type="SELL",
                                    quantity=int(item["calculated_qty"]),
                                    price=float(item["limit_price"]),
                                    order_type="LIMIT",
                                    product="CNC",
                                    validity="DAY",
                                    variety=variety,
                                    tag=item["correlation_id"],
                                )
                            )
                            oid = str(resp.get("order_id") or "")
                            ost = "OPEN"
                    else:
                        assert dhan_client is not None
                        resp = run_sync(
                            dhan_client.place_order(
                                symbol=item["symbol"],
                                security_id=item["security_id"],
                                exchange_segment=item["exchange_segment"],
                                transaction_type="SELL",
                                quantity=int(item["calculated_qty"]),
                                price=float(item["limit_price"]),
                                order_type="LIMIT",
                                product_type="CNC",
                                validity="DAY",
                                after_market_order=(item["order_timing"] == "AMO"),
                                amo_time="OPEN",
                                correlation_id=item["correlation_id"],
                            )
                        )
                        oid = str(resp.get("orderId") or (resp.get("data") or {}).get("orderId") or "")
                        ost = str(resp.get("orderStatus") or (resp.get("data") or {}).get("orderStatus") or "TRANSIT")

                    log_entry["status"] = "PLACED"
                    log_entry["dhan_order_id"] = oid
                    log_entry["order_status"] = ost
                    log_entry["message"] = (
                        f"[{brk}] Placed SELL {item['calculated_qty']} {item['symbol']} @ ₹{item['limit_price']:.2f}"
                    )
                    log_entry["raw_response_json"] = json.dumps(resp)[:2000]
                    counts["placed"] += 1
                except Exception as exc:
                    msg = str(exc)
                    if _is_edis_error(msg):
                        log_entry["status"] = "SKIPPED_NEEDS_EDIS"
                        log_entry["message"] = f"[{brk}] DDPI/eDIS authorization required: {msg}"
                        counts["needs_edis"] += 1
                    else:
                        log_entry["status"] = "ERROR"
                        log_entry["message"] = f"[{brk}] {msg}"
                        counts["errors"] += 1

                _insert_log(conn, log_entry)
                results.append(log_entry)

        summary = (
            f"Placed: {counts['placed']}, Dry-Run: {counts['dry_run']}, "
            f"Skipped: {counts['skipped']}, eDIS Needed: {counts['needs_edis']}, Errors: {counts['errors']}"
        )
        _RUNTIME_STATUS.update(
            {
                "last_run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "last_run_at_ist": now_ist.strftime("%Y-%m-%d %H:%M:%S IST"),
                "last_run_id": run_id,
                "last_error": None if counts["errors"] == 0 else summary,
                "last_summary": summary,
            }
        )
        if trigger == "scheduler":
            if timing_filter == "AMO":
                _RUNTIME_STATUS["last_run_amo_date"] = today_str
            elif timing_filter == "MARKET_OPEN_DAY":
                _RUNTIME_STATUS["last_run_market_date"] = today_str
                if has_kite and broker_ready.get("KITE"):
                    _RUNTIME_STATUS["last_run_kite_date"] = today_str
        elif trigger == "kite_login" and broker_ready.get("KITE"):
            _RUNTIME_STATUS["last_run_kite_date"] = today_str
        _persist_runtime()

        if cfg.get("telegram_alerts") and (
            counts["placed"] > 0 or counts["errors"] > 0 or counts["needs_edis"] > 0
        ):
            try:
                from backend.notifications.telegram import send_message

                lines = [f"*AquaPro Auto-Sell ({'DRY-RUN' if is_dry else 'LIVE'})* · {today_str}"]
                for res in results[:10]:
                    lines.append(
                        f"• [{res['broker']}] {res['symbol']}: {res['calculated_qty']} @ ₹{res['limit_price']} → `{res['status']}`"
                    )
                send_message("\n".join(lines))
            except Exception:
                pass

        return {
            "run_id": run_id,
            "trade_date": today_str,
            "dry_run": is_dry,
            "trigger": trigger,
            "counts": counts,
            "results": results,
            "summary": summary,
        }


def execute_pending_kite_on_login() -> Optional[dict[str, Any]]:
    """Run enabled KITE auto-sell rules right after a user completes Kite OAuth on a trading day."""
    try:
        now_ist = datetime.now(IST)
        if not is_trading_day(now_ist.date()):
            return None
        cfg = get_auto_sell_config()
        if not cfg.get("enabled") or cfg.get("dry_run"):
            return None
        kite_rules = list_auto_sell_rules(enabled_only=True, broker="KITE")
        if not kite_rules:
            return None
        cur_t = now_ist.time()
        # Only auto-trigger MARKET_OPEN_DAY / GTT when market is open, or AMO/GTT anytime
        if cur_t >= dtime(9, 15, 0) and cur_t < dtime(15, 25, 0):
            return execute_auto_sell(dry_run=False, broker_filter="KITE", trigger="kite_login")
        # Off-market hours: place AMO and GTT rules if configured
        off_mkt = [r for r in kite_rules if r["order_timing"] in {"AMO", "GTT"}]
        if off_mkt:
            return execute_auto_sell(
                dry_run=False,
                broker_filter="KITE",
                rule_ids=[r["id"] for r in off_mkt],
                trigger="kite_login",
            )
    except Exception as exc:
        logger.debug("Auto-sell post-Kite-login run skipped: %s", exc)
    return None


def cancel_auto_sell_order(order_id: str, broker: str = "DHAN", variety: str = "regular") -> dict[str, Any]:
    """Cancel an open order or Kite GTT trigger on Dhan or Zerodha Kite."""
    brk = (broker or "DHAN").strip().upper()
    oid = str(order_id or "").strip()
    if brk == "KITE":
        client = get_kite_client()
        if oid.upper().startswith("GTT-"):
            return run_sync(client.cancel_gtt(oid[4:]))
        return run_sync(client.cancel_order(oid, variety=variety or "regular"))
    return run_sync(get_dhan_client().cancel_order(oid))


def check_holdings_edis(symbol: Optional[str] = None) -> dict[str, Any]:
    """Check Dhan eDIS/DDPI status for holdings (and prepare TPIN form URL if non-DDPI)."""
    ensure_db()
    client = get_dhan_client()
    raw_holdings = run_sync(client.get_holdings())
    holdings = _normalize_dhan_holdings(raw_holdings)

    target_clean = _clean_symbol(symbol or "")[0] if symbol else None
    items: list[dict[str, Any]] = []
    for sym, h in sorted(holdings.items()):
        if target_clean and sym != target_clean:
            continue
        isin = h.get("isin")
        if not isin:
            items.append({"symbol": sym, "isin": None, "status": "NO_ISIN", "approved_qty": 0})
            continue
        try:
            res = run_sync(client.get_edis_status(isin))
            aprvd = int(_num(res.get("aprvdQty") or res.get("approvedQty") or 0))
            raw_status = str(res.get("status") or res.get("edisStatus") or "").upper()
            remarks = str(res.get("remarks") or "")
            authorized = aprvd >= h["available_qty"] or "AUTH" in raw_status or "DDPI" in (raw_status + remarks).upper()
            items.append(
                {
                    "symbol": sym,
                    "isin": isin,
                    "available_qty": h["available_qty"],
                    "approved_qty": aprvd,
                    "authorized": authorized,
                    "status": raw_status or ("AUTHORIZED" if authorized else "PENDING_TPIN"),
                    "remarks": remarks,
                    "raw": res,
                }
            )
        except Exception as exc:
            items.append(
                {
                    "symbol": sym,
                    "isin": isin,
                    "available_qty": h["available_qty"],
                    "authorized": False,
                    "status": "ERROR",
                    "remarks": str(exc),
                }
            )

    return {"items": items, "count": len(items)}


def generate_edis_tpin_and_form(symbol: str) -> dict[str, Any]:
    """Trigger Dhan CDSL TPIN SMS/Email and generate the eDIS authorization form payload for a holding."""
    ensure_db()
    client = get_dhan_client()
    clean_sym, _ = _clean_symbol(symbol)
    holdings = _normalize_dhan_holdings(run_sync(client.get_holdings()))
    h = holdings.get(clean_sym)
    if not h or not h.get("isin"):
        raise AutoSellValidationError(f"Holding {clean_sym} with ISIN not found in Dhan holdings.")

    tpin_res: dict[str, Any] = {}
    try:
        tpin_res = run_sync(client.generate_edis_tpin())
    except Exception:
        tpin_res = {}

    qty = max(1, int(h["available_qty"] or h["total_qty"] or 1))
    exch = "BSE" if h["exchange_segment"] == "BSE_EQ" else "NSE"
    form_res = run_sync(client.generate_edis_form(isin=h["isin"], qty=qty, exchange=exch, segment="EQ", bulk=False))
    return {
        "symbol": clean_sym,
        "isin": h["isin"],
        "qty": qty,
        "tpin": tpin_res,
        "form": form_res,
    }


def _scheduler_tick(now_ist: Optional[datetime] = None) -> None:
    _ensure_hydrated()
    now = now_ist or datetime.now(IST)
    today = now.date()
    today_str = today.isoformat()
    if not is_trading_day(today):
        return

    cfg = get_auto_sell_config()
    rules = list_auto_sell_rules(enabled_only=True)
    if not cfg.get("enabled") or not rules:
        return

    cur_t = now.time()
    has_dhan = any(r["broker"] == "DHAN" for r in rules)
    has_amo = any(r["order_timing"] == "AMO" for r in rules)
    has_mkt = any(r["order_timing"] in {"MARKET_OPEN_DAY", "GTT"} for r in rules)

    if has_dhan:
        earliest_preflight = dtime(8, 35, 0) if has_amo else dtime(9, 5, 0)
        if cur_t >= earliest_preflight and _RUNTIME_STATUS.get("last_auth_refresh_date") != today_str:
            try:
                ensure_dhan_token_fresh(max_age_hours=12.0, force_verify=True)
                _RUNTIME_STATUS["last_auth_refresh_date"] = today_str
                _persist_runtime()
            except Exception as exc:
                logger.warning("Auto-sell morning Dhan token pre-flight failed: %s", exc)

    amo_t = _parse_hms(cfg["amo_time_ist"], dtime(8, 45, 0))
    if has_amo and amo_t <= cur_t < dtime(9, 0, 0) and _RUNTIME_STATUS.get("last_run_amo_date") != today_str:
        try:
            execute_auto_sell(timing_filter="AMO", trigger="scheduler")
        except Exception as exc:
            logger.error("Scheduled AMO auto-sell run failed: %s", exc)

    exec_t = _parse_hms(cfg["execution_time_ist"], dtime(9, 15, 15))
    if has_mkt and exec_t <= cur_t < dtime(15, 25, 0) and _RUNTIME_STATUS.get("last_run_market_date") != today_str:
        try:
            # Execute both MARKET_OPEN_DAY and any Kite GTT rules not yet active
            mkt_ids = [r["id"] for r in rules if r["order_timing"] in {"MARKET_OPEN_DAY", "GTT"}]
            execute_auto_sell(rule_ids=mkt_ids, timing_filter=None, trigger="scheduler")
            _RUNTIME_STATUS["last_run_market_date"] = today_str
            _persist_runtime()
        except Exception as exc:
            logger.error("Scheduled Market-Open auto-sell run failed: %s", exc)


def _auto_sell_loop() -> None:
    _ensure_hydrated()
    _RUNTIME_STATUS["running"] = True
    while not _STOP_EVENT.is_set():
        try:
            _scheduler_tick()
        except Exception as exc:
            logger.debug("Auto-sell scheduler tick error: %s", exc)
        now_t = datetime.now(IST).time()
        wait_s = 10.0 if (dtime(8, 40, 0) <= now_t <= dtime(9, 25, 0)) else 30.0
        _WAKE_EVENT.wait(timeout=wait_s)
        _WAKE_EVENT.clear()
    _RUNTIME_STATUS["running"] = False


def start_auto_sell_loop() -> None:
    global _WORKER_THREAD
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return
    with _LOOP_LOCK:
        if _WORKER_THREAD is not None and _WORKER_THREAD.is_alive():
            return
        _STOP_EVENT.clear()
        _WAKE_EVENT.clear()
        _WORKER_THREAD = threading.Thread(
            target=_auto_sell_loop,
            name="dhan-auto-sell-scheduler",
            daemon=True,
        )
        _WORKER_THREAD.start()


def stop_auto_sell_loop() -> None:
    global _WORKER_THREAD
    with _LOOP_LOCK:
        _STOP_EVENT.set()
        _WAKE_EVENT.set()
        if _WORKER_THREAD is not None and _WORKER_THREAD.is_alive():
            _WORKER_THREAD.join(timeout=2.0)
        _WORKER_THREAD = None
