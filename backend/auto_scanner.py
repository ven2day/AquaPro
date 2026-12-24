"""Zero-AI-Credit Auto-Scanner Loop & Next-Day Paper Order Queue.

Strictly PAPER TRADES ONLY and ZERO LLM / AI credit usage:
- Scans NIFTY 50 / NIFTY 100 / BSE 250 using technical/statistical rules only.
- Separates Short-Term (tomorrow / 1-15d breakout & swing) from Long-Term
  (positional 50/200 SMA trend) candidates.
- Lets the user stage Buy Limit / Market-Open paper orders while market is closed
  and converts triggered orders into virtual paper_trades when prices trigger.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import os
import threading
import uuid
from typing import Any

from backend.db import (
    add_paper_trade,
    ensure_db,
    get_db,
    get_db_path,
    get_setting,
    set_setting,
)
from backend.market_cache import get_history, prefetch_histories
from tradingagents.utils.market_calendar import is_market_open
from tradingagents.utils.ticker import normalize_ticker

logger = logging.getLogger("aquapro.auto_scanner")

AUTO_SCAN_CONFIG_KEY = "auto_scan_config"

DEFAULT_CONFIG: dict[str, Any] = {
    "enabled": False,
    "universe": "nifty100_plus_csv",
    "interval_minutes": 15,
    "min_signals": 2,
    "telegram_alerts": False,
    "auto_stage_short_term_n": 0,
    "auto_stage_long_term_n": 0,
    "default_quantity": 10,
}

_LOOP_LOCK = threading.Lock()
_STOP_EVENT = threading.Event()
_WAKE_EVENT = threading.Event()
_WORKER_THREAD: threading.Thread | None = None
_RUNTIME_SETTINGS_KEY = "auto_scanner_runtime_state"
_HYDRATED_RUNTIME_PATH: str | None = None
_RUNTIME_STATUS: dict[str, Any] = {
    "running": False,
    "last_scan_at": None,
    "last_scan_at_ist": None,
    "last_scan_id": None,
    "last_error": None,
    "last_summary": None,
    "last_data_freshness": None,
    "cycles_completed": 0,
}


def _ensure_runtime_hydrated() -> None:
    global _HYDRATED_RUNTIME_PATH
    try:
        cur_path = os.path.abspath(get_db_path())
    except Exception:
        return
    if _HYDRATED_RUNTIME_PATH == cur_path:
        return
    raw = get_setting(_RUNTIME_SETTINGS_KEY)
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                for k in (
                    "last_scan_at",
                    "last_scan_at_ist",
                    "last_scan_id",
                    "last_error",
                    "last_summary",
                    "last_data_freshness",
                    "cycles_completed",
                ):
                    if k in parsed:
                        _RUNTIME_STATUS[k] = parsed[k]
        except Exception:
            pass
    else:
        _RUNTIME_STATUS.update(
            {
                "last_scan_at": None,
                "last_scan_at_ist": None,
                "last_scan_id": None,
                "last_error": None,
                "last_summary": None,
                "last_data_freshness": None,
                "cycles_completed": 0,
            }
        )
    _HYDRATED_RUNTIME_PATH = cur_path


def _persist_runtime_state() -> None:
    try:
        payload = {k: v for k, v in _RUNTIME_STATUS.items() if k != "running"}
        set_setting(_RUNTIME_SETTINGS_KEY, json.dumps(payload))
    except Exception:
        pass


def get_auto_scan_config() -> dict[str, Any]:
    raw = get_setting(AUTO_SCAN_CONFIG_KEY)
    cfg = dict(DEFAULT_CONFIG)
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                cfg.update(parsed)
        except Exception:
            pass
    cfg["interval_minutes"] = max(5, min(240, int(cfg.get("interval_minutes") or 15)))
    cfg["min_signals"] = max(1, min(5, int(cfg.get("min_signals") or 2)))
    cfg["default_quantity"] = max(1, min(100000, int(cfg.get("default_quantity") or 10)))
    cfg["auto_stage_short_term_n"] = max(0, min(5, int(cfg.get("auto_stage_short_term_n") or 0)))
    cfg["auto_stage_long_term_n"] = max(0, min(5, int(cfg.get("auto_stage_long_term_n") or 0)))
    try:
        from backend.universe_store import get_all_universes

        valid_universes = set(get_all_universes().keys())
    except Exception:
        valid_universes = {"nifty50", "nifty100", "bse250"}
    if cfg.get("universe") not in valid_universes:
        cfg["universe"] = "nifty100_plus_csv" if "nifty100_plus_csv" in valid_universes else "nifty100"
    return cfg


def save_auto_scan_config(updates: dict[str, Any]) -> dict[str, Any]:
    cfg = get_auto_scan_config()
    for key in DEFAULT_CONFIG:
        if key in updates and updates[key] is not None:
            cfg[key] = updates[key]
    set_setting(AUTO_SCAN_CONFIG_KEY, json.dumps(cfg))
    cfg = get_auto_scan_config()
    if cfg["enabled"]:
        start_auto_scanner_loop()
        _WAKE_EVENT.set()
    else:
        stop_auto_scanner_loop()
    return cfg


def _save_scan_alerts(scan_id: str, recs: dict[str, Any]) -> list[dict[str, Any]]:
    st_items = list(recs.get("short_term_buys") or [])[:10]
    lt_items = list(recs.get("long_term_buys") or [])[:10]
    seen_pairs: set[tuple[str, str]] = set()
    rows_to_insert: list[tuple] = []
    saved_preview: list[dict[str, Any]] = []

    for horizon_label, items in (("SHORT_TERM", st_items), ("LONG_TERM", lt_items)):
        for item in items:
            ticker = str(item.get("ticker", "")).upper()
            if not ticker or (ticker, horizon_label) in seen_pairs:
                continue
            tp = item.get("trade_plan") or {}
            reasons = [s.get("type") for s in (item.get("signals") or []) if s.get("type")]
            # Skip actively falling NSE Top Losers from Next-Day BUY alerts unless strong reversal score
            if "Dhan Mover (NSE Top Loser)" in reasons and float(item.get("score") or 0) < 3.5:
                continue
            seen_pairs.add((ticker, horizon_label))
            ltp = float(item.get("price") or 0)
            entry_limit = float(tp.get("entry_limit") or ltp)
            stop_loss = float(tp.get("stop_loss") or round(ltp * 0.96, 2))
            target_1 = float(tp.get("target_1") or round(ltp * 1.08, 2))
            setup_type = item.get("setup_type") or "Composite Buy"
            rows_to_insert.append(
                (
                    scan_id,
                    ticker,
                    horizon_label,
                    setup_type,
                    item.get("direction"),
                    float(item.get("score") or 0),
                    item.get("confidence"),
                    int(item.get("success_probability") or 50),
                    ltp,
                    entry_limit,
                    stop_loss,
                    target_1,
                    json.dumps(reasons),
                )
            )
            saved_preview.append(
                {
                    "ticker": ticker,
                    "horizon": horizon_label,
                    "setup_type": setup_type,
                    "direction": item.get("direction"),
                    "score": float(item.get("score") or 0),
                    "entry_limit": entry_limit,
                    "stop_loss": stop_loss,
                    "target_1": target_1,
                }
            )

    if rows_to_insert:
        with get_db() as conn:
            conn.executemany(
                """INSERT INTO auto_scan_alerts
                   (scan_id, ticker, horizon, setup_type, direction, score, confidence,
                    success_probability, ltp, entry_limit, stop_loss, target_1, reasons_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                rows_to_insert,
            )
    return saved_preview


def list_scan_alerts(
    horizon: str | None = None,
    limit: int = 30,
    universe: str | None = None,
) -> list[dict[str, Any]]:
    allowed_tickers: set[str] | None = None
    if universe:
        try:
            from backend.universe_store import resolve_universe_tickers

            resolved = resolve_universe_tickers(universe)
            allowed_tickers = set()
            for t in resolved:
                raw = str(t or "").strip().upper()
                if not raw:
                    continue
                allowed_tickers.add(raw)
                if raw.endswith(".NS") or raw.endswith(".BO"):
                    allowed_tickers.add(raw[:-3])
        except Exception:
            allowed_tickers = None

    fetch_cap = max(120, min(500, limit * 15)) if allowed_tickers is not None else max(50, min(500, limit * 8))
    with get_db() as conn:
        latest_row = conn.execute("SELECT date(MAX(created_at)) AS d FROM auto_scan_alerts").fetchone()
        latest_day = latest_row["d"] if latest_row and latest_row["d"] else None
        if horizon and horizon.upper() in ("SHORT_TERM", "LONG_TERM"):
            if latest_day:
                rows = conn.execute(
                    """SELECT * FROM auto_scan_alerts
                       WHERE horizon = ? AND date(created_at) = ?
                       ORDER BY id DESC LIMIT ?""",
                    (horizon.upper(), latest_day, fetch_cap),
                ).fetchall()
            else:
                rows = conn.execute(
                    """SELECT * FROM auto_scan_alerts
                       WHERE horizon = ?
                       ORDER BY id DESC LIMIT ?""",
                    (horizon.upper(), fetch_cap),
                ).fetchall()
        else:
            if latest_day:
                rows = conn.execute(
                    "SELECT * FROM auto_scan_alerts WHERE date(created_at) = ? ORDER BY id DESC LIMIT ?",
                    (latest_day, fetch_cap),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM auto_scan_alerts ORDER BY id DESC LIMIT ?",
                    (fetch_cap,),
                ).fetchall()

    out = []
    seen_pairs: set[tuple[str, str]] = set()
    for r in rows:
        d = dict(r)
        ticker_up = str(d.get("ticker", "")).strip().upper()
        bare_up = ticker_up[:-3] if (ticker_up.endswith(".NS") or ticker_up.endswith(".BO")) else ticker_up
        if allowed_tickers is not None and ticker_up not in allowed_tickers and bare_up not in allowed_tickers:
            continue
        pair = (ticker_up, str(d.get("horizon", "")).upper())
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        if d.get("reasons_json"):
            try:
                d["reasons"] = json.loads(d["reasons_json"])
            except Exception:
                d["reasons"] = []
        else:
            d["reasons"] = []
        out.append(d)
        if len(out) >= max(1, min(100, limit)):
            break
    return out


def stage_paper_order(
    ticker: str,
    horizon: str = "SHORT_TERM",
    order_type: str = "LIMIT",
    limit_price: float | None = None,
    quantity: int = 1,
    stop_loss: float | None = None,
    target_price: float | None = None,
    source: str = "next_day_queue",
    notes: str | None = None,
) -> dict[str, Any]:
    """Queue a next-day BUY paper order (strictly virtual, never sent to real broker)."""
    symbol = normalize_ticker(ticker)
    clean_ticker = symbol.split(".", 1)[0].upper()
    norm_horizon = "LONG_TERM" if str(horizon).upper() == "LONG_TERM" else "SHORT_TERM"
    norm_type = "MARKET_OPEN" if str(order_type).upper() == "MARKET_OPEN" else "LIMIT"
    qty = max(1, int(quantity or 1))

    resolved_limit = float(limit_price) if limit_price and limit_price > 0 else None
    if resolved_limit is None:
        hist = get_history(symbol, period="5d")
        if hist.empty:
            return {"ok": False, "error": f"No price data for {symbol}"}
        resolved_limit = round(float(hist["Close"].iloc[-1]), 2)

    with get_db() as conn:
        cur = conn.execute(
            """INSERT INTO staged_paper_orders
               (ticker, horizon, side, order_type, limit_price, quantity, stop_loss, target_price, source, notes, status)
               VALUES (?, ?, 'BUY', ?, ?, ?, ?, ?, ?, ?, 'queued')""",
            (
                clean_ticker,
                norm_horizon,
                norm_type,
                round(resolved_limit, 2),
                qty,
                round(float(stop_loss), 2) if stop_loss else None,
                round(float(target_price), 2) if target_price else None,
                source,
                notes,
            ),
        )
        order_id = cur.lastrowid

    return {
        "ok": True,
        "order_id": order_id,
        "ticker": clean_ticker,
        "horizon": norm_horizon,
        "order_type": norm_type,
        "limit_price": round(resolved_limit, 2),
        "quantity": qty,
        "stop_loss": round(float(stop_loss), 2) if stop_loss else None,
        "target_price": round(float(target_price), 2) if target_price else None,
        "status": "queued",
    }


def list_staged_paper_orders(status: str | None = None) -> list[dict[str, Any]]:
    with get_db() as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM staged_paper_orders WHERE status = ? ORDER BY id DESC",
                (status,),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM staged_paper_orders ORDER BY id DESC").fetchall()
        return [dict(r) for r in rows]


def cancel_staged_paper_order(order_id: int) -> dict[str, Any]:
    with get_db() as conn:
        cur = conn.execute(
            """UPDATE staged_paper_orders
               SET status = 'cancelled', updated_at = datetime('now')
               WHERE id = ? AND status = 'queued'""",
            (order_id,),
        )
        if cur.rowcount == 0:
            return {"ok": False, "error": "Queued order not found"}
    return {"ok": True, "order_id": order_id, "status": "cancelled"}


def process_queued_paper_orders(force_fill: bool = False) -> dict[str, Any]:
    """Evaluate queued paper orders against live/latest OHLC and fill triggered buys."""
    queued = list_staged_paper_orders(status="queued")
    filled: list[dict[str, Any]] = []
    pending = 0

    real_mc = getattr(get_history, "__module__", "") == "backend.market_cache"
    if real_mc and queued:
        symbols = list(dict.fromkeys(normalize_ticker(order["ticker"]) for order in queued))
        prefetch_histories(symbols, period="1y", interval="1d", max_workers=8, force_refresh=True)

    for order in queued:
        symbol = normalize_ticker(order["ticker"])
        hist = get_history(symbol, period="1y") if real_mc else get_history(symbol, period="5d")
        if hist.empty:
            pending += 1
            continue

        last_row = hist.iloc[-1]
        bar_date = str(hist.index[-1])[:10]
        created_raw = str(order.get("created_at") or "").strip()
        created_date = created_raw[:10]
        if created_raw:
            try:
                from tradingagents.utils.market_calendar import IST
                dt_c = datetime.fromisoformat(created_raw.replace("Z", "+00:00"))
                if dt_c.tzinfo is None:
                    dt_c = dt_c.replace(tzinfo=timezone.utc)
                created_date = dt_c.astimezone(IST).date().isoformat()
            except Exception:
                pass

        # Strictly require a newer trading session bar (never fill on the same bar that staged the order).
        if not force_fill and created_date and bar_date <= created_date:
            pending += 1
            continue

        bar_open = float(last_row["Open"])
        bar_low = float(last_row["Low"])
        bar_close = float(last_row["Close"])
        limit_price = float(order["limit_price"])

        should_fill = False
        fill_price = bar_close
        if order["order_type"] == "MARKET_OPEN":
            should_fill = True
            fill_price = round(bar_open or bar_close, 2)
        elif bar_low <= limit_price:
            should_fill = True
            fill_price = round(min(limit_price, bar_open) if bar_open > 0 else limit_price, 2)

        if not should_fill:
            pending += 1
            continue

        sl = order.get("stop_loss")
        tgt = order.get("target_price")
        note_parts = [f"Next-day {order['horizon']} {order['order_type']} fill ({order['quantity']} sh)"]
        if sl:
            note_parts.append(f"SL ₹{sl}")
        if tgt:
            note_parts.append(f"Target ₹{tgt}")
        if order.get("notes"):
            note_parts.append(str(order["notes"]))

        trade_id = add_paper_trade(
            {
                "ticker": order["ticker"],
                "source": "next_day_queue",
                "strategy": f"{order['horizon']} ({order['order_type']})",
                "direction": "LONG",
                "signal": "BUY",
                "entry_price": fill_price,
                "notes": " | ".join(note_parts),
            }
        )

        with get_db() as conn:
            conn.execute(
                """UPDATE staged_paper_orders
                   SET status = 'filled',
                       filled_price = ?,
                       filled_trade_id = ?,
                       filled_at = datetime('now'),
                       updated_at = datetime('now')
                   WHERE id = ?""",
                (fill_price, trade_id, order["id"]),
            )
        filled.append({"order_id": order["id"], "ticker": order["ticker"], "filled_price": fill_price, "trade_id": trade_id})

    return {"checked": len(queued), "filled": filled, "still_queued": pending}


def run_auto_scan_cycle(
    universe: str | None = None,
    min_signals: int | None = None,
    notify_telegram: bool | None = None,
    force_refresh: bool = True,
) -> dict[str, Any]:
    """Run one ₹0-AI scan cycle, persist Short-Term & Long-Term alerts, and check fills."""
    from backend.recommender import recommend
    from tradingagents.utils.market_calendar import IST

    cfg = get_auto_scan_config()
    eff_universe = universe or cfg["universe"]
    eff_min = min_signals if min_signals is not None else cfg["min_signals"]
    send_tg = cfg["telegram_alerts"] if notify_telegram is None else notify_telegram

    scan_id = f"scan_{uuid.uuid4().hex[:8]}"
    recs = recommend(universe=eff_universe, min_signals=eff_min, force_refresh=force_refresh)
    saved = _save_scan_alerts(scan_id, recs)
    data_freshness = recs.get("data_freshness") or {}

    # Optional auto-stage into queued PAPER orders if user configured > 0
    staged_now: list[dict[str, Any]] = []
    already_queued = {
        (o["ticker"], o["horizon"])
        for o in list_staged_paper_orders(status="queued")
    }
    for key, cap, horizon_label in (
        ("short_term_buys", cfg["auto_stage_short_term_n"], "SHORT_TERM"),
        ("long_term_buys", cfg["auto_stage_long_term_n"], "LONG_TERM"),
    ):
        for item in (recs.get(key) or [])[:cap]:
            tkr = str(item.get("ticker", "")).upper()
            if not tkr or (tkr, horizon_label) in already_queued:
                continue
            tp = item.get("trade_plan") or {}
            res = stage_paper_order(
                ticker=tkr,
                horizon=horizon_label,
                order_type="LIMIT",
                limit_price=float(tp.get("entry_limit") or item.get("price") or 0),
                quantity=cfg["default_quantity"],
                stop_loss=tp.get("stop_loss"),
                target_price=tp.get("target_1"),
                source="auto_scanner",
                notes=f"Auto-staged by {scan_id} ({item.get('setup_type', '')})",
            )
            if res.get("ok"):
                staged_now.append(res)
                already_queued.add((tkr, horizon_label))

    fill_report = process_queued_paper_orders(force_fill=False)

    now_utc = datetime.now(timezone.utc)
    now_ist = now_utc.astimezone(IST)
    summary = {
        "scan_id": scan_id,
        "universe": eff_universe,
        "short_term_count": len(recs.get("short_term_buys") or []),
        "long_term_count": len(recs.get("long_term_buys") or []),
        "alerts_saved": len(saved),
        "auto_staged_count": len(staged_now),
        "orders_filled": len(fill_report["filled"]),
        "ai_cost_inr": 0,
        "data_refreshed_at": data_freshness.get("refreshed_at") or now_utc.isoformat(),
        "data_refreshed_at_ist": data_freshness.get("refreshed_at_ist") or now_ist.strftime("%Y-%m-%d %H:%M:%S IST"),
        "expected_trading_date": data_freshness.get("expected_trading_date"),
        "symbols_ok": data_freshness.get("analyzed_ok"),
        "total_symbols": data_freshness.get("total_symbols"),
        "failed_count": data_freshness.get("failed_count", 0),
        "stale_count": data_freshness.get("stale_count", 0),
    }
    _ensure_runtime_hydrated()
    _RUNTIME_STATUS["last_scan_at"] = now_utc.isoformat()
    _RUNTIME_STATUS["last_scan_at_ist"] = now_ist.strftime("%Y-%m-%d %H:%M:%S IST")
    _RUNTIME_STATUS["last_scan_id"] = scan_id
    _RUNTIME_STATUS["last_error"] = None
    _RUNTIME_STATUS["last_summary"] = summary
    _RUNTIME_STATUS["last_data_freshness"] = data_freshness
    _RUNTIME_STATUS["cycles_completed"] = int(_RUNTIME_STATUS["cycles_completed"]) + 1
    _persist_runtime_state()

    if send_tg and (saved or fill_report["filled"]):
        try:
            from backend.notifications.telegram import get_telegram_status, send_message

            if get_telegram_status().get("enabled"):
                st_top = ", ".join(
                    [f"{a['ticker']} (₹{a['entry_limit']})" for a in saved if a["horizon"] == "SHORT_TERM"][:4]
                ) or "None"
                lt_top = ", ".join(
                    [f"{a['ticker']} (₹{a['entry_limit']})" for a in saved if a["horizon"] == "LONG_TERM"][:4]
                ) or "None"
                msg = (
                    f"AquaPro ₹0 Auto-Scan ({eff_universe.upper()})\n"
                    f"Short-Term: {st_top}\n"
                    f"Long-Term: {lt_top}\n"
                    f"Paper Fills: {len(fill_report['filled'])}"
                )
                send_message(msg)
        except Exception as exc:
            logger.warning("Auto-scanner Telegram notification skipped: %s", exc)

    return {
        **summary,
        "alerts": saved,
        "staged": staged_now,
        "fill_report": fill_report,
        "data_freshness": data_freshness,
    }


def get_auto_scanner_status(universe: str | None = None) -> dict[str, Any]:
    from backend.market_cache import get_data_freshness_report

    _ensure_runtime_hydrated()
    cfg = get_auto_scan_config()
    eff_universe = universe or cfg["universe"]
    queued_count = len(list_staged_paper_orders(status="queued"))
    alerts_count = len(list_scan_alerts(limit=50, universe=eff_universe))
    freshness = get_data_freshness_report(universe=eff_universe, period="1y")
    return {
        "config": cfg,
        "active_universe": eff_universe,
        "runtime": dict(_RUNTIME_STATUS),
        "market_open": bool(is_market_open()),
        "queued_orders_count": queued_count,
        "recent_alerts_count": alerts_count,
        "ai_credits_used": 0,
        "cache_coverage": freshness.get("universe_coverage"),
        "expected_trading_date": freshness.get("expected_trading_date"),
        "server_time_ist": freshness.get("server_time_ist"),
    }


def _loop_worker():
    ensure_db()
    _RUNTIME_STATUS["running"] = True
    try:
        while not _STOP_EVENT.is_set():
            cfg = get_auto_scan_config()
            if cfg["enabled"]:
                try:
                    run_auto_scan_cycle()
                except Exception as exc:
                    _RUNTIME_STATUS["last_error"] = str(exc)
                    logger.exception("Auto-scanner background cycle failed")
            wait_seconds = max(300, cfg["interval_minutes"] * 60)
            _WAKE_EVENT.clear()
            # Wait either for interval or config change / stop
            if _STOP_EVENT.wait(timeout=1):
                break
            waited = 1
            while waited < wait_seconds and not _STOP_EVENT.is_set() and not _WAKE_EVENT.is_set():
                step = min(10, wait_seconds - waited)
                if _STOP_EVENT.wait(timeout=step):
                    break
                waited += step
    finally:
        _RUNTIME_STATUS["running"] = False


def start_auto_scanner_loop() -> None:
    """Start background ₹0-AI scan worker if enabled in settings."""
    global _WORKER_THREAD
    with _LOOP_LOCK:
        cfg = get_auto_scan_config()
        if not cfg["enabled"]:
            return
        if _WORKER_THREAD and _WORKER_THREAD.is_alive():
            return
        _STOP_EVENT.clear()
        _WAKE_EVENT.clear()
        _WORKER_THREAD = threading.Thread(
            target=_loop_worker,
            name="aquapro-auto-scanner",
            daemon=True,
        )
        _WORKER_THREAD.start()


def stop_auto_scanner_loop() -> None:
    """Signal background scan worker to stop cleanly."""
    with _LOOP_LOCK:
        _STOP_EVENT.set()
        _WAKE_EVENT.set()
