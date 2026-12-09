"""Strategy Forward-Testing & Auto-Paper Engine (₹0-AI, strict paper-only).

Detects live/latest signals from the 4 /performance rules (gap, volume, breakout,
sr_bounce), enforces real-world guardrails (no duplicate open positions, max open
positions cap, SL/Target/time exits, simulated round-trip slippage), mirrors
entries into `paper_trades`, and tracks Backtest vs Forward live scorecards.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import threading
from typing import Any, Optional

import pandas as pd

from backend.db import (
    add_paper_trade,
    ensure_db,
    get_db,
    get_setting,
    set_setting,
    update_paper_trade_prices,
    update_paper_trade_status,
)
from backend.market_cache import get_history, prefetch_histories
from backend.scanner import UNIVERSES
from tradingagents.utils.market_calendar import IST
from tradingagents.utils.ticker import normalize_ticker

VALID_STRATEGIES: tuple[str, ...] = ("gap", "volume", "breakout", "sr_bounce")
STRATEGY_LABELS: dict[str, str] = {
    "gap": "Gap Up/Down",
    "volume": "Volume Spike",
    "breakout": "Breakout (20-day)",
    "sr_bounce": "Support Bounce",
}
_STRATEGY_SIGNAL_MAP: dict[tuple[str, str], str] = {
    ("gap", "LONG"): "Gap Up (Unfilled)",
    ("gap", "SHORT"): "Gap Down (Unfilled)",
    ("volume", "LONG"): "Volume Spike (Bullish)",
    ("volume", "SHORT"): "Volume Spike (Bearish)",
    ("breakout", "LONG"): "Breakout (Volume Confirmed)",
    ("sr_bounce", "LONG"): "Near Major Support",
}

_CONFIG_KEY = "forward_tester_config"
_RUNTIME_KEY = "forward_tester_runtime"
_RUN_LOCK = threading.Lock()


def _default_config() -> dict[str, Any]:
    return {
        "enabled": False,
        "universe": "nifty100_plus_csv",
        "strategies": list(VALID_STRATEGIES),
        "hold_days": 3,
        "stop_loss_pct": 3.0,
        "target_pct": 5.0,
        "slippage_pct": 0.15,
        "max_open_trades": 5,
        "capital_per_trade": 20000.0,
        "mirror_to_paper_trades": True,
        "strict_paper_only": True,
    }


def _normalize_strategies(val: Any) -> list[str]:
    if not isinstance(val, list):
        return list(VALID_STRATEGIES)
    out = [str(s).strip().lower() for s in val if str(s).strip().lower() in VALID_STRATEGIES]
    return list(dict.fromkeys(out)) or list(VALID_STRATEGIES)


def get_forward_test_config() -> dict[str, Any]:
    ensure_db()
    cfg = _default_config()
    raw = get_setting(_CONFIG_KEY)
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                cfg.update(parsed)
        except Exception:
            pass
    cfg["strategies"] = _normalize_strategies(cfg.get("strategies"))
    cfg["hold_days"] = max(1, min(10, int(cfg.get("hold_days") or 3)))
    cfg["stop_loss_pct"] = max(0.5, min(20.0, float(cfg.get("stop_loss_pct") or 3.0)))
    cfg["target_pct"] = max(0.5, min(30.0, float(cfg.get("target_pct") or 5.0)))
    cfg["slippage_pct"] = max(0.0, min(2.0, float(cfg.get("slippage_pct") if cfg.get("slippage_pct") is not None else 0.15)))
    cfg["max_open_trades"] = max(1, min(25, int(cfg.get("max_open_trades") or 5)))
    cfg["capital_per_trade"] = max(1000.0, min(500000.0, float(cfg.get("capital_per_trade") or 20000.0)))
    cfg["strict_paper_only"] = True  # Paper-only invariant
    return cfg


def save_forward_test_config(updates: dict[str, Any]) -> dict[str, Any]:
    cfg = get_forward_test_config()
    for key in (
        "enabled",
        "universe",
        "strategies",
        "hold_days",
        "stop_loss_pct",
        "target_pct",
        "slippage_pct",
        "max_open_trades",
        "capital_per_trade",
        "mirror_to_paper_trades",
    ):
        if key in updates and updates[key] is not None:
            cfg[key] = updates[key]
    cfg["enabled"] = bool(cfg["enabled"])
    cfg["mirror_to_paper_trades"] = bool(cfg["mirror_to_paper_trades"])
    cfg["universe"] = str(cfg["universe"] or "nifty50").strip().lower()
    cfg["strict_paper_only"] = True
    set_setting(_CONFIG_KEY, json.dumps(cfg))
    return get_forward_test_config()


def _to_bar_dates(hist: pd.DataFrame) -> list[str]:
    dates: list[str] = []
    for idx in hist.index:
        if hasattr(idx, "strftime"):
            dates.append(idx.strftime("%Y-%m-%d"))
        else:
            dates.append(str(idx)[:10])
    return dates


def detect_signals_from_frame(
    ticker: str,
    hist: pd.DataFrame,
    strategies: list[str],
) -> list[dict[str, Any]]:
    """Evaluate latest bar only (zero lookahead) for configured strategy rules."""
    if hist is None or hist.empty or len(hist) < 22:
        return []

    df = hist.dropna(subset=["Open", "High", "Low", "Close"]).copy()
    if len(df) < 22:
        return []

    opens = df["Open"].to_numpy(dtype=float)
    highs = df["High"].to_numpy(dtype=float)
    lows = df["Low"].to_numpy(dtype=float)
    closes = df["Close"].to_numpy(dtype=float)
    vols = (
        df["Volume"].fillna(0).to_numpy(dtype=float)
        if "Volume" in df.columns
        else pd.Series([0.0] * len(df)).to_numpy(dtype=float)
    )
    bar_dates = _to_bar_dates(df)
    sig_date = bar_dates[-1]
    curr_close = float(closes[-1])
    prev_close = float(closes[-2])
    curr_open = float(opens[-1])
    if curr_close <= 0 or prev_close <= 0 or curr_open <= 0:
        return []

    signals: list[dict[str, Any]] = []

    if "gap" in strategies:
        gap_pct = (curr_open - prev_close) / prev_close * 100.0
        if abs(gap_pct) >= 2.0:
            signals.append(
                {
                    "strategy": "gap",
                    "ticker": ticker,
                    "direction": "LONG" if gap_pct > 0 else "SHORT",
                    "signal_date": sig_date,
                    "entry_price": round(curr_close, 2),
                    "strength": round(abs(gap_pct), 2),
                    "setup_details": {"gap_pct": round(gap_pct, 2)},
                }
            )

    if "volume" in strategies:
        avg_vol = float(vols[-21:-1].mean())
        if avg_vol > 0:
            vol_ratio = float(vols[-1]) / avg_vol
            if vol_ratio >= 2.0:
                chg_pct = (curr_close - prev_close) / prev_close * 100.0
                signals.append(
                    {
                        "strategy": "volume",
                        "ticker": ticker,
                        "direction": "LONG" if chg_pct >= 0 else "SHORT",
                        "signal_date": sig_date,
                        "entry_price": round(curr_close, 2),
                        "strength": round(vol_ratio, 2),
                        "setup_details": {
                            "volume_ratio": round(vol_ratio, 2),
                            "price_change_pct": round(chg_pct, 2),
                        },
                    }
                )

    if "breakout" in strategies:
        n_high = float(highs[-21:-1].max())
        avg_vol = float(vols[-21:-1].mean())
        if n_high > 0 and float(highs[-1]) > n_high and avg_vol > 0 and (float(vols[-1]) / avg_vol) >= 1.5:
            brk_pct = (curr_close - n_high) / n_high * 100.0
            signals.append(
                {
                    "strategy": "breakout",
                    "ticker": ticker,
                    "direction": "LONG",
                    "signal_date": sig_date,
                    "entry_price": round(curr_close, 2),
                    "strength": round((float(vols[-1]) / avg_vol) + max(0.0, brk_pct), 2),
                    "setup_details": {
                        "breakout_level": round(n_high, 2),
                        "breakout_pct": round(brk_pct, 2),
                    },
                }
            )

    if "sr_bounce" in strategies:
        recent_low = float(lows[-21:-1].min())
        if recent_low > 0 and abs(float(lows[-1]) - recent_low) / recent_low < 0.01 and curr_close > curr_open:
            candle_pct = (curr_close - curr_open) / curr_open * 100.0
            signals.append(
                {
                    "strategy": "sr_bounce",
                    "ticker": ticker,
                    "direction": "LONG",
                    "signal_date": sig_date,
                    "entry_price": round(curr_close, 2),
                    "strength": round(candle_pct + 1.0, 2),
                    "setup_details": {"support_level": round(recent_low, 2)},
                }
            )

    return signals


def _calc_pnl_pct(direction: str, entry: float, mark: float) -> float:
    if entry <= 0:
        return 0.0
    if direction == "SHORT":
        return (entry - mark) / entry * 100.0
    return (mark - entry) / entry * 100.0


def _evaluate_open_trade(trade: dict[str, Any], hist: pd.DataFrame) -> dict[str, Any]:
    """Advance an open forward trade along subsequent daily bars for SL/Target/Time exits."""
    entry_price = float(trade["entry_price"])
    direction = str(trade["direction"]).upper()
    sl_price = float(trade["stop_loss_price"])
    tgt_price = float(trade["target_price"])
    hold_target = int(trade["hold_days_target"])
    slippage = float(trade["slippage_pct"])
    qty = int(trade["quantity"])
    cap = float(trade["capital_allocated"])
    entry_date = str(trade["entry_date"])

    bar_dates = _to_bar_dates(hist)
    opens = hist["Open"].to_numpy(dtype=float)
    highs = hist["High"].to_numpy(dtype=float)
    lows = hist["Low"].to_numpy(dtype=float)
    closes = hist["Close"].to_numpy(dtype=float)

    post_indices = [i for i, d in enumerate(bar_dates) if d > entry_date]
    if not post_indices:
        latest_close = float(closes[-1])
        gross_pct = _calc_pnl_pct(direction, entry_price, latest_close)
        net_pct = gross_pct - slippage
        return {
            "status": "open",
            "trading_days_held": 0,
            "current_price": round(latest_close, 2),
            "exit_price": None,
            "exit_date": None,
            "exit_reason": None,
            "gross_pnl_pct": round(gross_pct, 2),
            "net_pnl_pct": round(net_pct, 2),
            "net_pnl_inr": round(cap * net_pct / 100.0, 2),
            "quantity": qty,
        }

    days_held = 0
    for idx in post_indices:
        days_held += 1
        b_open = float(opens[idx])
        b_high = float(highs[idx])
        b_low = float(lows[idx])
        b_close = float(closes[idx])
        b_date = bar_dates[idx]

        exit_price: Optional[float] = None
        exit_reason: Optional[str] = None

        if direction == "SHORT":
            if b_high >= sl_price:
                exit_price = max(sl_price, b_open)
                exit_reason = "SL"
            elif b_low <= tgt_price:
                exit_price = min(tgt_price, b_open) if b_open < tgt_price else tgt_price
                exit_reason = "TARGET"
        else:
            if b_low <= sl_price:
                exit_price = min(sl_price, b_open)
                exit_reason = "SL"
            elif b_high >= tgt_price:
                exit_price = max(tgt_price, b_open) if b_open > tgt_price else tgt_price
                exit_reason = "TARGET"

        if exit_reason is None and days_held >= hold_target:
            exit_price = b_close
            exit_reason = "TIME_EXIT"

        if exit_reason is not None and exit_price is not None:
            gross_pct = _calc_pnl_pct(direction, entry_price, exit_price)
            net_pct = gross_pct - slippage
            return {
                "status": "closed",
                "trading_days_held": days_held,
                "current_price": round(exit_price, 2),
                "exit_price": round(exit_price, 2),
                "exit_date": b_date,
                "exit_reason": exit_reason,
                "gross_pnl_pct": round(gross_pct, 2),
                "net_pnl_pct": round(net_pct, 2),
                "net_pnl_inr": round(cap * net_pct / 100.0, 2),
                "quantity": qty,
            }

    latest_idx = post_indices[-1]
    latest_close = float(closes[latest_idx])
    gross_pct = _calc_pnl_pct(direction, entry_price, latest_close)
    net_pct = gross_pct - slippage
    return {
        "status": "open",
        "trading_days_held": days_held,
        "current_price": round(latest_close, 2),
        "exit_price": None,
        "exit_date": None,
        "exit_reason": None,
        "gross_pnl_pct": round(gross_pct, 2),
        "net_pnl_pct": round(net_pct, 2),
        "net_pnl_inr": round(cap * net_pct / 100.0, 2),
        "quantity": qty,
    }


def _sync_mirrored_paper_trade(paper_trade_id: Optional[int], eval_res: dict[str, Any]) -> None:
    if not paper_trade_id:
        return
    price = eval_res.get("exit_price") or eval_res.get("current_price")
    days = int(eval_res.get("trading_days_held") or 0)
    if price:
        field = "price_1d" if days <= 1 else ("price_3d" if days <= 3 else ("price_5d" if days <= 5 else "price_10d"))
        try:
            update_paper_trade_prices(paper_trade_id, {field: float(price)})
        except Exception:
            pass
    if eval_res.get("status") == "closed":
        try:
            update_paper_trade_status(paper_trade_id, "expired")
        except Exception:
            pass


def run_forward_test_cycle(
    universe: Optional[str] = None,
    strategies: Optional[list[str]] = None,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Execute one ₹0-AI forward-test cycle: mark-to-market open trades + open new paper trades."""
    from backend.universe_store import resolve_universe_tickers

    ensure_db()
    with _RUN_LOCK:
        cfg = get_forward_test_config()
        eff_universe = (universe or cfg["universe"] or "nifty50").strip().lower()
        eff_strategies = _normalize_strategies(strategies) if strategies is not None else list(cfg["strategies"])

        # Step 1: Mark-to-market & auto-exit existing open trades
        with get_db() as conn:
            open_rows = [
                dict(r)
                for r in conn.execute("SELECT * FROM forward_test_trades WHERE status = 'open' ORDER BY id ASC").fetchall()
            ]
            seen_keys = {
                (str(r["strategy"]), str(r["ticker"]).upper(), str(r["signal_date"]))
                for r in conn.execute("SELECT strategy, ticker, signal_date FROM forward_test_trades").fetchall()
            }

        open_tickers = [str(r["ticker"]) for r in open_rows]
        open_frames = (
            prefetch_histories(open_tickers, period="1y", interval="1d", max_workers=6, force_refresh=force_refresh)
            if open_tickers
            else {}
        )

        closed_now = 0
        updated_open = 0
        for tr in open_rows:
            sym = normalize_ticker(str(tr["ticker"]))
            hist = open_frames.get(sym)
            if hist is None or hist.empty:
                continue
            ev = _evaluate_open_trade(tr, hist)
            with get_db() as conn:
                conn.execute(
                    """UPDATE forward_test_trades
                       SET status = ?,
                           trading_days_held = ?,
                           current_price = ?,
                           exit_price = ?,
                           exit_date = ?,
                           exit_reason = ?,
                           gross_pnl_pct = ?,
                           net_pnl_pct = ?,
                           net_pnl_inr = ?,
                           updated_at = datetime('now')
                       WHERE id = ?""",
                    (
                        ev["status"],
                        ev["trading_days_held"],
                        ev["current_price"],
                        ev["exit_price"],
                        ev["exit_date"],
                        ev["exit_reason"],
                        ev["gross_pnl_pct"],
                        ev["net_pnl_pct"],
                        ev["net_pnl_inr"],
                        tr["id"],
                    ),
                )
            _sync_mirrored_paper_trade(tr.get("paper_trade_id"), ev)
            if ev["status"] == "closed":
                closed_now += 1
            else:
                updated_open += 1

        # Step 2: Detect latest signals on universe & open capped new paper trades
        stocks = resolve_universe_tickers(eff_universe, base_universes=UNIVERSES, default_key="nifty50")
        uni_frames = prefetch_histories(stocks, period="1y", interval="1d", max_workers=8, force_refresh=force_refresh)

        candidates: list[dict[str, Any]] = []
        for t in stocks:
            sym = normalize_ticker(t)
            df = uni_frames.get(sym)
            if df is None or df.empty:
                continue
            candidates.extend(detect_signals_from_frame(t.upper(), df, eff_strategies))

        candidates.sort(key=lambda c: float(c.get("strength") or 0), reverse=True)

        with get_db() as conn:
            remaining_open = conn.execute(
                "SELECT strategy, ticker FROM forward_test_trades WHERE status = 'open'"
            ).fetchall()
        active_pairs = {(str(r["strategy"]), str(r["ticker"]).upper()) for r in remaining_open}
        open_count = len(remaining_open)
        slots_left = max(0, int(cfg["max_open_trades"]) - open_count)

        current_regime: Optional[str] = None
        try:
            from backend.market_regime import get_current_regime

            current_regime = get_current_regime().get("regime")
        except Exception:
            pass

        opened_now: list[dict[str, Any]] = []
        skipped_cap = 0
        for cand in candidates:
            strat = cand["strategy"]
            tkr = str(cand["ticker"]).upper()
            sig_date = str(cand["signal_date"])
            if (strat, tkr) in active_pairs or (strat, tkr, sig_date) in seen_keys:
                continue
            if slots_left <= 0:
                skipped_cap += 1
                continue

            entry_p = float(cand["entry_price"])
            if entry_p <= 0:
                continue
            sl_pct = float(cfg["stop_loss_pct"]) / 100.0
            tgt_pct = float(cfg["target_pct"]) / 100.0
            if cand["direction"] == "SHORT":
                sl_price = round(entry_p * (1.0 + sl_pct), 2)
                tgt_price = round(entry_p * (1.0 - tgt_pct), 2)
            else:
                sl_price = round(entry_p * (1.0 - sl_pct), 2)
                tgt_price = round(entry_p * (1.0 + tgt_pct), 2)

            cap_alloc = float(cfg["capital_per_trade"])
            qty = max(1, int(cap_alloc / entry_p))
            actual_cap = round(qty * entry_p, 2)
            slippage = float(cfg["slippage_pct"])
            init_net_pct = round(-slippage, 2)
            init_net_inr = round(actual_cap * init_net_pct / 100.0, 2)

            paper_id: Optional[int] = None
            if cfg["mirror_to_paper_trades"]:
                sig_name = _STRATEGY_SIGNAL_MAP.get((strat, cand["direction"]), STRATEGY_LABELS.get(strat, strat))
                try:
                    paper_id = add_paper_trade(
                        {
                            "ticker": tkr,
                            "source": "forward_test",
                            "strategy": f"Forward: {STRATEGY_LABELS.get(strat, strat)}",
                            "direction": cand["direction"],
                            "signal": "BUY" if cand["direction"] == "LONG" else "SELL",
                            "confidence": "MEDIUM",
                            "triggered_signals": [{"type": sig_name, "direction": "BULLISH" if cand["direction"] == "LONG" else "BEARISH"}],
                            "entry_price": entry_p,
                            "notes": f"Auto-Paper Forward ({strat}, hold={cfg['hold_days']}d, SL={cfg['stop_loss_pct']}%, Tgt={cfg['target_pct']}%)",
                            "regime_at_entry": current_regime,
                        }
                    )
                except Exception:
                    paper_id = None

            with get_db() as conn:
                cur = conn.execute(
                    """INSERT INTO forward_test_trades
                       (strategy, universe, ticker, direction, signal_date, entry_date, entry_price,
                        quantity, capital_allocated, stop_loss_price, target_price, hold_days_target,
                        trading_days_held, current_price, slippage_pct, gross_pnl_pct, net_pnl_pct,
                        net_pnl_inr, regime_at_entry, setup_details, paper_trade_id, status)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, 0.0, ?, ?, ?, ?, ?, 'open')""",
                    (
                        strat,
                        eff_universe,
                        tkr,
                        cand["direction"],
                        sig_date,
                        sig_date,
                        entry_p,
                        qty,
                        actual_cap,
                        sl_price,
                        tgt_price,
                        int(cfg["hold_days"]),
                        entry_p,
                        slippage,
                        init_net_pct,
                        init_net_inr,
                        current_regime,
                        json.dumps(cand.get("setup_details") or {}),
                        paper_id,
                    ),
                )
                trade_id = cur.lastrowid

            opened_now.append(
                {
                    "id": trade_id,
                    "strategy": strat,
                    "ticker": tkr,
                    "direction": cand["direction"],
                    "entry_price": entry_p,
                    "stop_loss_price": sl_price,
                    "target_price": tgt_price,
                    "quantity": qty,
                    "signal_date": sig_date,
                }
            )
            active_pairs.add((strat, tkr))
            seen_keys.add((strat, tkr, sig_date))
            slots_left -= 1

        now_utc = datetime.now(timezone.utc)
        runtime_info = {
            "last_run_at": now_utc.isoformat(),
            "last_run_at_ist": now_utc.astimezone(IST).strftime("%Y-%m-%d %H:%M:%S IST"),
            "universe": eff_universe,
            "signals_detected": len(candidates),
            "opened_count": len(opened_now),
            "closed_count": closed_now,
            "updated_open_count": updated_open,
            "skipped_max_cap": skipped_cap,
            "ai_cost_inr": 0,
        }
        set_setting(_RUNTIME_KEY, json.dumps(runtime_info))
        return {**runtime_info, "opened": opened_now}


def close_forward_trade(trade_id: int) -> dict[str, Any]:
    """Manually close an open forward-test paper trade at latest market price."""
    ensure_db()
    with get_db() as conn:
        row = conn.execute("SELECT * FROM forward_test_trades WHERE id = ?", (trade_id,)).fetchone()
    if not row:
        return {"ok": False, "error": "Forward trade not found"}
    tr = dict(row)
    if tr["status"] != "open":
        return {"ok": False, "error": "Trade is already closed"}

    sym = normalize_ticker(str(tr["ticker"]))
    hist = get_history(sym, period="5d")
    exit_price = float(hist.iloc[-1]["Close"]) if not hist.empty else float(tr.get("current_price") or tr["entry_price"])
    gross_pct = _calc_pnl_pct(str(tr["direction"]).upper(), float(tr["entry_price"]), exit_price)
    net_pct = gross_pct - float(tr["slippage_pct"])
    net_inr = float(tr["capital_allocated"]) * net_pct / 100.0
    exit_dt = datetime.now(IST).date().isoformat()

    with get_db() as conn:
        conn.execute(
            """UPDATE forward_test_trades
               SET status = 'closed',
                   current_price = ?,
                   exit_price = ?,
                   exit_date = ?,
                   exit_reason = 'MANUAL',
                   gross_pnl_pct = ?,
                   net_pnl_pct = ?,
                   net_pnl_inr = ?,
                   updated_at = datetime('now')
               WHERE id = ?""",
            (
                round(exit_price, 2),
                round(exit_price, 2),
                exit_dt,
                round(gross_pct, 2),
                round(net_pct, 2),
                round(net_inr, 2),
                trade_id,
            ),
        )
    _sync_mirrored_paper_trade(
        tr.get("paper_trade_id"),
        {"status": "closed", "exit_price": exit_price, "trading_days_held": tr.get("trading_days_held") or 1},
    )
    return {"ok": True, "id": trade_id, "exit_price": round(exit_price, 2), "net_pnl_pct": round(net_pct, 2)}


def reset_forward_trades() -> dict[str, Any]:
    """Clear all forward-test ledger trades cleanly."""
    ensure_db()
    with get_db() as conn:
        cur = conn.execute("DELETE FROM forward_test_trades")
        deleted = cur.rowcount
    set_setting(_RUNTIME_KEY, json.dumps({}))
    return {"ok": True, "deleted": deleted}


def _compute_max_drawdown_pct(closed_rows: list[dict[str, Any]]) -> float:
    if not closed_rows:
        return 0.0
    # Chronological equity curve starting at 100.0
    ordered = sorted(closed_rows, key=lambda r: (str(r.get("exit_date") or ""), int(r.get("id") or 0)))
    equity = 100.0
    peak = 100.0
    max_dd = 0.0
    for r in ordered:
        equity *= 1.0 + float(r.get("net_pnl_pct") or 0.0) / 100.0
        peak = max(peak, equity)
        if peak > 0:
            dd = (peak - equity) / peak * 100.0
            max_dd = max(max_dd, dd)
    return round(max_dd, 2)


def get_forward_test_status(limit: int = 100) -> dict[str, Any]:
    """Return full forward-testing config, per-strategy scorecard, and trade ledger."""
    ensure_db()
    cfg = get_forward_test_config()
    runtime: dict[str, Any] = {}
    raw_rt = get_setting(_RUNTIME_KEY)
    if raw_rt:
        try:
            runtime = json.loads(raw_rt)
        except Exception:
            runtime = {}

    with get_db() as conn:
        all_rows = [
            dict(r)
            for r in conn.execute("SELECT * FROM forward_test_trades ORDER BY id DESC LIMIT 500").fetchall()
        ]

    for r in all_rows:
        if r.get("setup_details"):
            try:
                r["setup_details"] = json.loads(r["setup_details"])
            except Exception:
                pass

    by_strategy: dict[str, dict[str, Any]] = {}
    for strat in VALID_STRATEGIES:
        s_rows = [r for r in all_rows if r["strategy"] == strat]
        open_rows = [r for r in s_rows if r["status"] == "open"]
        closed_rows = [r for r in s_rows if r["status"] == "closed"]

        wins = [r for r in closed_rows if float(r.get("net_pnl_pct") or 0) > 0]
        losses = [r for r in closed_rows if float(r.get("net_pnl_pct") or 0) <= 0]
        closed_n = len(closed_rows)
        win_rate = round(len(wins) / closed_n * 100.0, 1) if closed_n else 0.0
        avg_net = round(sum(float(r.get("net_pnl_pct") or 0) for r in closed_rows) / closed_n, 2) if closed_n else 0.0
        avg_gross = round(sum(float(r.get("gross_pnl_pct") or 0) for r in closed_rows) / closed_n, 2) if closed_n else 0.0
        total_net_inr = round(sum(float(r.get("net_pnl_inr") or 0) for r in closed_rows), 2)
        unrealized_inr = round(sum(float(r.get("net_pnl_inr") or 0) for r in open_rows), 2)

        win_sum = sum(float(r.get("net_pnl_inr") or 0) for r in wins)
        loss_sum = abs(sum(float(r.get("net_pnl_inr") or 0) for r in losses))
        profit_factor = round(win_sum / loss_sum, 2) if loss_sum > 0 else (round(win_sum, 2) if win_sum > 0 else 0.0)

        exits = {
            reason: sum(1 for r in closed_rows if r.get("exit_reason") == reason)
            for reason in ("TARGET", "SL", "TIME_EXIT", "MANUAL")
        }
        by_strategy[strat] = {
            "strategy": strat,
            "label": STRATEGY_LABELS.get(strat, strat),
            "total_trades": len(s_rows),
            "open_trades": len(open_rows),
            "closed_trades": closed_n,
            "wins": len(wins),
            "losses": len(losses),
            "win_rate": win_rate,
            "avg_net_return": avg_net,
            "avg_gross_return": avg_gross,
            "net_pnl_inr": total_net_inr,
            "unrealized_pnl_inr": unrealized_inr,
            "profit_factor": profit_factor,
            "max_drawdown_pct": _compute_max_drawdown_pct(closed_rows),
            "exits": exits,
        }

    open_total = sum(1 for r in all_rows if r["status"] == "open")
    closed_all = [r for r in all_rows if r["status"] == "closed"]
    overall_wins = sum(1 for r in closed_all if float(r.get("net_pnl_pct") or 0) > 0)
    overall = {
        "total_trades": len(all_rows),
        "open_trades": open_total,
        "closed_trades": len(closed_all),
        "win_rate": round(overall_wins / len(closed_all) * 100.0, 1) if closed_all else 0.0,
        "realized_pnl_inr": round(sum(float(r.get("net_pnl_inr") or 0) for r in closed_all), 2),
        "unrealized_pnl_inr": round(sum(float(r.get("net_pnl_inr") or 0) for r in all_rows if r["status"] == "open"), 2),
        "max_drawdown_pct": _compute_max_drawdown_pct(closed_all),
    }

    return {
        "config": cfg,
        "runtime": runtime,
        "overall": overall,
        "scorecard": by_strategy,
        "trades": all_rows[:limit],
    }
