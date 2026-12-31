"""Strategy Forward-Testing & Auto-Paper Engine (₹0-AI, strict paper-only).

Detects live/latest signals from the 4 /performance rules (gap, volume, breakout,
sr_bounce), enforces real-world guardrails (no duplicate open positions, max open
positions cap, SL/Target/time exits, simulated round-trip slippage), mirrors
entries into `paper_trades`, and tracks Backtest vs Forward live scorecards.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
import threading
from typing import Any, Optional

import pandas as pd

from backend.db import (
    add_paper_trade,
    close_paper_trade_record,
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
from tradingagents.utils.market_calendar import IST, is_trading_day
from tradingagents.utils.ticker import normalize_ticker

SWING_STRATEGIES: tuple[str, ...] = (
    "gap",
    "volume",
    "breakout",
    "sr_bounce",
    "donchian",
    "bollinger_reversion",
    "golden_cross",
    "quality_pullback",
    "rsi_bounce",
    "momentum_leader",
    "quality_value",
    "sector_leader",
    "delivery_accumulation",
    "volatility_squeeze",
    "lgbm_v2",
    "zigzag_swing",
    "pb_votes_2",
    "pb_votes_3",
    "pb_votes_4",
)
AI_ML_STRATEGIES: tuple[str, ...] = (
    "lgbm_v2",
    "zigzag_swing",
)
CONSENSUS_STRATEGIES: tuple[str, ...] = (
    "pb_votes_2",
    "pb_votes_3",
    "pb_votes_4",
)
INTRADAY_STRATEGIES: tuple[str, ...] = (
    "orb_breakout",
    "vwap_bounce",
    "intraday_momentum",
    "scalper_revert",
)
VALID_STRATEGIES: tuple[str, ...] = SWING_STRATEGIES + INTRADAY_STRATEGIES
STRATEGY_LABELS: dict[str, str] = {
    "gap": "Gap Up/Down",
    "volume": "Volume Spike",
    "breakout": "Breakout (20-day)",
    "sr_bounce": "Support Bounce",
    "donchian": "Donchian Breakout (20d)",
    "bollinger_reversion": "Bollinger Reversion",
    "golden_cross": "Golden Cross (20/50)",
    "quality_pullback": "Quality Pullback",
    "rsi_bounce": "RSI Oversold Turn",
    "momentum_leader": "Momentum Leader",
    "quality_value": "Quality Value Zone",
    "sector_leader": "Sector Rotation Leader",
    "delivery_accumulation": "Institutional Accumulation",
    "volatility_squeeze": "Volatility Squeeze",
    "lgbm_v2": "LightGBM v2 (OOS)",
    "zigzag_swing": "ZigZag Swing AI",
    "pb_votes_2": "Playbook Consensus (2 Votes)",
    "pb_votes_3": "Playbook Sweet Spot (3 Votes)",
    "pb_votes_4": "Playbook Consensus (4 Votes)",
    "orb_breakout": "ORB Breakout (Intraday)",
    "vwap_bounce": "VWAP Bounce (Intraday)",
    "intraday_momentum": "Intraday Momentum (15m)",
    "scalper_revert": "Scalper Snap-Back (15m)",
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
    ("quality_pullback", "LONG"): "Quality Pullback Bounce",
    ("rsi_bounce", "LONG"): "RSI Oversold Rebound",
    ("rsi_bounce", "SHORT"): "RSI Overbought Rollover",
    ("momentum_leader", "LONG"): "Momentum Leader",
    ("quality_value", "LONG"): "Quality Value Zone",
    ("sector_leader", "LONG"): "Sector Rotation Leader",
    ("delivery_accumulation", "LONG"): "Institutional Accumulation",
    ("delivery_accumulation", "SHORT"): "Institutional Distribution",
    ("volatility_squeeze", "LONG"): "Volatility Squeeze Breakout",
    ("volatility_squeeze", "SHORT"): "Volatility Squeeze Breakdown",
    ("lgbm_v2", "LONG"): "LightGBM v2 (OOS) Bullish",
    ("lgbm_v2", "SHORT"): "LightGBM v2 (OOS) Bearish",
    ("zigzag_swing", "LONG"): "ZigZag Swing AI Upside",
    ("zigzag_swing", "SHORT"): "ZigZag Swing AI Pullback",
    ("pb_votes_2", "LONG"): "Playbook 2-Vote Consensus (BUY)",
    ("pb_votes_3", "LONG"): "Playbook 3-Vote Sweet Spot (STRONG BUY)",
    ("pb_votes_4", "LONG"): "Playbook 4-Vote Consensus (STRONG BUY)",
    ("orb_breakout", "LONG"): "ORB Breakout (Intraday)",
    ("orb_breakout", "SHORT"): "ORB Breakdown (Intraday)",
    ("vwap_bounce", "LONG"): "VWAP Bounce (Intraday)",
    ("vwap_bounce", "SHORT"): "VWAP Rejection (Intraday)",
    ("intraday_momentum", "LONG"): "Intraday Momentum Thrust",
    ("intraday_momentum", "SHORT"): "Intraday Downside Thrust",
    ("scalper_revert", "LONG"): "Intraday Scalper Snap-Back",
    ("scalper_revert", "SHORT"): "Intraday Scalper Fade",
}

DEFAULT_WALLET_CAPITAL_INR = 25000.0

# Qualification gate thresholds before moving a cash-equity strategy from Paper to Live capital
QUALIFICATION_MIN_CLOSED_TRADES = 30
QUALIFICATION_MAX_DRAWDOWN_PCT = 15.0
QUALIFICATION_MIN_PROFIT_FACTOR = 1.15
QUALIFICATION_MIN_WIN_RATE_PCT = 45.0

_LIVE_SAFETY_KEY = "forward_live_safety"
_LOOP_LOCK = threading.Lock()
_STOP_EVENT = threading.Event()
_WAKE_EVENT = threading.Event()
_WORKER_THREAD: Optional[threading.Thread] = None

_CONFIG_KEY = "forward_tester_config"
_RUNTIME_KEY = "forward_tester_runtime"
_ML_SEED_KEY = "forward_ml_strategies_seeded_v1"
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
        "max_open_trades": 2,
        "wallet_capital_inr": DEFAULT_WALLET_CAPITAL_INR,
        "isolated_wallets": True,
        "capital_per_trade": 12500.0,
        "include_statutory_costs": True,
        "swing_buy_only": True,
        "min_adv_cr": 0.0,
        "mirror_to_paper_trades": True,
        "strict_paper_only": True,
    }


def _all_known_strategies() -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    """Return `(custom_plugins_map, combined_labels)` merging built-in 18 + `my_strategies/`."""
    from backend.strategy_plugins import load_custom_strategies

    loaded = load_custom_strategies()["plugins"]
    labels = dict(STRATEGY_LABELS)
    for sid, p in loaded.items():
        labels[sid] = str(p.get("name") or sid)
    return loaded, labels


def _normalize_strategies(val: Any) -> list[str]:
    custom_map, _ = _all_known_strategies()
    allowed = set(VALID_STRATEGIES) | set(custom_map.keys())
    if not isinstance(val, list):
        return list(VALID_STRATEGIES) + list(custom_map.keys())
    out = [str(s).strip().lower() for s in val if str(s).strip().lower() in allowed]
    return list(dict.fromkeys(out)) or (list(VALID_STRATEGIES) + list(custom_map.keys()))


def _default_safety_state() -> dict[str, Any]:
    return {
        "master_live_unlocked": False,  # Lock 3a: Global live switch (safe by default)
        "sandbox_only": True,           # Lock 3b: Paper/sandbox guard (must explicitly switch off)
        "kill_switch_engaged": False,   # Emergency stop (tripped by UI or Telegram /kill)
        "hard_global_cap_inr": DEFAULT_WALLET_CAPITAL_INR,
        "armed_strategies": {},         # Lock 2: per-strategy opt-in after Lock 1 passes
    }


def get_live_safety_state() -> dict[str, Any]:
    ensure_db()
    state = _default_safety_state()
    raw = get_setting(_LIVE_SAFETY_KEY)
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                state.update(parsed)
        except Exception:
            pass
    if not isinstance(state.get("armed_strategies"), dict):
        state["armed_strategies"] = {}
    state["master_live_unlocked"] = bool(state.get("master_live_unlocked", False))
    state["sandbox_only"] = bool(state.get("sandbox_only", True))
    state["kill_switch_engaged"] = bool(state.get("kill_switch_engaged", False))
    state["hard_global_cap_inr"] = max(1000.0, min(5000000.0, float(state.get("hard_global_cap_inr") or DEFAULT_WALLET_CAPITAL_INR)))
    return state


def _save_live_safety_state(state: dict[str, Any]) -> dict[str, Any]:
    set_setting(_LIVE_SAFETY_KEY, json.dumps(state))
    return get_live_safety_state()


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
    # One-time migration: enroll LightGBM v2 (OOS) & ZigZag Swing AI into existing configs
    # so users upgrading from legacy 4-strategy configs get AI/ML auto-paper immediately.
    if not get_setting(_ML_SEED_KEY):
        changed = False
        for ml_sid in AI_ML_STRATEGIES:
            if ml_sid not in cfg["strategies"]:
                cfg["strategies"].append(ml_sid)
                changed = True
        set_setting(_ML_SEED_KEY, "1")
        if changed:
            set_setting(_CONFIG_KEY, json.dumps(cfg))
    cfg["hold_days"] = max(1, min(15, int(cfg.get("hold_days") or 3)))
    cfg["stop_loss_pct"] = max(0.5, min(20.0, float(cfg.get("stop_loss_pct") or 3.0)))
    cfg["target_pct"] = max(0.5, min(30.0, float(cfg.get("target_pct") or 5.0)))
    cfg["slippage_pct"] = max(0.0, min(2.0, float(cfg.get("slippage_pct") if cfg.get("slippage_pct") is not None else 0.15)))  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
    cfg["max_open_trades"] = max(1, min(25, int(cfg.get("max_open_trades") or 2)))
    cfg["wallet_capital_inr"] = max(5000.0, min(5000000.0, float(cfg.get("wallet_capital_inr") or DEFAULT_WALLET_CAPITAL_INR)))
    cfg["isolated_wallets"] = bool(cfg.get("isolated_wallets", True))
    raw_cap_per_trade = max(1000.0, min(500000.0, float(cfg.get("capital_per_trade") or 12500.0)))
    # Never let a single trade exceed the wallet (prevents 1-trade blowout + 1-share dust orders).
    cfg["capital_per_trade"] = min(raw_cap_per_trade, cfg["wallet_capital_inr"])
    cfg["include_statutory_costs"] = bool(cfg.get("include_statutory_costs", True))
    cfg["swing_buy_only"] = bool(cfg.get("swing_buy_only", True))
    cfg["min_adv_cr"] = max(0.0, min(500.0, float(cfg.get("min_adv_cr") or 0.0)))
    safety = get_live_safety_state()
    cfg["strict_paper_only"] = not bool(safety.get("master_live_unlocked") and not safety.get("sandbox_only") and not safety.get("kill_switch_engaged"))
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
        "wallet_capital_inr",
        "isolated_wallets",
        "capital_per_trade",
        "include_statutory_costs",
        "swing_buy_only",
        "min_adv_cr",
        "mirror_to_paper_trades",
    ):
        if key in updates and updates[key] is not None:
            cfg[key] = updates[key]
    cfg["enabled"] = bool(cfg["enabled"])
    cfg["include_statutory_costs"] = bool(cfg.get("include_statutory_costs", True))
    cfg["swing_buy_only"] = bool(cfg.get("swing_buy_only", True))
    cfg["isolated_wallets"] = bool(cfg.get("isolated_wallets", True))
    cfg["mirror_to_paper_trades"] = bool(cfg["mirror_to_paper_trades"])
    cfg["universe"] = str(cfg["universe"] or "nifty50").strip().lower()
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
        evaluate_delivery_accumulation,
        evaluate_donchian_breakout,
        evaluate_golden_cross,
        evaluate_intraday_momentum,
        evaluate_momentum_leader,
        evaluate_orb_breakout,
        evaluate_quality_pullback,
        evaluate_quality_value,
        evaluate_rsi_bounce,
        evaluate_scalper_revert,
        evaluate_sector_leader,
        evaluate_volatility_squeeze,
        evaluate_vwap_bounce,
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
        ("quality_pullback", evaluate_quality_pullback(opens, closes, lows, vol_ratio=vol_ratio)),
        ("rsi_bounce", evaluate_rsi_bounce(opens, closes)),
        ("momentum_leader", evaluate_momentum_leader(closes, vol_ratio=vol_ratio)),
        ("quality_value", evaluate_quality_value(opens, closes, lows)),
        ("sector_leader", evaluate_sector_leader(closes, highs, vol_ratio=vol_ratio)),
        ("delivery_accumulation", evaluate_delivery_accumulation(opens, highs, lows, closes, vol_ratio=vol_ratio)),
        ("volatility_squeeze", evaluate_volatility_squeeze(closes, highs, lows, vol_ratio=vol_ratio)),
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
                    "style": "swing",
                    "setup_details": sig,
                }
            )

    return signals


def detect_intraday_signals_from_frame(
    ticker: str,
    intraday_df: pd.DataFrame,
    strategies: list[str],
) -> list[dict[str, Any]]:
    """Evaluate 4 intraday cash-equity strategies on 15m session bars (zero lookahead)."""
    if intraday_df is None or intraday_df.empty or len(intraday_df) < 4:
        return []

    from backend.signal_primitives import (
        evaluate_intraday_momentum,
        evaluate_orb_breakout,
        evaluate_scalper_revert,
        evaluate_vwap_bounce,
    )

    last_ts = intraday_df.index[-1]
    sig_date = last_ts.strftime("%Y-%m-%d") if hasattr(last_ts, "strftime") else str(last_ts)[:10]
    curr_close = float(intraday_df["Close"].iloc[-1])
    if curr_close <= 0:
        return []

    intraday_evals = (
        ("orb_breakout", evaluate_orb_breakout(intraday_df)),
        ("vwap_bounce", evaluate_vwap_bounce(intraday_df)),
        ("intraday_momentum", evaluate_intraday_momentum(intraday_df)),
        ("scalper_revert", evaluate_scalper_revert(intraday_df)),
    )
    out: list[dict[str, Any]] = []
    for key, sig in intraday_evals:
        if key in strategies and sig:
            out.append(
                {
                    "strategy": key,
                    "ticker": ticker,
                    "direction": sig["direction"],
                    "signal_date": sig_date,
                    "entry_price": round(curr_close, 2),
                    "strength": float(sig["strength"]),
                    "style": "intraday",
                    "setup_details": {**sig, "style": "intraday"},
                }
            )
    return out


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
    strat_id = str(trade.get("strategy") or "")
    raw_details = trade.get("setup_details")
    if isinstance(raw_details, str):
        try:
            raw_details = json.loads(raw_details)
        except Exception:
            raw_details = {}
    is_intraday_trade = (strat_id in INTRADAY_STRATEGIES) or (
        isinstance(raw_details, dict) and raw_details.get("style") == "intraday"
    )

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
    prev_ref_close = entry_price
    for idx in post_indices:
        days_held += 1
        b_open = float(opens[idx])
        b_high = float(highs[idx])
        b_low = float(lows[idx])
        b_close = float(closes[idx])
        b_date = bar_dates[idx]

        # Guard against unadjusted corporate actions / stock splits (NSE daily circuit max is 20%).
        if prev_ref_close > 0 and abs(b_close - prev_ref_close) / prev_ref_close > 0.35:
            return {
                "status": "closed",
                "trading_days_held": days_held,
                "current_price": round(b_close, 2),
                "exit_price": round(b_close, 2),
                "exit_date": b_date,
                "exit_reason": "SPLIT_ADJUST",
                "gross_pnl_pct": 0.0,
                "net_pnl_pct": 0.0,
                "net_pnl_inr": 0.0,
                "quantity": qty,
            }
        prev_ref_close = b_close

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

        if exit_reason is None and is_intraday_trade and b_date > entry_date:
            exit_price = b_close
            exit_reason = "EOD_EXIT"
        elif exit_reason is None and days_held >= hold_target:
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


_EXIT_REASON_TO_PAPER_STATUS: dict[str, str] = {
    "SL": "stop_hit",
    "TARGET": "target_hit",
    "TIME_EXIT": "time_exit",
    "EOD_EXIT": "time_exit",
    "MANUAL": "manually_closed",
    "SELL_SIGNAL": "manually_closed",
    "SPLIT_ADJUST": "quarantined",
}


def _sync_mirrored_paper_trade(paper_trade_id: Optional[int], eval_res: dict[str, Any]) -> None:
    if not paper_trade_id:
        return
    price = eval_res.get("exit_price") or eval_res.get("current_price")
    days = int(eval_res.get("trading_days_held") or 0)
    if price and eval_res.get("exit_reason") != "SPLIT_ADJUST":
        field = "price_1d" if days <= 1 else ("price_3d" if days <= 3 else ("price_5d" if days <= 5 else "price_10d"))
        payload = {field: float(price)}
        if eval_res.get("status") == "closed" and field != "price_5d":
            payload["price_5d"] = float(price)
        try:
            update_paper_trade_prices(paper_trade_id, payload)
        except Exception:
            pass
    if eval_res.get("status") == "closed":
        reason = str(eval_res.get("exit_reason") or "").upper()
        paper_status = _EXIT_REASON_TO_PAPER_STATUS.get(reason, "expired")
        exit_px = float(price or 0.0)
        net_pct = float(eval_res.get("net_pnl_pct") or 0.0)
        note = f"Auto-closed ({reason or 'EXIT'}) @ ₹{round(exit_px, 2)} · Net P&L: {net_pct:+.2f}%"
        try:
            close_paper_trade_record(
                paper_trade_id,
                status=paper_status,
                close_price=exit_px,
                closed_pnl_pct=net_pct,
                note=note,
            )
        except Exception:
            try:
                update_paper_trade_status(paper_trade_id, paper_status)
            except Exception:
                pass


def _detect_lgbm_v2_and_zigzag_candidates(
    uni_frames: dict[str, pd.DataFrame],
    stocks: list[str],
    eff_strategies: list[str],
) -> list[dict[str, Any]]:
    """Zero-lookahead batch signal detection for LightGBM v2 (OOS) & ZigZag Swing AI."""
    want_lgbm = "lgbm_v2" in eff_strategies
    want_zz = "zigzag_swing" in eff_strategies
    if not want_lgbm and not want_zz:
        return []

    out: list[dict[str, Any]] = []
    arrays_by_sym: dict[str, tuple[Any, Any, Any, Any, list[str]]] = {}
    clean_df_by_sym: dict[str, pd.DataFrame] = {}
    ticker_by_sym: dict[str, str] = {}

    for t in stocks:
        sym = normalize_ticker(t)
        df = uni_frames.get(sym)
        if df is None or df.empty or len(df) < 65:
            continue
        clean = df.dropna(subset=["High", "Low", "Close"])
        if len(clean) < 65:
            continue
        clean_df_by_sym[sym] = clean
        ticker_by_sym[sym] = t.upper()
        vols = (
            clean["Volume"].fillna(0).to_numpy(dtype=float)
            if "Volume" in clean.columns
            else pd.Series([0.0] * len(clean)).to_numpy(dtype=float)
        )
        arrays_by_sym[sym] = (
            clean["High"].to_numpy(dtype=float),
            clean["Low"].to_numpy(dtype=float),
            clean["Close"].to_numpy(dtype=float),
            vols,
            _to_bar_dates(clean),
        )

    ml_preds: dict[str, dict[str, Any]] = {}
    if arrays_by_sym:
        try:
            from backend.swing_ml import predict_batch_ml_v2

            ml_preds = predict_batch_ml_v2(arrays_by_sym)
        except Exception:
            ml_preds = {}

    if want_lgbm and ml_preds:
        for sym, pred in ml_preds.items():
            tkr_up = ticker_by_sym.get(sym)
            dates = arrays_by_sym[sym][4]
            closes = arrays_by_sym[sym][2]
            if not tkr_up or not dates or len(closes) == 0:
                continue
            entry_p = float(closes[-1])
            p10 = float(pred.get("prob_up_10d") or 50.0)
            if entry_p <= 0 or (44.0 < p10 < 56.0):
                continue
            direction = "LONG" if p10 >= 56.0 else "SHORT"
            prob_side = p10 if direction == "LONG" else (100.0 - p10)
            conf_label = "HIGH" if prob_side >= 62.0 else "MEDIUM"
            out.append(
                {
                    "strategy": "lgbm_v2",
                    "ticker": tkr_up,
                    "direction": direction,
                    "signal_date": dates[-1],
                    "entry_price": round(entry_p, 2),
                    "strength": round(abs(p10 - 50.0), 2),
                    "style": "swing",
                    "hold_days_target": 10,
                    "stop_loss_price": float(pred["stop_price"]) if pred.get("stop_price") else None,
                    "target_price": float(pred["target_price"]) if pred.get("target_price") else None,
                    "success_probability": int(round(prob_side)),
                    "confidence": conf_label,
                    "setup_details": {
                        "signal_type": _STRATEGY_SIGNAL_MAP[("lgbm_v2", direction)],
                        "model_version": "lgbm_v2",
                        "prob_up_5d": pred.get("prob_up_5d"),
                        "prob_up_10d": pred.get("prob_up_10d"),
                        "prob_up_20d": pred.get("prob_up_20d"),
                        "prob_triple_barrier": pred.get("prob_triple_barrier"),
                        "expected_r": pred.get("expected_r"),
                        "atr_14": pred.get("atr_14"),
                    },
                }
            )

    if want_zz and clean_df_by_sym:
        try:
            from aquapro.indicators import TechnicalEngine
            from backend.market_cache import get_cached_history_only
            from backend.sr_engine import canonical_daily_pivots, compute_support_resistance_zones
            from backend.swing_movers import (
                _build_horizon_swing_stats,
                _compute_causal_regime_and_confluence,
                _compute_next_swing_projection,
            )

            nifty_df = get_cached_history_only("^NSEI", period="1y", interval="1d")
            if nifty_df is not None and not nifty_df.empty:
                nifty_df = nifty_df.copy()
                nifty_df.index = pd.DatetimeIndex([pd.Timestamp(x).tz_localize(None) for x in nifty_df.index])
            engine = TechnicalEngine()

            # Evaluate ZigZag Swing AI on cached universe symbols (cap 140 for snappy cycles)
            ordered_syms = sorted(
                clean_df_by_sym.keys(),
                key=lambda s: abs(float((ml_preds.get(s) or {}).get("prob_up_10d") or 50.0) - 50.0),
                reverse=True,
            )[:140]
            for sym in ordered_syms:
                tkr_up = ticker_by_sym.get(sym)
                raw_df = clean_df_by_sym[sym]
                if not tkr_up or len(raw_df) < 65:
                    continue
                try:
                    df = raw_df.copy()
                    df.index = pd.DatetimeIndex([pd.Timestamp(x).tz_localize(None) for x in df.index])
                    entry_p = float(df["Close"].iloc[-1])
                    if entry_p <= 0:
                        continue
                    sig_date = df.index[-1].strftime("%Y-%m-%d")
                    h_stats = _build_horizon_swing_stats(df, current_price=entry_p, benchmark_5d_pct=5.0)
                    tech_eval = engine.compute(df, symbol=tkr_up)
                    pivots_daily, _, _ = canonical_daily_pivots(sym, daily_hist=df)
                    pivots_daily = pivots_daily or {}
                    sr_data = compute_support_resistance_zones(df, n_levels=3, pivots=pivots_daily)
                    conf = _compute_causal_regime_and_confluence(df, nifty_df, sr_data)
                    ml_pt = None
                    if sym in ml_preds:
                        mp = ml_preds[sym]
                        ml_pt = {
                            "prob_up_20d": mp.get("prob_up_20d"),
                            "prob_tb_bull": mp.get("prob_triple_barrier"),
                        }
                    proj = _compute_next_swing_projection(
                        h_stats,
                        tech=tech_eval,
                        sr_data=sr_data,
                        pivots_daily=pivots_daily,
                        current_price=entry_p,
                        confluence=conf,
                        ml_point=ml_pt,
                    )
                    bias = str(proj.get("bias") or "RANGE_BOUND").upper()
                    up_p = float(proj.get("upside_prob_pct") or 50.0)
                    dn_p = float(proj.get("downside_prob_pct") or 50.0)
                    if ("UPSIDE" in bias or "BULL" in bias or "BOUNCE_ZONE" in bias) and up_p >= 55.0:
                        direction = "LONG"
                        prob_side = up_p
                        pt = proj.get("projected_top") or {}
                        pb = proj.get("projected_bottom") or {}
                        tgt_p = float(pt.get("target_price") or entry_p * 1.06)
                        raw_sl = float(pb.get("target_price") or entry_p * 0.94)
                        sl_p = round(max(entry_p * 0.88, min(entry_p * 0.985, raw_sl)), 2)
                        tgt_p = round(max(entry_p * 1.02, tgt_p), 2)
                        hold_d = max(3, min(20, int(pt.get("eta_trading_days") or 10)))
                    elif ("PULLBACK" in bias or "DIP" in bias or "BEAR" in bias) and dn_p >= 55.0:
                        direction = "SHORT"
                        prob_side = dn_p
                        pt = proj.get("projected_top") or {}
                        pb = proj.get("projected_bottom") or {}
                        tgt_p = float(pb.get("target_price") or entry_p * 0.94)
                        raw_sl = float(pt.get("target_price") or entry_p * 1.06)
                        sl_p = round(min(entry_p * 1.12, max(entry_p * 1.015, raw_sl)), 2)
                        tgt_p = round(min(entry_p * 0.98, max(0.05, tgt_p)), 2)
                        hold_d = max(3, min(20, int(pb.get("eta_trading_days") or 10)))
                    else:
                        continue

                    out.append(
                        {
                            "strategy": "zigzag_swing",
                            "ticker": tkr_up,
                            "direction": direction,
                            "signal_date": sig_date,
                            "entry_price": round(entry_p, 2),
                            "strength": round(abs(prob_side - 50.0), 2),
                            "style": "swing",
                            "hold_days_target": hold_d,
                            "stop_loss_price": sl_p,
                            "target_price": tgt_p,
                            "success_probability": int(round(prob_side)),
                            "confidence": "HIGH" if prob_side >= 62.0 else "MEDIUM",
                            "setup_details": {
                                "signal_type": _STRATEGY_SIGNAL_MAP[("zigzag_swing", direction)],
                                "bias": bias,
                                "upside_prob_pct": up_p,
                                "downside_prob_pct": dn_p,
                                "conviction_tier": proj.get("conviction_tier"),
                                "headline": proj.get("headline"),
                                "projected_top": (proj.get("projected_top") or {}).get("target_price"),
                                "projected_bottom": (proj.get("projected_bottom") or {}).get("target_price"),
                            },
                        }
                    )
                except Exception:
                    continue
        except Exception:
            pass

    return out


def _detect_playbook_consensus_candidates(
    universe: str,
    enabled_strategies: list[str],
) -> list[dict[str, Any]]:
    """Emit CNC long-only candidates for exact 2, 3, and 4 Playbook strategy agreement.

    Backtest evidence (4,838 trades, 2022–2026, ₹20K static slot, net of NSE costs):
      - pb_votes_2 (2 votes): 56.9% win · +3.02%/mo · PF 2.30
      - pb_votes_3 (3 votes): 62.4% win · +4.68%/mo · PF 3.04 (Sweet Spot)
      - pb_votes_4 (4 votes): 61.0% win · +3.59%/mo · PF 2.51
    5+ crowded votes are intentionally excluded (51.6% win · PF 1.40).
    """
    active = {s for s in enabled_strategies if s in CONSENSUS_STRATEGIES}
    if not active:
        return []

    try:
        from backend.quant_playbook import _get_cached_matrix
        import numpy as np
        import math
        import warnings

        mat = _get_cached_matrix(universe or "all_csv_sectors", min_bars=260)
        dates: list[str] = mat.get("dates") or []
        syms: list[str] = mat.get("symbols") or []
        C: np.ndarray = mat["C"]
        H: np.ndarray = mat["H"]
        V: np.ndarray = mat["V"]
        adv_cr: np.ndarray = mat["adv_cr"]
        nifty_close: np.ndarray = mat["nifty_close"]
        S, T = C.shape
        if S < 10 or T < 260:
            return []

        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            daily_ret = np.zeros((S, T), dtype=np.float64)
            daily_ret[:, 1:] = np.where(
                np.isfinite(C[:, 1:]) & np.isfinite(C[:, :-1]) & (C[:, :-1] > 0),
                (C[:, 1:] / C[:, :-1]) - 1.0,
                0.0,
            )
            daily_ret = np.clip(daily_ret, -0.35, 0.35)
            nifty_ret = np.zeros(T, dtype=np.float64)
            nifty_ret[1:] = np.where(
                np.isfinite(nifty_close[1:]) & np.isfinite(nifty_close[:-1]) & (nifty_close[:-1] > 0),
                (nifty_close[1:] / nifty_close[:-1]) - 1.0,
                0.0,
            )
            t = T - 1
            c_now = C[:, t]
            vol63 = np.maximum(np.std(daily_ret[:, t - 63 : t + 1], axis=1) * math.sqrt(252.0), 0.05)
            vol126 = np.maximum(np.std(daily_ret[:, t - 126 : t + 1], axis=1) * math.sqrt(252.0), 0.05)
            r5 = (c_now / np.maximum(C[:, t - 5], 1e-9)) - 1.0
            r20 = (c_now / np.maximum(C[:, t - 20], 1e-9)) - 1.0
            r21 = (c_now / np.maximum(C[:, t - 21], 1e-9)) - 1.0
            r63 = (c_now / np.maximum(C[:, t - 63], 1e-9)) - 1.0
            r126 = (c_now / np.maximum(C[:, t - 126], 1e-9)) - 1.0
            r252 = (c_now / np.maximum(C[:, t - 252], 1e-9)) - 1.0
            mom = (C[:, t - 21] / np.maximum(C[:, t - 252], 1e-9)) - 1.0
            sma50 = np.nanmean(C[:, t - 50 : t + 1], axis=1)
            sma200 = np.nanmean(C[:, t - 200 : t + 1], axis=1)

            # Residual momentum
            nr = nifty_ret[t - 252 : t - 21]
            n_var = float(np.var(nr))
            if n_var > 1e-10:
                sr_win = daily_ret[:, t - 252 : t - 21]
                cov = np.mean((sr_win - np.mean(sr_win, axis=1, keepdims=True)) * (nr - float(np.mean(nr))), axis=1)
                beta = np.clip(cov / n_var, -0.5, 3.0)
                nm = (nifty_close[t - 21] / max(nifty_close[t - 252], 1e-9)) - 1.0
                sc_res = (mom - beta * nm) / np.maximum(vol63, 0.08)
            else:
                sc_res = np.full(S, np.nan)

            sc_tsmom = (0.25 * r21 + 0.35 * r63 + 0.40 * r252) / vol63
            sc_cent = (np.sign(r20) + np.sign(r63) + np.sign(r126) + np.sign(r252)) / 4.0 + 0.15 * np.tanh(r252)
            sc_bab = -vol126
            hi252 = np.nanmax(H[:, t - 252 : t + 1], axis=1)
            sc_52w = c_now / np.maximum(hi252, 1e-9)
            hi20 = np.nanmax(H[:, t - 20 : t], axis=1)
            lo10 = np.nanmin(C[:, t - 10 : t], axis=1)
            sc_turtle = np.where((c_now > sma50) & (sma50 > sma200) & (c_now > lo10), (c_now / np.maximum(hi20, 1e-9)) - 1.0 + 0.20 * ((c_now / np.maximum(sma200, 1e-9)) - 1.0), -1.0)
            v20 = np.maximum(np.mean(V[:, t - 20 : t + 1], axis=1), 1.0)
            v63 = np.maximum(np.mean(V[:, t - 63 : t + 1], axis=1), 1.0)
            vol_acc = np.clip(v20 / v63, 0.5, 2.5)
            sc_wq = np.where(c_now > sma200, 0.60 * (r63 / vol63) + 0.40 * (vol_acc - 1.0) * np.sign(r63), np.nan)
            sc_rev = np.where((c_now > sma200) & (r5 < 0.0), -r5, -1.0)

        elig_std = np.isfinite(c_now) & (adv_cr >= 5.0)
        elig_liq = np.isfinite(c_now) & (adv_cr >= 20.0)
        top_n = max(5, min(20, S // 6))

        named_scores = [
            ("residual_mom", sc_res, elig_std),
            ("mom_12_1", mom, elig_std),
            ("aqr_tsmom", sc_tsmom, elig_std),
            ("aqr_century_trend", sc_cent, elig_std),
            ("aqr_bab", sc_bab, elig_std),
            ("high_52w", sc_52w, elig_std),
            ("turtle_donchian", sc_turtle, elig_std),
            ("worldquant_alpha", sc_wq, elig_std),
            ("reversal_5d", sc_rev, elig_liq),
        ]
        voters_by_idx: dict[int, list[str]] = {}
        for sname, sc, elig in named_scores:
            valid = np.flatnonzero(elig & np.isfinite(sc))
            if len(valid) < 3:
                continue
            chosen = valid[np.argsort(sc[valid])[-min(top_n, len(valid)) :]]
            for idx in chosen:
                voters_by_idx.setdefault(int(idx), []).append(sname)

        out: list[dict[str, Any]] = []
        sig_date = dates[-1]
        for idx, voters in voters_by_idx.items():
            cnt = len(voters)
            if cnt not in (2, 3, 4):
                continue
            strat_id = f"pb_votes_{cnt}"
            if strat_id not in active:
                continue
            # Freshness & trend & crash guards
            nz = np.flatnonzero(np.nan_to_num(V[idx], nan=0.0) > 0)
            if len(nz) == 0 or (T - 1 - int(nz[-1])) > 5:
                continue
            px = float(c_now[idx])
            if px <= 0 or not np.isfinite(sma200[idx]) or px < float(sma200[idx]) * 0.98:
                continue
            if float(r5[idx]) <= -0.08:
                continue

            tr = float(np.nanmean(np.abs(np.diff(C[idx, -15:]))))
            atr = max(px * 0.015, tr * 1.35)
            sl_p = round(max(1.0, px - 2.0 * atr), 2)
            tgt_p = round(px + 3.0 * atr, 2)
            prob_map = {2: 57, 3: 62, 4: 61}
            conf_map = {2: "MEDIUM", 3: "HIGH", 4: "HIGH"}
            out.append({
                "strategy": strat_id,
                "ticker": syms[idx].upper(),
                "direction": "LONG",
                "signal_date": sig_date,
                "entry_price": round(px, 2),
                "strength": float(cnt * 20 + (10 if cnt == 3 else 0)),
                "style": "swing",
                "hold_days_target": 21,
                "stop_loss_price": sl_p,
                "target_price": tgt_p,
                "success_probability": prob_map[cnt],
                "confidence": conf_map[cnt],
                "setup_details": {
                    "signal_type": _STRATEGY_SIGNAL_MAP[(strat_id, "LONG")],
                    "votes": cnt,
                    "voters": voters,
                    "ret_5d_pct": round(float(r5[idx]) * 100.0, 2),
                    "adv_cr": round(float(adv_cr[idx]), 1),
                    "above_200dma": True,
                },
            })
        return out
    except Exception:
        return []


def update_open_forward_trades_mtm() -> int:
    """Fast non-blocking mark-to-market of open forward trades from cached live prices."""
    from backend.market_cache import get_cached_history_only

    ensure_db()
    with get_db() as conn:
        open_rows = [
            dict(r)
            for r in conn.execute("SELECT * FROM forward_test_trades WHERE status = 'open'").fetchall()
        ]
    if not open_rows:
        return 0

    px_cache: dict[str, float] = {}
    updated = 0
    for tr in open_rows:
        tkr = str(tr["ticker"])
        sym = normalize_ticker(tkr)
        if sym not in px_cache:
            best_px = 0.0
            best_ts: Any = None
            for per in ("5d", "1mo", "1y"):
                df = get_cached_history_only(sym, period=per, interval="1d")
                if df is None or df.empty or "Close" not in df.columns:
                    continue
                val = float(df["Close"].iloc[-1])
                if val <= 0:
                    continue
                ts = df.index[-1]
                if best_ts is None or str(ts) >= str(best_ts):
                    best_ts = ts
                    best_px = val
            px_cache[sym] = round(best_px, 2) if best_px > 0 else 0.0

        cur_px = px_cache.get(sym) or 0.0
        if cur_px <= 0:
            continue
        prev_px = float(tr.get("current_price") or 0.0)
        if abs(cur_px - prev_px) < 0.01:
            continue
        entry_p = float(tr["entry_price"])
        cap = float(tr.get("capital_allocated") or (entry_p * float(tr.get("quantity") or 1)))
        slip = float(tr.get("slippage_pct") or 0.0)
        gross_pct = _calc_pnl_pct(str(tr["direction"]).upper(), entry_p, cur_px)
        net_pct = gross_pct - slip
        net_inr = cap * net_pct / 100.0
        with get_db() as conn:
            conn.execute(
                """UPDATE forward_test_trades
                   SET current_price = ?, gross_pnl_pct = ?, net_pnl_pct = ?, net_pnl_inr = ?,
                       updated_at = datetime('now')
                   WHERE id = ? AND status = 'open'""",
                (cur_px, round(gross_pct, 2), round(net_pct, 2), round(net_inr, 2), tr["id"]),
            )
        updated += 1
    return updated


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

        custom_map, all_labels = _all_known_strategies()
        want_intraday = any(
            (s in INTRADAY_STRATEGIES) or (s in custom_map and custom_map[s].get("style") == "intraday")
            for s in eff_strategies
        )
        intraday_frames: dict[str, pd.DataFrame] = {}
        if want_intraday:
            try:
                intraday_frames = prefetch_histories(
                    stocks, period="1mo", interval="15m", max_workers=8, force_refresh=force_refresh
                )
            except Exception:
                intraday_frames = {}

        candidates: list[dict[str, Any]] = []
        swing_customs = [custom_map[s] for s in eff_strategies if s in custom_map and custom_map[s].get("style") != "intraday"]
        intraday_customs = [custom_map[s] for s in eff_strategies if s in custom_map and custom_map[s].get("style") == "intraday"]

        for t in stocks:
            sym = normalize_ticker(t)
            tkr_up = t.upper()
            df = uni_frames.get(sym)
            if df is not None and not df.empty:
                candidates.extend(detect_signals_from_frame(tkr_up, df, eff_strategies))
                sig_d = df.index[-1].strftime("%Y-%m-%d") if hasattr(df.index[-1], "strftime") else str(df.index[-1])[:10]
                last_c = float(df["Close"].iloc[-1]) if "Close" in df.columns and not df.empty else 0.0
                if last_c > 0:
                    from backend.strategy_plugins import evaluate_custom_strategy

                    for plg in swing_customs:
                        res = evaluate_custom_strategy(plg, tkr_up, df, sig_d, last_c)
                        if res:
                            candidates.append(res)

            if want_intraday:
                idf = intraday_frames.get(sym)
                if idf is not None and not idf.empty:
                    candidates.extend(detect_intraday_signals_from_frame(tkr_up, idf, eff_strategies))
                    sig_d = idf.index[-1].strftime("%Y-%m-%d") if hasattr(idf.index[-1], "strftime") else str(idf.index[-1])[:10]
                    last_c = float(idf["Close"].iloc[-1]) if "Close" in idf.columns and not idf.empty else 0.0
                    if last_c > 0:
                        from backend.strategy_plugins import evaluate_custom_strategy

                        for plg in intraday_customs:
                            res = evaluate_custom_strategy(plg, tkr_up, idf, sig_d, last_c)
                            if res:
                                candidates.append(res)

        # Include batch AI/ML strategies (LightGBM v2 OOS & ZigZag Swing AI)
        candidates.extend(_detect_lgbm_v2_and_zigzag_candidates(uni_frames, stocks, eff_strategies))
        # Include Playbook Sweet-Spot Consensus strategies (2, 3, and 4 votes; excludes 5+ crowded)
        candidates.extend(_detect_playbook_consensus_candidates(eff_universe, eff_strategies))
        candidates.sort(key=lambda c: float(c.get("strength") or 0), reverse=True)

        with get_db() as conn:
            remaining_open = conn.execute(
                "SELECT strategy, ticker, capital_allocated FROM forward_test_trades WHERE status = 'open'"
            ).fetchall()
        active_pairs = {(str(r["strategy"]), str(r["ticker"]).upper()) for r in remaining_open}
        strat_open_counts: dict[str, int] = {}
        strat_open_cap: dict[str, float] = {}
        for r in remaining_open:
            st_k = str(r["strategy"])
            strat_open_counts[st_k] = strat_open_counts.get(st_k, 0) + 1
            strat_open_cap[st_k] = strat_open_cap.get(st_k, 0.0) + float(r["capital_allocated"] or 0.0)

        open_count = len(remaining_open)
        global_slots_left = max(0, int(cfg["max_open_trades"]) - open_count)
        isolated_wallets = bool(cfg.get("isolated_wallets", True))
        wallet_budget = float(cfg.get("wallet_capital_inr") or DEFAULT_WALLET_CAPITAL_INR)
        swing_buy_only = bool(cfg.get("swing_buy_only", True))

        current_regime: Optional[str] = None
        try:
            from backend.market_regime import get_current_regime

            current_regime = get_current_regime().get("regime")
        except Exception:
            pass

        opened_now: list[dict[str, Any]] = []
        skipped_cap = 0
        skipped_illiquid = 0
        skipped_short_delivery = 0
        for cand in candidates:
            strat = cand["strategy"]
            tkr = str(cand["ticker"]).upper()
            sig_date = str(cand["signal_date"])
            is_intraday = cand.get("style") == "intraday" or (strat in INTRADAY_STRATEGIES)

            # Real NSE cash-delivery rule: no naked overnight SHORT positions on swing trades.
            # On SELL/STRONG SELL signals, exit any matching open BUY position instead of shorting.
            if swing_buy_only and not is_intraday and cand["direction"] == "SHORT":
                if (strat, tkr) in active_pairs:
                    with get_db() as conn:
                        open_hit = conn.execute(
                            "SELECT * FROM forward_test_trades WHERE strategy = ? AND ticker = ? AND direction = 'LONG' AND status = 'open' LIMIT 1",
                            (strat, tkr),
                        ).fetchone()
                    if open_hit:
                        tr_hit = dict(open_hit)
                        exit_p = float(cand["entry_price"])
                        gross_pct = _calc_pnl_pct("LONG", float(tr_hit["entry_price"]), exit_p)
                        net_pct = gross_pct - float(tr_hit.get("slippage_pct") or 0.0)
                        net_inr = float(tr_hit["capital_allocated"]) * net_pct / 100.0
                        with get_db() as conn:
                            conn.execute(
                                """UPDATE forward_test_trades
                                   SET status = 'closed', current_price = ?, exit_price = ?, exit_date = ?,
                                       exit_reason = 'SELL_SIGNAL', gross_pnl_pct = ?, net_pnl_pct = ?,
                                       net_pnl_inr = ?, updated_at = datetime('now')
                                   WHERE id = ?""",
                                (round(exit_p, 2), round(exit_p, 2), sig_date, round(gross_pct, 2), round(net_pct, 2), round(net_inr, 2), tr_hit["id"]),
                            )
                        _sync_mirrored_paper_trade(
                            tr_hit.get("paper_trade_id"),
                            {
                                "status": "closed",
                                "exit_price": exit_p,
                                "exit_reason": "SELL_SIGNAL",
                                "net_pnl_pct": round(net_pct, 2),
                                "trading_days_held": tr_hit.get("trading_days_held") or 1,
                            },
                        )
                        active_pairs.discard((strat, tkr))
                        strat_open_counts[strat] = max(0, strat_open_counts.get(strat, 1) - 1)
                        strat_open_cap[strat] = max(0.0, strat_open_cap.get(strat, 0.0) - float(tr_hit.get("capital_allocated") or 0.0))
                        global_slots_left += 1
                        closed_now += 1
                else:
                    skipped_short_delivery += 1
                continue

            if (strat, tkr) in active_pairs or (strat, tkr, sig_date) in seen_keys:
                continue

            if isolated_wallets:
                cur_cnt = strat_open_counts.get(strat, 0)
                if cur_cnt >= int(cfg["max_open_trades"]):
                    skipped_cap += 1
                    continue
            else:
                if global_slots_left <= 0:
                    skipped_cap += 1
                    continue

            entry_p = float(cand["entry_price"])
            if entry_p <= 0:
                continue
            sl_pct = float(cfg["stop_loss_pct"]) / 100.0
            tgt_pct = float(cfg["target_pct"]) / 100.0
            if cand["direction"] == "SHORT":
                sl_price = float(cand.get("stop_loss_price") or round(entry_p * (1.0 + sl_pct), 2))
                tgt_price = float(cand.get("target_price") or round(entry_p * (1.0 - tgt_pct), 2))
            else:
                sl_price = float(cand.get("stop_loss_price") or round(entry_p * (1.0 - sl_pct), 2))
                tgt_price = float(cand.get("target_price") or round(entry_p * (1.0 + tgt_pct), 2))

            # Equal-sized allocation strictly capped inside wallet budget.
            # Skip when remaining cash cannot fund a full position (never open 1-share dust trades).
            cap_alloc = min(float(cfg["capital_per_trade"]), wallet_budget)
            if isolated_wallets:
                avail_wallet = max(0.0, wallet_budget - strat_open_cap.get(strat, 0.0))
                if avail_wallet < cap_alloc or cap_alloc < entry_p:
                    skipped_cap += 1
                    continue
            else:
                total_used = sum(strat_open_cap.values())
                avail_wallet = max(0.0, wallet_budget - total_used)
                if avail_wallet < cap_alloc or cap_alloc < entry_p:
                    skipped_cap += 1
                    continue

            qty = int(cap_alloc // entry_p)
            if qty < 1:
                skipped_cap += 1
                continue
            actual_cap = round(qty * entry_p, 2)
            hist_df = intraday_frames.get(normalize_ticker(tkr)) if is_intraday else uni_frames.get(normalize_ticker(tkr))
            cost_info = estimate_nse_roundtrip_cost(
                actual_cap,
                mode=("intraday" if is_intraday else "delivery"),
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
                "style": "intraday" if is_intraday else "swing",
                "zerodha_cost_pct": cost_info["total_cost_pct"],
                "zerodha_cost_inr": cost_info["total_cost_inr"],
                "zerodha_breakdown": cost_info["breakdown"],
                "nse_statutory_cost_pct": cost_info["statutory_cost_pct"],
                "effective_cost_pct": slippage,
                "adv_20d_cr": cost_info.get("adv_20d_cr"),
                "liquidity_flag": cost_info.get("liquidity_flag"),
            }

            hold_target = (
                1
                if is_intraday
                else (
                    int(cand["hold_days_target"])
                    if cand.get("hold_days_target") is not None
                    else (custom_map[strat]["hold_days"] if strat in custom_map else int(cfg["hold_days"]))
                )
            )
            strat_label = all_labels.get(strat, strat)
            paper_id: Optional[int] = None
            if cfg["mirror_to_paper_trades"]:
                setup_sig = (cand.get("setup_details") or {}).get("signal_type")
                sig_name = str(setup_sig or _STRATEGY_SIGNAL_MAP.get((strat, cand["direction"]), strat_label))
                conf_up = str(cand.get("confidence") or "MEDIUM").upper()
                succ_prob = float(cand.get("success_probability") or 0)
                is_strong = conf_up == "HIGH" or succ_prob >= 65
                paper_sig = (
                    ("STRONG BUY" if is_strong else "BUY")
                    if cand["direction"] == "LONG"
                    else ("STRONG SELL" if is_strong else "SELL")
                )
                try:
                    paper_id = add_paper_trade(
                        {
                            "ticker": tkr,
                            "source": "forward_test",
                            "strategy": f"Forward: {strat_label}",
                            "direction": cand["direction"],
                            "signal": paper_sig,
                            "confidence": conf_up,
                            "success_probability": cand.get("success_probability"),
                            "triggered_signals": [{"type": sig_name, "direction": "BULLISH" if cand["direction"] == "LONG" else "BEARISH"}],
                            "entry_price": entry_p,
                            "quantity": qty,
                            "capital_inr": actual_cap,
                            "current_price": entry_p,
                            "stop_loss": sl_price,
                            "target_1": tgt_price,
                            "notes": f"Auto-Paper Forward ({strat}, hold={hold_target}d, SL=₹{sl_price}, Tgt=₹{tgt_price})",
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
                        hold_target,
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

            # Respect 3-lock safety gate for optional live broker routing (only LONG cash buys)
            live_routed = None
            if cand["direction"] == "LONG":
                live_routed = maybe_place_locked_live_buy(
                    strategy=strat,
                    ticker=tkr,
                    quantity=qty,
                    limit_price=entry_p,
                    order_notional_inr=actual_cap,
                    is_intraday=is_intraday,
                )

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
                    "style": "intraday" if is_intraday else "swing",
                    "zerodha_cost_inr": cost_info["total_cost_inr"],
                    "live_routed": live_routed,
                }
            )
            active_pairs.add((strat, tkr))
            seen_keys.add((strat, tkr, sig_date))
            strat_open_counts[strat] = strat_open_counts.get(strat, 0) + 1
            strat_open_cap[strat] = strat_open_cap.get(strat, 0.0) + actual_cap
            global_slots_left -= 1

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
            "skipped_short_delivery": skipped_short_delivery,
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
        {
            "status": "closed",
            "exit_price": exit_price,
            "exit_reason": "MANUAL",
            "net_pnl_pct": round(net_pct, 2),
            "trading_days_held": tr.get("trading_days_held") or 1,
        },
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
    alpha_vs_nifty_pct: Optional[float] = None,
    normalized_return_pct: float = 0.0,
) -> dict[str, Any]:
    """Check whether a strategy meets ALL 4 promotion guardrails (30+ trades, beats Nifty, small DD, positive edge)."""
    beats_nifty = (
        alpha_vs_nifty_pct > 0.0 if alpha_vs_nifty_pct is not None else normalized_return_pct > 0.0
    )
    checks = {
        "min_trades_30": closed_trades >= QUALIFICATION_MIN_CLOSED_TRADES,
        "beats_nifty": beats_nifty,
        "max_dd_ok": closed_trades > 0 and max_drawdown_pct <= QUALIFICATION_MAX_DRAWDOWN_PCT,
        "profit_factor_ok": closed_trades > 0 and profit_factor >= QUALIFICATION_MIN_PROFIT_FACTOR,
        "win_rate_ok": closed_trades > 0 and win_rate >= QUALIFICATION_MIN_WIN_RATE_PCT,
    }
    qualified = all(checks.values())
    progress_pct = min(100, round(closed_trades / QUALIFICATION_MIN_CLOSED_TRADES * 100))
    if qualified:
        alpha_txt = f", α {alpha_vs_nifty_pct:+.2f}%" if alpha_vs_nifty_pct is not None else ""
        reason = f"Live eligible ({closed_trades} trades, PF {profit_factor:.2f}, DD {max_drawdown_pct:.1f}%{alpha_txt})"
    elif closed_trades < QUALIFICATION_MIN_CLOSED_TRADES:
        reason = f"Needs {QUALIFICATION_MIN_CLOSED_TRADES - closed_trades} more closed trades ({closed_trades}/{QUALIFICATION_MIN_CLOSED_TRADES})"
    else:
        failed = []
        if not checks["beats_nifty"]:
            failed.append("trails NIFTY 50")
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


def arm_strategy_for_live(
    strategy: str,
    *,
    armed: bool = True,
    broker: str = "DHAN",
    hard_cap_inr: float = 10000.0,
    sandbox_only: bool = True,
) -> dict[str, Any]:
    """Lock 2: Arm/disarm a strategy for live orders ONLY after passing Lock 1 (qualification gate)."""
    sid = str(strategy or "").strip().lower()
    brk = "KITE" if str(broker or "DHAN").strip().upper() == "KITE" else "DHAN"
    cap = max(1000.0, min(DEFAULT_WALLET_CAPITAL_INR * 4.0, float(hard_cap_inr or 10000.0)))

    if armed:
        st = get_forward_test_status(limit=20)
        entry = (st.get("scorecard") or {}).get(sid)
        if not entry or not entry.get("qualified_for_live"):
            why = entry.get("qualification_reason") if entry else "Unknown strategy"
            raise ValueError(f"Lock 1 blocked live promotion for '{sid}': {why}")

    safety = get_live_safety_state()
    armed_map = dict(safety.get("armed_strategies") or {})
    if armed:
        armed_map[sid] = {
            "armed": True,
            "broker": brk,
            "hard_cap_inr": round(cap, 2),
            "sandbox_only": bool(sandbox_only),
            "armed_at_ist": datetime.now(timezone.utc).astimezone(IST).strftime("%Y-%m-%d %H:%M IST"),
        }
    else:
        armed_map.pop(sid, None)
    safety["armed_strategies"] = armed_map
    return _save_live_safety_state(safety)


def set_master_live_lock(
    *,
    master_live_unlocked: Optional[bool] = None,
    sandbox_only: Optional[bool] = None,
    hard_global_cap_inr: Optional[float] = None,
) -> dict[str, Any]:
    """Lock 3: Control global live execution switch, sandbox flag, and global hard ₹ cap."""
    safety = get_live_safety_state()
    if master_live_unlocked is not None:
        safety["master_live_unlocked"] = bool(master_live_unlocked)
    if sandbox_only is not None:
        safety["sandbox_only"] = bool(sandbox_only)
    if hard_global_cap_inr is not None:
        safety["hard_global_cap_inr"] = max(1000.0, min(5000000.0, float(hard_global_cap_inr)))
    return _save_live_safety_state(safety)


def engage_kill_switch(engaged: bool = True) -> dict[str, Any]:
    """Emergency safety brake freezing Lock 3 and locking live auto-buy immediately."""
    safety = get_live_safety_state()
    safety["kill_switch_engaged"] = bool(engaged)
    if engaged:
        safety["master_live_unlocked"] = False
    return _save_live_safety_state(safety)


def evaluate_live_execution_guardrails(strategy: str, order_notional_inr: float) -> tuple[bool, str, dict[str, Any]]:
    """Enforce ALL 3 locks + hard ₹ caps before placing any real broker BUY order."""
    safety = get_live_safety_state()
    if safety.get("kill_switch_engaged"):
        return False, "kill_switch_engaged", {}
    if not safety.get("master_live_unlocked"):
        return False, "lock3_master_locked", {}

    armed_cfg = (safety.get("armed_strategies") or {}).get(strategy)
    if not isinstance(armed_cfg, dict) or not armed_cfg.get("armed"):
        return False, "lock2_not_armed", {}

    # Verify Lock 1 dynamically in case performance degraded since arming
    st = get_forward_test_status(limit=20)
    sc = (st.get("scorecard") or {}).get(strategy)
    if not sc or not sc.get("qualified_for_live"):
        return False, "lock1_disqualified", {}

    # Hard ₹ cap checks (both per-strategy cap and global cap)
    with get_db() as conn:
        open_strat_inr = float(
            conn.execute(
                "SELECT COALESCE(SUM(capital_allocated), 0) FROM forward_test_trades WHERE status = 'open' AND strategy = ?",
                (strategy,),
            ).fetchone()[0]
            or 0.0
        )
        open_total_inr = float(
            conn.execute(
                "SELECT COALESCE(SUM(capital_allocated), 0) FROM forward_test_trades WHERE status = 'open'",
            ).fetchone()[0]
            or 0.0
        )
    strat_cap = float(armed_cfg.get("hard_cap_inr") or 10000.0)
    glob_cap = float(safety.get("hard_global_cap_inr") or DEFAULT_WALLET_CAPITAL_INR)
    if open_strat_inr + order_notional_inr > strat_cap + 1.0:
        return False, "strategy_hard_cap_exceeded", armed_cfg
    if open_total_inr + order_notional_inr > glob_cap + 1.0:
        return False, "global_hard_cap_exceeded", armed_cfg

    is_sandbox = bool(safety.get("sandbox_only", True) or armed_cfg.get("sandbox_only", True))
    return True, ("sandbox" if is_sandbox else "live"), armed_cfg


def maybe_place_locked_live_buy(
    *,
    strategy: str,
    ticker: str,
    quantity: int,
    limit_price: float,
    order_notional_inr: float,
    is_intraday: bool,
) -> Optional[dict[str, Any]]:
    """Place a live/sandbox broker order ONLY when Lock 1 + Lock 2 + Lock 3 + ₹ Cap all clear."""
    allowed, mode, armed_cfg = evaluate_live_execution_guardrails(strategy, order_notional_inr)
    if not allowed:
        return None
    if mode == "sandbox":
        return {"status": "SANDBOX_SIMULATED", "broker": armed_cfg.get("broker", "DHAN"), "qty": quantity, "price": limit_price}

    brk = str(armed_cfg.get("broker") or "DHAN").upper()
    try:
        if brk == "KITE":
            from backend.brokers._loop import run_sync
            from backend.brokers.kite import get_kite_client

            res = run_sync(
                get_kite_client().place_order(
                    tradingsymbol=ticker,
                    exchange="NSE",
                    transaction_type="BUY",
                    quantity=quantity,
                    price=limit_price,
                    order_type="LIMIT",
                    product="MIS" if is_intraday else "CNC",
                    validity="DAY",
                    tag=f"AQFT_{strategy[:10]}",
                )
            )
            return {"status": "LIVE_PLACED", "broker": "KITE", "order_id": res.get("order_id")}
        from backend.brokers._loop import run_sync
        from backend.brokers.dhan import get_dhan_client
        from backend.brokers.dhan_instruments import resolve_instrument

        inst = resolve_instrument(ticker)
        if not inst:
            return {"status": "SKIPPED_NO_INSTRUMENT", "broker": "DHAN"}
        res = run_sync(
            get_dhan_client().place_order(
                symbol=ticker,
                security_id=inst.security_id,
                exchange_segment=inst.exchange_segment,
                transaction_type="BUY",
                quantity=quantity,
                price=limit_price,
                order_type="LIMIT",
                product_type="INTRADAY" if is_intraday else "CNC",
                validity="DAY",
            )
        )
        oid = res.get("orderId") or (res.get("data") or {}).get("orderId")
        return {"status": "LIVE_PLACED", "broker": "DHAN", "order_id": oid}
    except Exception as exc:
        return {"status": "LIVE_ERROR", "broker": brk, "error": str(exc)[:120]}


def _compute_nifty_benchmark_return(all_rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute NIFTY 50 Buy & Hold return & daily series over active date span from cache."""
    from backend.market_cache import get_cached_history_only

    dates = sorted(str(r.get("signal_date") or "")[:10] for r in all_rows if r.get("signal_date"))
    if not dates:
        return {"symbol": "NIFTY 50", "benchmark_return_pct": None, "start_date": None, "end_date": None, "curve": {}}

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
            curve = {
                idx_dates[i]: round(DEFAULT_WALLET_CAPITAL_INR * float(closes[i]) / c0, 2)
                for i in range(start_idx, len(closes))
                if float(closes[i]) > 0
            }
            return {
                "symbol": label,
                "benchmark_return_pct": ret,
                "start_date": idx_dates[start_idx],
                "end_date": idx_dates[-1],
                "curve": curve,
            }
    return {"symbol": "NIFTY 50", "benchmark_return_pct": None, "start_date": start_date, "end_date": None, "curve": {}}


def _build_race_series(
    all_rows: list[dict[str, Any]],
    strategy_keys: list[str],
    wallet_cap: float,
    bench_curve: dict[str, float],
) -> dict[str, Any]:
    """Build synchronized ₹25k cumulative equity curves for active strategies + NIFTY 50."""
    date_set = set(bench_curve.keys())
    closed_by_strat_date: dict[str, dict[str, float]] = {}
    for r in all_rows:
        if r.get("status") != "closed":
            continue
        dt = str(r.get("exit_date") or r.get("signal_date") or "")[:10]
        if not dt:
            continue
        date_set.add(dt)
        st_k = str(r["strategy"])
        bucket = closed_by_strat_date.setdefault(st_k, {})
        bucket[dt] = bucket.get(dt, 0.0) + float(r.get("net_pnl_inr") or 0.0)

    dates = sorted(date_set)
    if not dates:
        return {"dates": [], "series": {}}

    series: dict[str, list[float]] = {}
    if bench_curve:
        last_b = wallet_cap
        b_pts: list[float] = []
        for d in dates:
            if d in bench_curve:
                last_b = bench_curve[d]
            b_pts.append(round(last_b, 2))
        series["NIFTY_50"] = b_pts

    for sk in strategy_keys:
        if sk not in closed_by_strat_date and not any(r.get("strategy") == sk for r in all_rows):
            continue
        deltas = closed_by_strat_date.get(sk, {})
        val = wallet_cap
        pts: list[float] = []
        for d in dates:
            val += deltas.get(d, 0.0)
            pts.append(round(val, 2))
        series[sk] = pts
    return {"dates": dates, "series": series}


def get_forward_test_status(limit: int = 100) -> dict[str, Any]:
    """Return full forward-testing config, 18+ strategies scorecard, race curves, 3-lock safety, and ledger."""
    ensure_db()
    cfg = get_forward_test_config()
    custom_map, all_labels = _all_known_strategies()
    safety = get_live_safety_state()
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
            for r in conn.execute("SELECT * FROM forward_test_trades ORDER BY id DESC LIMIT 800").fetchall()
        ]

    for r in all_rows:
        if r.get("setup_details"):
            try:
                r["setup_details"] = json.loads(r["setup_details"])
            except Exception:
                pass

    wallet_cap = float(cfg.get("wallet_capital_inr") or DEFAULT_WALLET_CAPITAL_INR)
    benchmark = _compute_nifty_benchmark_return(all_rows)
    bench_curve = benchmark.pop("curve", {})
    benchmark["sleeve_capital_inr"] = round(wallet_cap, 2)
    bench_ret = benchmark.get("benchmark_return_pct")

    all_strategy_keys = list(VALID_STRATEGIES) + list(custom_map.keys())
    by_strategy: dict[str, dict[str, Any]] = {}
    for strat in all_strategy_keys:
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
        zerodha_charges_inr = round(
            sum(
                float((r.get("setup_details") or {}).get("zerodha_cost_inr") or 0.0)
                if isinstance(r.get("setup_details"), dict)
                else 0.0
                for r in s_rows
            ),
            2,
        )

        win_sum = sum(float(r.get("net_pnl_inr") or 0) for r in wins)
        loss_sum = abs(sum(float(r.get("net_pnl_inr") or 0) for r in losses))
        profit_factor = round(win_sum / loss_sum, 2) if loss_sum > 0 else (round(win_sum, 2) if win_sum > 0 else 0.0)
        max_dd_pct = _compute_max_drawdown_pct(closed_rows)
        normalized_ret_pct = round(((total_net_inr + unrealized_inr) / wallet_cap) * 100.0, 2) if wallet_cap > 0 else 0.0
        alpha_vs_nifty = round(normalized_ret_pct - float(bench_ret), 2) if bench_ret is not None else None
        qual = _evaluate_strategy_qualification(
            closed_trades=closed_n,
            win_rate=win_rate,
            profit_factor=profit_factor,
            max_drawdown_pct=max_dd_pct,
            alpha_vs_nifty_pct=alpha_vs_nifty,
            normalized_return_pct=normalized_ret_pct,
        )

        exits = {
            reason: sum(1 for r in closed_rows if r.get("exit_reason") == reason)
            for reason in ("TARGET", "SL", "TIME_EXIT", "EOD_EXIT", "MANUAL")
        }
        style = "intraday" if (strat in INTRADAY_STRATEGIES or (strat in custom_map and custom_map[strat].get("style") == "intraday")) else "swing"
        armed_info = (safety.get("armed_strategies") or {}).get(strat) or {}
        by_strategy[strat] = {
            "strategy": strat,
            "label": all_labels.get(strat, strat),
            "style": style,
            "is_custom": strat in custom_map,
            "wallet_start_inr": round(wallet_cap, 2),
            "wallet_value_inr": round(wallet_cap + total_net_inr + unrealized_inr, 2),
            "zerodha_charges_inr": zerodha_charges_inr,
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
            "live_armed": bool(armed_info.get("armed")),
            "live_hard_cap_inr": armed_info.get("hard_cap_inr"),
            "live_broker": armed_info.get("broker"),
            "exits": exits,
            **qual,
        }

    open_total = sum(1 for r in all_rows if r["status"] == "open")
    closed_all = [r for r in all_rows if r["status"] == "closed"]
    overall_wins = sum(1 for r in closed_all if float(r.get("net_pnl_pct") or 0) > 0)
    realized_total_inr = round(sum(float(r.get("net_pnl_inr") or 0) for r in closed_all), 2)
    unrealized_total_inr = round(sum(float(r.get("net_pnl_inr") or 0) for r in all_rows if r["status"] == "open"), 2)
    active_wallet_count = max(1, sum(1 for sk in all_strategy_keys if any(r.get("strategy") == sk for r in all_rows)))
    overall_norm_ret = round(((realized_total_inr + unrealized_total_inr) / (wallet_cap * active_wallet_count)) * 100.0, 2) if wallet_cap > 0 else 0.0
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
        "beating_nifty_count": sum(1 for v in by_strategy.values() if (v.get("alpha_vs_nifty_pct") or 0) > 0 and v.get("total_trades", 0) > 0),
        "total_strategies_count": len(all_strategy_keys),
        "max_drawdown_pct": _compute_max_drawdown_pct(closed_all),
    }

    race_series = _build_race_series(all_rows, all_strategy_keys, wallet_cap, bench_curve)
    return {
        "config": cfg,
        "runtime": runtime,
        "safety": safety,
        "benchmark": benchmark,
        "overall": overall,
        "scorecard": by_strategy,
        "race_series": race_series,
        "trades": all_rows[:limit],
    }


def _needs_ml_bootstrap_cycle(cfg: dict[str, Any]) -> bool:
    """True when enabled AI/ML strategies haven't opened a single trade for the latest session yet."""
    strats = set(cfg.get("strategies") or [])
    ml_active = [s for s in AI_ML_STRATEGIES if s in strats]
    if not ml_active:
        return False
    try:
        with get_db() as conn:
            for sid in ml_active:
                cnt = conn.execute(
                    "SELECT COUNT(*) FROM forward_test_trades WHERE strategy = ?",
                    (sid,),
                ).fetchone()[0]
                if cnt == 0:
                    return True
    except Exception:
        return False
    return False


def _forward_loop() -> None:
    while not _STOP_EVENT.is_set():
        market_open = False
        try:
            now_ist = datetime.now(timezone.utc).astimezone(IST)
            cfg = get_forward_test_config()
            if cfg.get("enabled") and not get_live_safety_state().get("kill_switch_engaged"):
                t_now = now_ist.time()
                from datetime import time as dtime

                market_open = is_trading_day(now_ist.date()) and dtime(9, 15, 0) <= t_now <= dtime(15, 35, 0)
                if market_open or _needs_ml_bootstrap_cycle(cfg):
                    run_forward_test_cycle(force_refresh=False)
                else:
                    update_open_forward_trades_mtm()
        except Exception:
            pass
        _WAKE_EVENT.wait(timeout=(60.0 if market_open else 180.0))
        _WAKE_EVENT.clear()


def is_forward_loop_alive() -> bool:
    return bool(_WORKER_THREAD is not None and _WORKER_THREAD.is_alive())


def start_forward_tester_loop() -> None:
    global _WORKER_THREAD
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return
    with _LOOP_LOCK:
        if _WORKER_THREAD is not None and _WORKER_THREAD.is_alive():
            return
        _STOP_EVENT.clear()
        _WAKE_EVENT.clear()
        _WORKER_THREAD = threading.Thread(target=_forward_loop, name="forward-tester-loop", daemon=True)
        _WORKER_THREAD.start()


def stop_forward_tester_loop() -> None:
    global _WORKER_THREAD
    _STOP_EVENT.set()
    _WAKE_EVENT.set()
    with _LOOP_LOCK:
        th = _WORKER_THREAD
        _WORKER_THREAD = None
    if th is not None and th.is_alive():
        th.join(timeout=3.0)
