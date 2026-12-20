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
from backend.quant_risk import estimate_nse_roundtrip_cost
from backend.scanner import UNIVERSES
from tradingagents.utils.market_calendar import IST
from tradingagents.utils.ticker import normalize_ticker

VALID_STRATEGIES: tuple[str, ...] = (
    "gap",
    "volume",
    "breakout",
    "sr_bounce",
    "donchian",
    "bollinger_reversion",
    "golden_cross",
)
STRATEGY_LABELS: dict[str, str] = {
    "gap": "Gap Up/Down",
    "volume": "Volume Spike",
    "breakout": "Breakout (20-day)",
    "sr_bounce": "Support Bounce",
    "donchian": "Donchian Breakout (20d)",
    "bollinger_reversion": "Bollinger Reversion",
    "golden_cross": "Golden Cross (20/50)",
}
_STRATEGY_SIGNAL_MAP: dict[tuple[str, str], str] = {
    ("gap", "LONG"): "Gap Up (Held)",
    ("gap", "SHORT"): "Gap Down (Unfilled)",
    ("volume", "LONG"): "Volume Spike (Bullish)",
    ("volume", "SHORT"): "Volume Spike (Bearish)",
    ("breakout", "LONG"): "Breakout (Volume Confirmed)",
    ("breakout", "SHORT"): "Breakdown Below Support",
    ("sr_bounce", "LONG"): "Near Major Support",
    ("donchian", "LONG"): "Donchian Breakout (20d)",
    ("donchian", "SHORT"): "Donchian Breakdown (20d)",
    ("bollinger_reversion", "LONG"): "Bollinger Reversion (Oversold)",
    ("bollinger_reversion", "SHORT"): "Bollinger Reversion (Overbought)",
    ("golden_cross", "LONG"): "Golden Cross (20/50 SMA)",
    ("golden_cross", "SHORT"): "Death Cross (20/50 SMA)",
}

# Qualification gate thresholds before moving a cash-equity strategy from Paper to Live capital
QUALIFICATION_MIN_CLOSED_TRADES = 30
QUALIFICATION_MAX_DRAWDOWN_PCT = 15.0
QUALIFICATION_MIN_PROFIT_FACTOR = 1.15
QUALIFICATION_MIN_WIN_RATE_PCT = 45.0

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
        "include_statutory_costs": False,
        "min_adv_cr": 0.0,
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
    cfg["include_statutory_costs"] = bool(cfg.get("include_statutory_costs", False))
    cfg["min_adv_cr"] = max(0.0, min(500.0, float(cfg.get("min_adv_cr") or 0.0)))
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
        "include_statutory_costs",
        "min_adv_cr",
        "mirror_to_paper_trades",
    ):
        if key in updates and updates[key] is not None:
            cfg[key] = updates[key]
    cfg["enabled"] = bool(cfg["enabled"])
    cfg["include_statutory_costs"] = bool(cfg.get("include_statutory_costs", False))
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

    from backend.signal_primitives import (
        classify_gap,
        close_breakout_status,
        evaluate_bollinger_reversion,
        evaluate_donchian_breakout,
        evaluate_golden_cross,
        partial_day_volume_ratio,
        prior_sr_bounds,
    )

    signals: list[dict[str, Any]] = []
    vol_ratio, avg_vol, _ = partial_day_volume_ratio(vols, float(vols[-1]))

    if "gap" in strategies:
        gap_info = classify_gap(curr_open, curr_close, prev_close, min_gap_pct=2.0)
        if gap_info:
            is_bull_gap = gap_info["direction"] == "BULLISH"
            signals.append(
                {
                    "strategy": "gap",
                    "ticker": ticker,
                    "direction": "LONG" if is_bull_gap else "SHORT",
                    "signal_date": sig_date,
                    "entry_price": round(curr_close, 2),
                    "strength": round(abs(float(gap_info["gap_pct"])), 2),
                    "setup_details": {
                        "gap_pct": round(float(gap_info["gap_pct"]), 2),
                        "signal_type": gap_info["type"],
                    },
                }
            )

    if "volume" in strategies and avg_vol > 0 and vol_ratio >= 2.0:
        chg_pct = (curr_close - prev_close) / prev_close * 100.0
        if (chg_pct > 0.5 and curr_close >= curr_open) or (chg_pct < -0.5 and curr_close <= curr_open):
            signals.append(
                {
                    "strategy": "volume",
                    "ticker": ticker,
                    "direction": "LONG" if chg_pct > 0 else "SHORT",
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
        brk = close_breakout_status(curr_close, highs, lows, vol_ratio, lookback=20)
        if brk and brk["type"] in ("Breakout (Volume Confirmed)", "Breakdown Below Support"):
            is_long = brk["direction"] == "BULLISH"
            signals.append(
                {
                    "strategy": "breakout",
                    "ticker": ticker,
                    "direction": "LONG" if is_long else "SHORT",
                    "signal_date": sig_date,
                    "entry_price": round(curr_close, 2),
                    "strength": round(vol_ratio + abs(float(brk["pct"])), 2),
                    "setup_details": {
                        "breakout_pct": round(float(brk["pct"]), 2),
                        "signal_type": brk["type"],
                    },
                }
            )

    if "sr_bounce" in strategies:
        _, recent_low = prior_sr_bounds(highs, lows, lookback=20)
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

    primitive_evals = (
        ("donchian", evaluate_donchian_breakout(closes, highs, lows, vol_ratio=vol_ratio)),
        ("bollinger_reversion", evaluate_bollinger_reversion(opens, closes)),
        ("golden_cross", evaluate_golden_cross(closes, vol_ratio=vol_ratio)),
    )
    for key, sig in primitive_evals:
        if key in strategies and sig:
            signals.append(
                {
                    "strategy": key,
                    "ticker": ticker,
                    "direction": sig["direction"],
                    "signal_date": sig_date,
                    "entry_price": round(curr_close, 2),
                    "strength": float(sig["strength"]),
                    "setup_details": sig,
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
        payload = {field: float(price)}
        if eval_res.get("status") == "closed" and field != "price_5d":
            payload["price_5d"] = float(price)
        try:
            update_paper_trade_prices(paper_trade_id, payload)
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
        skipped_illiquid = 0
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
            hist_df = uni_frames.get(normalize_ticker(tkr))
            cost_info = estimate_nse_roundtrip_cost(
                actual_cap,
                mode="delivery",
                hist=hist_df,
                custom_slippage_pct=float(cfg["slippage_pct"]),
            )
            min_adv = float(cfg.get("min_adv_cr") or 0.0)
            if min_adv > 0 and cost_info.get("adv_20d_cr") is not None and float(cost_info["adv_20d_cr"]) < min_adv:
                skipped_illiquid += 1
                continue

            slippage = (
                round(float(cost_info["total_cost_pct"]), 4)
                if cfg.get("include_statutory_costs")
                else float(cfg["slippage_pct"])
            )
            init_net_pct = round(-slippage, 2)
            init_net_inr = round(actual_cap * init_net_pct / 100.0, 2)
            enriched_setup = {
                **(cand.get("setup_details") or {}),
                "nse_statutory_cost_pct": cost_info["statutory_cost_pct"],
                "effective_cost_pct": slippage,
                "adv_20d_cr": cost_info.get("adv_20d_cr"),
                "liquidity_flag": cost_info.get("liquidity_flag"),
            }

            paper_id: Optional[int] = None
            if cfg["mirror_to_paper_trades"]:
                setup_sig = (cand.get("setup_details") or {}).get("signal_type")
                sig_name = str(setup_sig or _STRATEGY_SIGNAL_MAP.get((strat, cand["direction"]), STRATEGY_LABELS.get(strat, strat)))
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
                        json.dumps(enriched_setup),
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
            "skipped_illiquid": skipped_illiquid,
            "cost_model": "nse_statutory_plus_impact" if cfg.get("include_statutory_costs") else "flat_slippage",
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


def _evaluate_strategy_qualification(
    *,
    closed_trades: int,
    win_rate: float,
    profit_factor: float,
    max_drawdown_pct: float,
) -> dict[str, Any]:
    """Check whether a strategy meets paper-to-live promotion guardrails."""
    checks = {
        "min_trades_30": closed_trades >= QUALIFICATION_MIN_CLOSED_TRADES,
        "max_dd_ok": closed_trades > 0 and max_drawdown_pct <= QUALIFICATION_MAX_DRAWDOWN_PCT,
        "profit_factor_ok": closed_trades > 0 and profit_factor >= QUALIFICATION_MIN_PROFIT_FACTOR,
        "win_rate_ok": closed_trades > 0 and win_rate >= QUALIFICATION_MIN_WIN_RATE_PCT,
    }
    qualified = all(checks.values())
    progress_pct = min(100, round(closed_trades / QUALIFICATION_MIN_CLOSED_TRADES * 100))
    if qualified:
        reason = f"Live eligible ({closed_trades} trades, PF {profit_factor:.2f}, DD {max_drawdown_pct:.1f}%)"
    elif closed_trades < QUALIFICATION_MIN_CLOSED_TRADES:
        reason = f"Needs {QUALIFICATION_MIN_CLOSED_TRADES - closed_trades} more closed trades ({closed_trades}/{QUALIFICATION_MIN_CLOSED_TRADES})"
    else:
        failed = []
        if not checks["max_dd_ok"]:
            failed.append(f"DD {max_drawdown_pct:.1f}% > {QUALIFICATION_MAX_DRAWDOWN_PCT:.0f}%")
        if not checks["profit_factor_ok"]:
            failed.append(f"PF {profit_factor:.2f} < {QUALIFICATION_MIN_PROFIT_FACTOR:.2f}")
        if not checks["win_rate_ok"]:
            failed.append(f"Win {win_rate:.1f}% < {QUALIFICATION_MIN_WIN_RATE_PCT:.0f}%")
        reason = "Hold in paper (" + ", ".join(failed) + ")"
    return {
        "qualified_for_live": qualified,
        "qualification_progress_pct": progress_pct,
        "qualification_checks": checks,
        "qualification_reason": reason,
    }


def _compute_nifty_benchmark_return(all_rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute NIFTY 50 Buy & Hold return over the forward-test active date span from cache."""
    from backend.market_cache import get_cached_history_only

    dates = sorted(str(r.get("signal_date") or "")[:10] for r in all_rows if r.get("signal_date"))
    if not dates:
        return {"symbol": "NIFTY 50", "benchmark_return_pct": None, "start_date": None, "end_date": None}

    start_date = dates[0]
    for sym, label in (("^NSEI", "NIFTY 50"), ("NIFTYBEES.NS", "NIFTYBEES")):
        df = get_cached_history_only(sym, period="1y", interval="1d")
        if df is None or df.empty or "Close" not in df.columns:
            continue
        idx_dates = [idx.strftime("%Y-%m-%d") if hasattr(idx, "strftime") else str(idx)[:10] for idx in df.index]
        closes = df["Close"].to_numpy(dtype=float)
        start_idx = next((i for i, d in enumerate(idx_dates) if d >= start_date), None)
        if start_idx is None or start_idx >= len(closes):
            continue
        c0 = float(closes[start_idx])
        c1 = float(closes[-1])
        if c0 > 0 and c1 > 0:
            ret = round((c1 - c0) / c0 * 100.0, 2)
            return {
                "symbol": label,
                "benchmark_return_pct": ret,
                "start_date": idx_dates[start_idx],
                "end_date": idx_dates[-1],
            }
    return {"symbol": "NIFTY 50", "benchmark_return_pct": None, "start_date": start_date, "end_date": None}


def get_forward_test_status(limit: int = 100) -> dict[str, Any]:
    """Return full forward-testing config, per-strategy scorecard, benchmark race, and trade ledger."""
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

    sleeve_capital_inr = float(cfg.get("capital_per_trade") or 20000.0) * float(cfg.get("max_open_trades") or 5)
    benchmark = _compute_nifty_benchmark_return(all_rows)
    benchmark["sleeve_capital_inr"] = round(sleeve_capital_inr, 2)
    bench_ret = benchmark.get("benchmark_return_pct")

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
        max_dd_pct = _compute_max_drawdown_pct(closed_rows)
        normalized_ret_pct = round(((total_net_inr + unrealized_inr) / sleeve_capital_inr) * 100.0, 2) if sleeve_capital_inr > 0 else 0.0
        alpha_vs_nifty = round(normalized_ret_pct - float(bench_ret), 2) if bench_ret is not None else None
        qual = _evaluate_strategy_qualification(
            closed_trades=closed_n,
            win_rate=win_rate,
            profit_factor=profit_factor,
            max_drawdown_pct=max_dd_pct,
        )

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
            "normalized_return_pct": normalized_ret_pct,
            "alpha_vs_nifty_pct": alpha_vs_nifty,
            "profit_factor": profit_factor,
            "max_drawdown_pct": max_dd_pct,
            "exits": exits,
            **qual,
        }

    open_total = sum(1 for r in all_rows if r["status"] == "open")
    closed_all = [r for r in all_rows if r["status"] == "closed"]
    overall_wins = sum(1 for r in closed_all if float(r.get("net_pnl_pct") or 0) > 0)
    realized_total_inr = round(sum(float(r.get("net_pnl_inr") or 0) for r in closed_all), 2)
    unrealized_total_inr = round(sum(float(r.get("net_pnl_inr") or 0) for r in all_rows if r["status"] == "open"), 2)
    overall_norm_ret = round(((realized_total_inr + unrealized_total_inr) / sleeve_capital_inr) * 100.0, 2) if sleeve_capital_inr > 0 else 0.0
    overall = {
        "total_trades": len(all_rows),
        "open_trades": open_total,
        "closed_trades": len(closed_all),
        "win_rate": round(overall_wins / len(closed_all) * 100.0, 1) if closed_all else 0.0,
        "realized_pnl_inr": realized_total_inr,
        "unrealized_pnl_inr": unrealized_total_inr,
        "normalized_return_pct": overall_norm_ret,
        "alpha_vs_nifty_pct": round(overall_norm_ret - float(bench_ret), 2) if bench_ret is not None else None,
        "qualified_strategies_count": sum(1 for v in by_strategy.values() if v.get("qualified_for_live")),
        "max_drawdown_pct": _compute_max_drawdown_pct(closed_all),
    }

    return {
        "config": cfg,
        "runtime": runtime,
        "benchmark": benchmark,
        "overall": overall,
        "scorecard": by_strategy,
        "trades": all_rows[:limit],
    }
