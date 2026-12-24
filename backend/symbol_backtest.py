"""Zero-look-ahead per-symbol historical signal accuracy auditor (`1Y / 2Y / 3Y / 5Y`).

Evaluates multiple independent strategies strictly bar-by-bar using only historical
OHLCV data `<= t` (`opens[:t+1]..closes[:t+1]`) so no future price, high, low, or
volume information ever leaks into past signals.
"""

from __future__ import annotations

import math
import os
import threading
import time
from bisect import bisect_left
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Any, Optional

import numpy as np
import orjson
import pandas as pd
import yfinance as yf

from backend.db import ensure_db, get_db
from backend.market_cache import get_history_meta
from backend.orderblocks import OB_RULES, compute_ob_distance_pct, score_ob_quality
from backend.simulation import _compute_index_signals
from backend.swing_ml import (
    _predict_hybrid_proba,
    compute_stock_features_vectorized,
    load_swing_ml_bundle,
)
from backend.swing_predictor import (
    _build_feature_matrix,
    _fit_logistic_l2,
    _rsi_series,
)
from tradingagents.utils.ticker import normalize_ticker

WINDOWS: list[tuple[str, str, int]] = [
    ("1y", "1 Year", 365),
    ("2y", "2 Years", 730),
    ("3y", "3 Years", 1095),
    ("5y", "5 Years", 1826),
]

HORIZONS = (5, 10, 20)
COOLDOWN_BARS = 10

STRATEGY_META: list[dict[str, str]] = [
    {
        "id": "composite",
        "name": "Composite Technical Engine",
        "short_name": "Composite Engine",
        "kind": "Rules + Trend + Volume + S/R",
        "description": "Multi-factor score combining gaps, 20-bar breakouts, volume spikes, 60D support/resistance, RSI(14) & 50/200 SMA.",
    },
    {
        "id": "logistic_v1",
        "name": "Swing Logistic v1 (Online)",
        "short_name": "Swing Logistic v1",
        "kind": "Expanding Online ML",
        "description": "Walk-forward L2 logistic regression + 40 nearest historical state analogs re-fit strictly on resolved past bars (<= t - H).",
    },
    {
        "id": "lgbm_v2",
        "name": "Hybrid LightGBM v2 (Purged OOS)",
        "short_name": "LightGBM v2 (OOS)",
        "kind": "Cross-Sectional ML",
        "description": "Cross-sectional LightGBM + Isotonic calibration evaluated strictly inside chronological purged walk-forward folds (>= valid_from_date).",
    },
    {
        "id": "order_block",
        "name": "Order Block + Trend Confluence",
        "short_name": "Order Block + Trend",
        "kind": "Price Action / SMC",
        "description": "Causal institutional Order Block (quality >= 70, untested/in-zone within 2.5%) aligned against extreme counter-trend traps.",
    },
    {
        "id": "support_rsi",
        "name": "Support / Resistance & RSI Turn",
        "short_name": "Support / RSI Turn",
        "kind": "Mean Reversion",
        "description": "Prior 60-day S/R zone touch paired with Wilder RSI(14) oversold/overbought reversal confirmation candle.",
    },
]

_AUDIT_CACHE_LOCK = threading.Lock()
_AUDIT_CACHE: dict[tuple[str, int, str], tuple[float, dict[str, Any]]] = {}
_UNIVERSE_AUDIT_CACHE: dict[tuple[str, int, str], tuple[float, dict[str, Any]]] = {}
_AUDIT_TTL_SEC = 900.0


def _effective_audit_ttl_sec() -> float:
    try:
        from backend.market_cache import is_nse_open

        return max(_AUDIT_TTL_SEC, 600.0 if is_nse_open() else 7200.0)
    except Exception:
        return max(_AUDIT_TTL_SEC, 3600.0)


def _clean_base_symbol(ticker: str) -> str:
    s = str(ticker or "").strip().upper()
    for sfx in (".NS", ".BO", "-EQ", "-BE"):
        if s.endswith(sfx):
            s = s[: -len(sfx)]
    return s


def _sanitize_df(df: pd.DataFrame | None) -> pd.DataFrame:
    if df is None or df.empty or "Close" not in df.columns:
        return pd.DataFrame()
    out = df.copy()
    if getattr(out.index, "tz", None) is not None:
        out.index = out.index.tz_localize(None)
    out.index = pd.to_datetime(out.index).normalize()
    out = out[~out.index.duplicated(keep="last")].sort_index()
    out = out.dropna(subset=["Close"])
    out = out[out["Close"] > 0]
    return out


def _load_extended_ohlcv(
    symbol: str,
    *,
    force_refresh: bool = False,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, list[str], str]:
    """Load up to ~7Y daily bars (2Y warmup + 5Y test window), preferring fresh Dhan/cached tail."""
    hist_5y, meta = get_history_meta(symbol, period="5y", interval="1d", force_refresh=force_refresh)
    df_5y = _sanitize_df(hist_5y)
    src = str((meta or {}).get("source") or "cache")

    # Fetch 7Y tail via yfinance so 200-DMA / analog warmups complete BEFORE the 5-year audit window.
    df_7y = pd.DataFrame()
    if df_5y.empty or len(df_5y) < 1450:
        try:
            raw_7y = yf.Ticker(symbol).history(period="7y", interval="1d")
            df_7y = _sanitize_df(raw_7y)
        except Exception:
            df_7y = pd.DataFrame()

    if not df_7y.empty and not df_5y.empty:
        # Splice: older 7Y tail strictly before df_5y start + authoritative df_5y (live Dhan / patched quotes)
        cutoff = df_5y.index[0]
        older = df_7y[df_7y.index < cutoff]
        combined = pd.concat([older, df_5y], axis=0)
        combined = combined[~combined.index.duplicated(keep="last")].sort_index()
        src = f"7y_yf+{src}"
    elif not df_5y.empty:
        combined = df_5y
    else:
        combined = df_7y
        src = "7y_yf"

    if combined.empty:
        empty = np.empty(0, dtype=np.float64)
        return empty, empty, empty, empty, empty, [], src

    c = combined["Close"].to_numpy(dtype=np.float64)
    o = combined["Open"].to_numpy(dtype=np.float64) if "Open" in combined.columns else c.copy()
    h = combined["High"].to_numpy(dtype=np.float64) if "High" in combined.columns else np.maximum(o, c)
    l = combined["Low"].to_numpy(dtype=np.float64) if "Low" in combined.columns else np.minimum(o, c)
    v = combined["Volume"].to_numpy(dtype=np.float64) if "Volume" in combined.columns else np.zeros_like(c)

    # Guard degenerate OHLC rows
    o = np.where(np.isfinite(o) & (o > 0), o, c)
    h = np.where(np.isfinite(h) & (h > 0), np.maximum(h, np.maximum(o, c)), np.maximum(o, c))
    l = np.where(np.isfinite(l) & (l > 0), np.minimum(l, np.minimum(o, c)), np.minimum(o, c))
    v = np.where(np.isfinite(v) & (v >= 0), v, 0.0)
    dates = [idx.strftime("%Y-%m-%d") for idx in combined.index]
    return o, h, l, c, v, dates, src


def _apply_trade_cooldown(
    signals_by_idx: dict[int, dict[str, Any]],
    *,
    mode: str,
    cooldown_bars: int = COOLDOWN_BARS,
) -> list[dict[str, Any]]:
    """Filter chronological triggers into either non-overlapping trades or all signal bars."""
    ordered = [signals_by_idx[i] for i in sorted(signals_by_idx.keys())]
    if mode == "all_bars":
        return ordered

    kept: list[dict[str, Any]] = []
    last_idx: Optional[int] = None
    last_dir: Optional[str] = None
    for row in ordered:
        idx = int(row["bar_idx"])
        sig = str(row["signal"])
        if last_idx is not None:
            gap = idx - last_idx
            # Same-direction repeat suppressed during cooldown window
            if sig == last_dir and gap < cooldown_bars:
                continue
            # Immediate back-to-back opposite whipsaw suppressed inside 3 bars
            if sig != last_dir and gap < 3:
                continue
        kept.append(row)
        last_idx = idx
        last_dir = sig
    return kept


def _compute_window_metrics(
    trades: list[dict[str, Any]],
    *,
    horizon: int,
    eval_start_idx: int,
    latest_idx: int,
    dates: list[str],
    available: bool = True,
    coverage_status: str = "FULL",
    coverage_note: Optional[str] = None,
) -> dict[str, Any]:
    """Compute Win Rate, Avg/Median Return, Profit Factor & BUY/SELL splits for one lookback window."""
    if not available:
        return {
            "available": False,
            "coverage_status": coverage_status,
            "coverage_note": coverage_note,
            "window_from": dates[eval_start_idx] if dates and eval_start_idx < len(dates) else None,
            "window_to": dates[latest_idx] if dates and latest_idx < len(dates) else None,
            "signals": 0,
            "wins": 0,
            "losses": 0,
            "win_rate_pct": None,
            "avg_return_pct": None,
            "median_return_pct": None,
            "best_pct": None,
            "worst_pct": None,
            "profit_factor": None,
            "buy_signals": 0,
            "buy_wins": 0,
            "buy_win_rate_pct": None,
            "sell_signals": 0,
            "sell_wins": 0,
            "sell_win_rate_pct": None,
            "pnl_per_share_inr": 0.0,
            "buy_pnl_per_share_inr": 0.0,
        }

    ret_key = f"dir_ret_{horizon}d_pct"
    in_win = [
        t
        for t in trades
        if t["bar_idx"] >= eval_start_idx
        and t["bar_idx"] < latest_idx
        and t.get(ret_key) is not None
    ]

    if not in_win:
        return {
            "available": True,
            "coverage_status": coverage_status,
            "coverage_note": coverage_note,
            "window_from": dates[eval_start_idx] if dates and eval_start_idx < len(dates) else None,
            "window_to": dates[latest_idx] if dates and latest_idx < len(dates) else None,
            "signals": 0,
            "wins": 0,
            "losses": 0,
            "win_rate_pct": None,
            "avg_return_pct": None,
            "median_return_pct": None,
            "best_pct": None,
            "worst_pct": None,
            "profit_factor": None,
            "buy_signals": 0,
            "buy_wins": 0,
            "buy_win_rate_pct": None,
            "sell_signals": 0,
            "sell_wins": 0,
            "sell_win_rate_pct": None,
            "pnl_per_share_inr": 0.0,
            "buy_pnl_per_share_inr": 0.0,
        }

    rets = np.asarray([float(t[ret_key]) for t in in_win], dtype=np.float64)
    wins_mask = rets > 0.0
    n_sig = int(len(rets))
    n_wins = int(np.sum(wins_mask))
    n_losses = n_sig - n_wins

    gross_win = float(np.sum(rets[rets > 0.0]))
    gross_loss = float(np.abs(np.sum(rets[rets < 0.0])))
    if gross_loss > 1e-6:
        pf = round(gross_win / gross_loss, 2)
    elif gross_win > 0:
        pf = 9.99
    else:
        pf = 0.0

    buys = [float(t[ret_key]) for t in in_win if t["signal"] == "BUY"]
    sells = [float(t[ret_key]) for t in in_win if t["signal"] == "SELL"]
    buy_wins = sum(1 for r in buys if r > 0.0)
    sell_wins = sum(1 for r in sells if r > 0.0)
    pnl_per_share = round(
        float(sum((float(t[ret_key]) / 100.0) * float(t["entry_price"]) for t in in_win)),
        2,
    )
    buy_pnl_per_share = round(
        float(sum((float(t[ret_key]) / 100.0) * float(t["entry_price"]) for t in in_win if t["signal"] == "BUY")),
        2,
    )

    return {
        "available": True,
        "coverage_status": coverage_status,
        "coverage_note": coverage_note,
        "window_from": dates[eval_start_idx] if eval_start_idx < len(dates) else None,
        "window_to": dates[latest_idx] if latest_idx < len(dates) else None,
        "signals": n_sig,
        "wins": n_wins,
        "losses": n_losses,
        "win_rate_pct": round(n_wins / n_sig * 100.0, 1),
        "avg_return_pct": round(float(np.mean(rets)), 2),
        "median_return_pct": round(float(np.median(rets)), 2),
        "best_pct": round(float(np.max(rets)), 2),
        "worst_pct": round(float(np.min(rets)), 2),
        "profit_factor": pf,
        "pnl_per_share_inr": pnl_per_share,
        "buy_pnl_per_share_inr": buy_pnl_per_share,
        "buy_signals": len(buys),
        "buy_wins": buy_wins,
        "buy_win_rate_pct": round(buy_wins / len(buys) * 100.0, 1) if buys else None,
        "sell_signals": len(sells),
        "sell_wins": sell_wins,
        "sell_win_rate_pct": round(sell_wins / len(sells) * 100.0, 1) if sells else None,
    }


def _evaluate_composite(
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    volumes: np.ndarray,
    start_idx: int,
) -> dict[int, dict[str, Any]]:
    """Strictly causal vectorized Composite Signal Engine matching `simulation._compute_index_signals`."""
    from backend.recommender import DEFAULT_WEIGHTS

    n = len(closes)
    eff_start = max(60, start_idx)
    if n <= eff_start:
        return {}

    idx = np.arange(eff_start, n)
    c_t = closes[idx]
    o_t = opens[idx]
    prev_c = closes[idx - 1]
    v_t = volumes[idx]

    # Rolling strictly-prior 20-bar volume mean & 20-bar H/L
    v_win20 = np.lib.stride_tricks.sliding_window_view(volumes[:-1], 20)
    avg_vol20 = np.mean(v_win20, axis=1)[idx - 20]
    vol_ratio = np.where((avg_vol20 > 0) & (v_t > 0), v_t / np.maximum(avg_vol20, 1e-9), 0.0)

    h_win20 = np.max(np.lib.stride_tricks.sliding_window_view(highs[:-1], 20), axis=1)[idx - 20]
    l_win20 = np.min(np.lib.stride_tricks.sliding_window_view(lows[:-1], 20), axis=1)[idx - 20]

    # Rolling strictly-prior 60-bar H/L
    h_win60 = np.max(np.lib.stride_tricks.sliding_window_view(highs[:-1], 60), axis=1)[idx - 60]
    l_win60 = np.min(np.lib.stride_tricks.sliding_window_view(lows[:-1], 60), axis=1)[idx - 60]

    # Wilder RSI(14) & 50/200 SMA
    rsi = _rsi_series(closes, 14)[idx]
    c_cs = np.concatenate(([0.0], np.cumsum(closes)))
    sma50 = (c_cs[idx + 1] - c_cs[idx - 49]) / 50.0
    sma200_valid = idx >= 199
    lo200 = np.maximum(0, idx - 199)
    sma200 = (c_cs[idx + 1] - c_cs[lo200]) / np.maximum(1, idx - lo200 + 1)

    gap_pct = (o_t - prev_c) / np.maximum(prev_c, 1e-9) * 100.0
    pct_chg = (c_t - prev_c) / np.maximum(prev_c, 1e-9) * 100.0

    w_gap_up_h = float(DEFAULT_WEIGHTS["gap_up_filled"])
    w_gap_up_f = float(DEFAULT_WEIGHTS["gap_up_open"])
    w_gap_dn_f = float(DEFAULT_WEIGHTS["gap_down_filled"])
    w_gap_dn_o = float(DEFAULT_WEIGHTS["gap_down_open"])
    w_brk_v = float(DEFAULT_WEIGHTS["breakout_vol_confirmed"])
    w_brk_w = float(DEFAULT_WEIGHTS["breakout_weak"])
    w_brkd = float(DEFAULT_WEIGHTS["breakdown_support"])
    w_vb = float(DEFAULT_WEIGHTS["volume_bullish"])
    w_vr = float(DEFAULT_WEIGHTS["volume_bearish"])
    w_ns = float(DEFAULT_WEIGHTS["near_support"])
    w_nr = float(DEFAULT_WEIGHTS["near_resistance"])
    w_ro = float(DEFAULT_WEIGHTS["rsi_oversold"])
    w_rb = float(DEFAULT_WEIGHTS["rsi_overbought"])

    scores = np.zeros(len(idx), dtype=np.float64)

    # Gap component
    gap_up = gap_pct >= 2.0
    gap_dn = gap_pct <= -2.0
    scores += np.where(gap_up, np.where(c_t <= prev_c, w_gap_up_f, w_gap_up_h), 0.0)
    scores += np.where(gap_dn, np.where(c_t >= prev_c, w_gap_dn_f, w_gap_dn_o), 0.0)

    # 20-bar Breakout / Breakdown component
    brk_up = (h_win20 > 0) & (c_t > h_win20)
    brk_dn = (~brk_up) & (l_win20 > 0) & (c_t < l_win20)
    scores += np.where(brk_up, np.where(vol_ratio >= 1.5, w_brk_v, w_brk_w), 0.0)
    scores += np.where(brk_dn, w_brkd, 0.0)

    # Volume Spike component
    vol_spk = (avg_vol20 > 0) & (v_t > 0) & (vol_ratio >= 2.0)
    scores += np.where(vol_spk & (pct_chg > 0.5) & (c_t >= o_t), w_vb, 0.0)
    scores += np.where(vol_spk & (pct_chg < -0.5) & (c_t <= o_t), w_vr, 0.0)

    # 60D S/R proximity
    dist_sup = (c_t - l_win60) / np.maximum(c_t, 1e-9) * 100.0
    dist_res = (h_win60 - c_t) / np.maximum(c_t, 1e-9) * 100.0
    near_sup = (dist_sup >= 0.0) & (dist_sup < 2.0)
    near_res = (~near_sup) & (dist_res >= 0.0) & (dist_res < 2.0)
    scores += np.where(near_sup, w_ns, 0.0)
    scores += np.where(near_res, w_nr, 0.0)

    # RSI(14)
    rsi_os = rsi < 30.0
    rsi_ob = rsi > 70.0
    scores += np.where(rsi_os, w_ro, 0.0)
    scores += np.where(rsi_ob, w_rb, 0.0)

    # 50/200 SMA trend (strictly once len(c_slice) >= 200 i.e. idx >= 199)
    up_tr = sma200_valid & (c_t > sma50) & (sma50 > sma200)
    dn_tr = sma200_valid & (c_t < sma50) & (sma50 < sma200)
    scores += np.where(up_tr, 1.0, 0.0)
    scores -= np.where(dn_tr, 1.0, 0.0)

    out: dict[int, dict[str, Any]] = {}
    hits = np.where((scores >= 2.0) | (scores <= -2.0))[0]
    for k in hits:
        t = int(idx[k])
        sc = float(scores[k])
        sig = "BUY" if sc >= 2.0 else "SELL"
        reasons: list[str] = []
        if brk_up[k]:
            reasons.append("20D Breakout")
        elif brk_dn[k]:
            reasons.append("20D Breakdown")
        if vol_spk[k] and pct_chg[k] > 0.5 and c_t[k] >= o_t[k]:
            reasons.append(f"Vol {vol_ratio[k]:.1f}x")
        elif vol_spk[k] and pct_chg[k] < -0.5 and c_t[k] <= o_t[k]:
            reasons.append(f"Bear Vol {vol_ratio[k]:.1f}x")
        if near_sup[k]:
            reasons.append("Near 60D Sup")
        elif near_res[k]:
            reasons.append("Near 60D Res")
        if rsi_os[k]:
            reasons.append(f"RSI {rsi[k]:.0f}")
        elif rsi_ob[k]:
            reasons.append(f"RSI {rsi[k]:.0f}")
        if up_tr[k]:
            reasons.append("Above 50/200 SMA")
        elif dn_tr[k]:
            reasons.append("Below 50/200 SMA")
        if gap_up[k] or gap_dn[k]:
            reasons.append("Gap")
        top_r = ", ".join(reasons[:3])
        out[t] = {
            "bar_idx": t,
            "signal": sig,
            "confidence_pct": round(min(92.0, 50.0 + abs(sc) * 7.5), 1),
            "detail": f"Score {sc:+.1f}" + (f" · {top_r}" if top_r else ""),
        }
    return out


def _evaluate_logistic_v1(
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    volumes: np.ndarray,
    start_idx: int,
    horizon: int,
    *,
    refit_step: int = 5,
) -> dict[int, dict[str, Any]]:
    """Strictly causal expanding-window L2 logistic + analog predictor up to `t - horizon`."""
    n = len(closes)
    eff_start = max(110 + horizon, start_idx)
    if n <= eff_start or n < 120 + horizon:
        return {}

    X = _build_feature_matrix(highs, lows, closes, volumes)
    Xb = np.hstack([np.ones((n, 1), dtype=np.float64), X])
    fut_rets_all = (closes[horizon:] / np.maximum(closes[:-horizon], 1e-9) - 1.0) * 100.0
    fut_up_all = (fut_rets_all > 0.0).astype(np.float64)

    # Batched strictly causal L2 logistic weights fit every `refit_step` bars using only rows `<= t - horizon`
    probs_lr = np.full(n, 0.5, dtype=np.float64)
    step = max(1, int(refit_step))
    block_starts = list(range(eff_start, n - 1, step)) if eff_start < n - 1 else []
    for b0 in block_starts:
        b1 = min(n - 1, b0 + step)
        train_end = b0 - horizon
        if train_end <= 84:
            continue
        w = _fit_logistic_l2(X[50 : train_end + 1], fut_up_all[50 : train_end + 1], l2=8.0)
        z = np.clip(Xb[b0:b1] @ w, -2.5, 2.5)
        probs_lr[b0:b1] = 1.0 / (1.0 + np.exp(-z))

    # Always fit latest bar (Today) with exact latest resolved window `<= (n - 1) - horizon`
    last_train_end = (n - 1) - horizon
    if last_train_end > 84:
        w_last = _fit_logistic_l2(X[50 : last_train_end + 1], fut_up_all[50 : last_train_end + 1], l2=8.0)
        z_last = float(np.clip(Xb[n - 1] @ w_last, -2.5, 2.5))
        probs_lr[n - 1] = 1.0 / (1.0 + math.exp(-z_last))

    # Vectorized strictly-causal 40-nearest historical state analogs in one C-level pass
    t_rows = np.arange(eff_start, n)
    s0 = 50
    max_col = (n - 1) - horizon
    if max_col < s0 + 40:
        return {}
    X_cand = X[s0 : max_col + 1]
    X_eval = X[t_rows]
    sq_c = np.sum(X_cand * X_cand, axis=1)
    sq_e = np.sum(X_eval * X_eval, axis=1)
    d2_mat = sq_e[:, None] + sq_c[None, :] - 2.0 * (X_eval @ X_cand.T)

    # Mask any column `s0 + j > t - horizon` to +inf so future bars are strictly unreachable
    j_abs = s0 + np.arange(X_cand.shape[0])[None, :]
    valid_mask = j_abs <= (t_rows[:, None] - horizon)
    d2_masked = np.where(valid_mask, np.maximum(0.0, d2_mat), np.inf)

    top_cols = np.argpartition(d2_masked, 39, axis=1)[:, :40]
    probs_analog = np.mean(fut_up_all[s0 + top_cols], axis=1)

    prob_up_arr = np.clip((0.55 * probs_lr[t_rows] + 0.45 * probs_analog) * 100.0, 16.0, 84.0)

    out: dict[int, dict[str, Any]] = {}
    hits = np.where((prob_up_arr >= 57.0) | (prob_up_arr <= 43.0))[0]
    for k in hits:
        t = int(t_rows[k])
        p_up = float(prob_up_arr[k])
        if p_up >= 57.0:
            sig, conf = "BUY", round(p_up, 1)
        else:
            sig, conf = "SELL", round(100.0 - p_up, 1)
        resolved_cnt = max(0, (t - horizon) - s0 + 1)
        out[t] = {
            "bar_idx": t,
            "signal": sig,
            "confidence_pct": conf,
            "detail": f"P(Up {horizon}D) {p_up:.1f}% · {resolved_cnt} resolved past bars",
        }
    return out


def _evaluate_lgbm_v2_oos(
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    volumes: np.ndarray,
    dates: list[str],
    start_idx: int,
    horizon: int,
) -> tuple[dict[int, dict[str, Any]], dict[str, Any]]:
    """Strictly chronological purged OOS evaluation using trained LightGBM v2 walk-forward folds."""
    bundle = load_swing_ml_bundle()
    if not bundle or not (bundle.get("wf_folds") or []):
        return {}, {
            "available": False,
            "oos_from_date": None,
            "reason": "Hybrid LightGBM v2 model is not trained yet. Click Train Model on Predict to enable OOS audit.",
        }

    wf_folds = bundle["wf_folds"]
    earliest_oos_date = str(wf_folds[0]["valid_from_date"])
    model_key = "d5" if horizon <= 5 else ("d20" if horizon >= 20 else "d10")

    n = len(closes)
    X_s, _, _ = compute_stock_features_vectorized(highs, lows, closes, volumes)
    ctx_by_date = bundle.get("ctx_by_date") or {}
    fallback_ctx = bundle.get("latest_ctx") or (0.0, 0.0, 0.0, 0.012, 0.5)

    out: dict[int, dict[str, Any]] = {}
    eff_start = max(65, start_idx)

    # Group eligible OOS bars by exact fold for fast batched inference
    rows_by_fold: dict[int, list[int]] = {}
    for t in range(eff_start, n):
        if not np.all(np.isfinite(X_s[t, :20])):
            continue
        dt = dates[t]
        picked_fi: Optional[int] = None
        for fi in range(len(wf_folds) - 1, -1, -1):
            if dt >= wf_folds[fi]["valid_from_date"]:
                picked_fi = fi
                break
        if picked_fi is None:
            continue
        rows_by_fold.setdefault(picked_fi, []).append(t)

    for fi, t_list in rows_by_fold.items():
        fold = wf_folds[fi]
        models_map = fold.get("models") or {}
        cals_map = fold.get("calibrators") or {}
        mdl = models_map.get(model_key) or models_map.get("d10")
        cal = cals_map.get(model_key) or cals_map.get("d10")
        if mdl is None or cal is None:
            continue

        X_batch = X_s[t_list].copy()
        for row_i, t in enumerate(t_list):
            mr5, mr20, mr60, mvol, mbr = ctx_by_date.get(dates[t], fallback_ctx)
            X_batch[row_i, 20] = X_batch[row_i, 3] - mr20
            X_batch[row_i, 21] = X_batch[row_i, 4] - mr60
            X_batch[row_i, 22] = 0.5
            X_batch[row_i, 23] = mr5
            X_batch[row_i, 24] = mr20
            X_batch[row_i, 25] = mr60
            X_batch[row_i, 26] = mvol
            X_batch[row_i, 27] = mbr

        probs = np.asarray(cal.predict(_predict_hybrid_proba(mdl, X_batch)), dtype=np.float64) * 100.0
        for row_i, t in enumerate(t_list):
            p_up = float(probs[row_i])
            if not math.isfinite(p_up):
                continue
            if p_up >= 56.0:
                sig = "BUY"
                conf = round(p_up, 1)
            elif p_up <= 44.0:
                sig = "SELL"
                conf = round(100.0 - p_up, 1)
            else:
                continue

            out[t] = {
                "bar_idx": t,
                "signal": sig,
                "confidence_pct": conf,
                "detail": f"Fold {fi + 1} OOS P(Up) {p_up:.1f}% (trained <= {fold['max_train_date']})",
            }

    return out, {
        "available": True,
        "oos_from_date": earliest_oos_date,
        "fold_count": len(wf_folds),
    }


def _evaluate_order_block(
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    volumes: np.ndarray,
    dates: list[str],
    start_idx: int,
) -> dict[int, dict[str, Any]]:
    """Strictly causal incremental Order Block + trend alignment strategy (O(1) per bar)."""
    n = len(closes)
    if n < 60:
        return {}

    tr = np.empty(n, dtype=np.float64)
    tr[0] = max(0.0, highs[0] - lows[0])
    tr[1:] = np.maximum(
        highs[1:] - lows[1:],
        np.maximum(np.abs(highs[1:] - closes[:-1]), np.abs(lows[1:] - closes[:-1])),
    )
    atr_lb = int(OB_RULES["atr_lookback"])
    tr_cs = np.concatenate(([0.0], np.cumsum(tr)))
    atr_lo = np.maximum(0, np.arange(n) - (atr_lb - 1))
    atr14 = (tr_cs[1:] - tr_cs[atr_lo]) / (np.arange(n) - atr_lo + 1)

    c_cs = np.concatenate(([0.0], np.cumsum(closes)))
    ma_lo = np.maximum(0, np.arange(n) - 49)
    sma50 = (c_cs[1:] - c_cs[ma_lo]) / (np.arange(n) - ma_lo + 1)

    ranges = np.maximum(0.0, highs - lows)
    r_cs = np.concatenate(([0.0], np.cumsum(ranges)))
    r_lo = np.maximum(0, np.arange(n) - atr_lb)
    avg_r_arr = (r_cs[:-1] - r_cs[r_lo]) / np.maximum(1, np.arange(n) - r_lo)

    prev_hi_arr = np.maximum.reduce([highs] + [np.roll(highs, k) for k in range(1, 7)])
    prev_lo_arr = np.minimum.reduce([lows] + [np.roll(lows, k) for k in range(1, 7)])
    for j in range(6):
        prev_hi_arr[j] = float(np.max(highs[: j + 1]))
        prev_lo_arr[j] = float(np.min(lows[: j + 1]))

    impulse_mult = float(OB_RULES["impulse_mult"])
    max_zone_atr = float(OB_RULES["max_zone_atr"])
    stale_bars = int(OB_RULES["stale_bars"])
    aging_bars = int(OB_RULES["aging_bars"])
    strong_imp = float(OB_RULES["strong_impulse"])
    extreme_imp = float(OB_RULES["extreme_impulse"])
    ideal_lo, ideal_hi = OB_RULES["ideal_zone_atr"]

    eff_start = max(60, start_idx)
    warm_start = max(3, eff_start - stale_bars - 10)
    active_obs: list[dict[str, Any]] = []
    seen_ob_keys: set[tuple[int, bool]] = set()
    out: dict[int, dict[str, Any]] = {}

    for t in range(warm_start, n):
        ct = float(closes[t])
        ht = float(highs[t])
        lt = float(lows[t])

        # 1. Update mitigation / invalidation of existing causal OBs strictly on closed bar t
        kept_obs: list[dict[str, Any]] = []
        for ob in active_obs:
            if (t - ob["break_idx"]) > stale_bars:
                continue
            if ob["bull"]:
                if ct < ob["bot"]:
                    continue
                if lt <= ob["top"]:
                    ob["mit"] = True
            else:
                if ct > ob["top"]:
                    continue
                if ht >= ob["bot"]:
                    ob["mit"] = True
            kept_obs.append(ob)
        active_obs = kept_obs

        # 2. Detect newly confirmed OBs finishing breakout at bar t (origin l_idx in t-3 .. t-1)
        for l_idx in (t - 3, t - 2, t - 1):
            if l_idx < 3:
                continue
            ro, rc = float(opens[l_idx]), float(closes[l_idx])
            bull = rc < ro
            if not bull and rc <= ro:
                continue
            if (l_idx, bull) in seen_ob_keys:
                continue
            rh, rl = float(highs[l_idx]), float(lows[l_idx])
            avg_r = float(avg_r_arr[l_idx]) or max(1e-6, abs(rc) * 0.005)
            prev_hi = float(prev_hi_arr[l_idx])
            prev_lo = float(prev_lo_arr[l_idx])
            if bull:
                if ct <= prev_hi:
                    continue
                move = ct - rl
            else:
                if ct >= prev_lo:
                    continue
                move = rh - ct
            if move < impulse_mult * avg_r:
                continue

            mid_inv = False
            if t > l_idx + 1:
                mid_c = closes[l_idx + 1 : t]
                mid_inv = bool(np.any(mid_c < rl)) if bull else bool(np.any(mid_c > rh))
            seen_ob_keys.add((l_idx, bull))
            if mid_inv:
                continue

            ob_str = round(move / avg_r, 2)
            base_q = 100
            if ob_str >= extreme_imp:
                base_q -= 35
            elif ob_str >= strong_imp:
                base_q -= 20
            active_obs.append({
                "bull": bull,
                "ob_idx": l_idx,
                "break_idx": t,
                "top": round(rh, 2),
                "bot": round(rl, 2),
                "base_q": base_q,
                "mit": False,
            })

        if t < eff_start or not active_obs:
            continue

        # 3. Fast score active OBs at bar t
        atr_val = max(float(atr14[t]), ct * 0.008)
        ma = float(sma50[t])
        best_bull = None
        best_bear = None

        for ob in active_obs:
            bot = ob["bot"]
            top = ob["top"]
            if ob["bull"]:
                if ct < bot:
                    continue
            else:
                if ct > top:
                    continue
            in_zone = bot <= ct <= top
            if in_zone:
                dist_pct = 0.0
            elif ct > top:
                dist_pct = (ct - top) / ct * 100.0
            else:
                dist_pct = (bot - ct) / ct * 100.0
            if dist_pct > 2.2:
                continue

            zone_atr = (top - bot) / atr_val
            if zone_atr >= max_zone_atr:
                continue

            q = ob["base_q"]
            if zone_atr < ideal_lo or zone_atr >= ideal_hi:
                q -= 10
            age = t - ob["break_idx"]
            if age >= stale_bars:
                q -= 25
            elif age >= aging_bars:
                q -= 10
            if q < 68:
                continue

            status = "IN_ZONE" if in_zone else ("RETESTED_HELD" if ob["mit"] else "UNTESTED")
            cand = (q, -dist_pct, bot, top, status)
            if ob["bull"] and ct >= ma * 0.94:
                if best_bull is None or cand > best_bull:
                    best_bull = cand
            elif (not ob["bull"]) and ct <= ma * 1.06:
                if best_bear is None or cand > best_bear:
                    best_bear = cand

        if best_bull is not None and (best_bear is None or best_bull[0] >= best_bear[0]):
            out[t] = {
                "bar_idx": t,
                "signal": "BUY",
                "confidence_pct": float(min(92, best_bull[0])),
                "detail": f"Bull OB ₹{best_bull[2]}-{best_bull[3]} · Q{best_bull[0]} ({best_bull[4]})",
            }
        elif best_bear is not None:
            out[t] = {
                "bar_idx": t,
                "signal": "SELL",
                "confidence_pct": float(min(92, best_bear[0])),
                "detail": f"Bear OB ₹{best_bear[2]}-{best_bear[3]} · Q{best_bear[0]} ({best_bear[4]})",
            }
    return out


def _evaluate_support_rsi(
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    start_idx: int,
) -> dict[int, dict[str, Any]]:
    """Strictly causal 60D Support/Resistance proximity + Wilder RSI reversal turn."""
    n = len(closes)
    if n < 62:
        return {}

    rsi = _rsi_series(closes, 14)
    # Vectorized strictly-prior 60-bar highs & lows excluding current bar t
    prior_hi = np.full(n, np.nan, dtype=np.float64)
    prior_lo = np.full(n, np.nan, dtype=np.float64)
    h_wins = np.max(np.lib.stride_tricks.sliding_window_view(highs[:-1], 60), axis=1)
    l_wins = np.min(np.lib.stride_tricks.sliding_window_view(lows[:-1], 60), axis=1)
    prior_hi[60 : 60 + len(h_wins)] = h_wins
    prior_lo[60 : 60 + len(l_wins)] = l_wins

    out: dict[int, dict[str, Any]] = {}
    eff_start = max(61, start_idx)

    for t in range(eff_start, n):
        c = float(closes[t])
        o = float(opens[t])
        r_now = float(rsi[t])
        r_prev = float(rsi[t - 1])
        recent_high = float(prior_hi[t])
        recent_low = float(prior_lo[t])
        if not (math.isfinite(recent_high) and math.isfinite(recent_low) and c > 0):
            continue
        dist_sup = (c - recent_low) / c * 100.0
        dist_res = (recent_high - c) / c * 100.0

        if 0.0 <= dist_sup <= 3.0 and r_now < 40.0 and (r_now > r_prev or c > o):
            conf = round(min(90.0, 58.0 + (40.0 - r_now) * 1.1), 1)
            out[t] = {
                "bar_idx": t,
                "signal": "BUY",
                "confidence_pct": conf,
                "detail": f"{dist_sup:.1f}% above 60D Sup ₹{recent_low:.2f} · RSI {r_now:.0f} turning up",
            }
        elif 0.0 <= dist_res <= 3.0 and r_now > 62.0 and (r_now < r_prev or c < o):
            conf = round(min(90.0, 58.0 + (r_now - 62.0) * 1.1), 1)
            out[t] = {
                "bar_idx": t,
                "signal": "SELL",
                "confidence_pct": conf,
                "detail": f"{dist_res:.1f}% below 60D Res ₹{recent_high:.2f} · RSI {r_now:.0f} rolling over",
            }
    return out


def _evaluate_lgbm_v2_batch(
    arrays_by_sym: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, list[str]]],
    start_idx_by_sym: dict[str, int],
    horizon: int,
    bundle: Optional[dict[str, Any]],
) -> tuple[dict[str, dict[int, dict[str, Any]]], dict[str, Any]]:
    """Run strictly chronological purged OOS LightGBM v2 evaluation batched across many symbols."""
    if not bundle or not (bundle.get("wf_folds") or []):
        info = {
            "available": False,
            "oos_from_date": None,
            "reason": "Hybrid LightGBM v2 model is not trained yet. Click Train Model on Predict to enable OOS audit.",
        }
        return {sym: {} for sym in arrays_by_sym}, info

    wf_folds = bundle["wf_folds"]
    earliest_oos_date = str(wf_folds[0]["valid_from_date"])
    model_key = "d5" if horizon <= 5 else ("d20" if horizon >= 20 else "d10")
    ctx_by_date = bundle.get("ctx_by_date") or {}
    fallback_ctx = bundle.get("latest_ctx") or (0.0, 0.0, 0.0, 0.012, 0.5)

    # Collect fold -> list of (sym, t, feat_row)
    fold_rows: dict[int, list[tuple[str, int, np.ndarray]]] = {}
    out: dict[str, dict[int, dict[str, Any]]] = {sym: {} for sym in arrays_by_sym}

    for sym, (_, highs, lows, closes, volumes, dates) in arrays_by_sym.items():
        n = len(closes)
        if n < 65:
            continue
        X_s, _, _ = compute_stock_features_vectorized(highs, lows, closes, volumes)
        eff_start = max(65, start_idx_by_sym.get(sym, 65))
        for t in range(eff_start, n):
            if not np.all(np.isfinite(X_s[t, :20])):
                continue
            dt = dates[t]
            picked_fi: Optional[int] = None
            for fi in range(len(wf_folds) - 1, -1, -1):
                if dt >= wf_folds[fi]["valid_from_date"]:
                    picked_fi = fi
                    break
            if picked_fi is None:
                continue
            row = X_s[t].copy()
            mr5, mr20, mr60, mvol, mbr = ctx_by_date.get(dt, fallback_ctx)
            row[20] = row[3] - mr20
            row[21] = row[4] - mr60
            row[22] = 0.5
            row[23] = mr5
            row[24] = mr20
            row[25] = mr60
            row[26] = mvol
            row[27] = mbr
            fold_rows.setdefault(picked_fi, []).append((sym, t, row))

    for fi, items in fold_rows.items():
        fold = wf_folds[fi]
        models_map = fold.get("models") or {}
        cals_map = fold.get("calibrators") or {}
        mdl = models_map.get(model_key) or models_map.get("d10")
        cal = cals_map.get(model_key) or cals_map.get("d10")
        if mdl is None or cal is None or not items:
            continue
        X_batch = np.vstack([it[2] for it in items]).astype(np.float32)
        probs = np.asarray(cal.predict(_predict_hybrid_proba(mdl, X_batch)), dtype=np.float64) * 100.0
        max_tr = fold.get("max_train_date", "")
        for idx_i, (sym, t, _) in enumerate(items):
            p_up = float(probs[idx_i])
            if not math.isfinite(p_up):
                continue
            if p_up >= 56.0:
                sig, conf = "BUY", round(p_up, 1)
            elif p_up <= 44.0:
                sig, conf = "SELL", round(100.0 - p_up, 1)
            else:
                continue
            out[sym][t] = {
                "bar_idx": t,
                "signal": sig,
                "confidence_pct": conf,
                "detail": f"Fold {fi + 1} OOS P(Up) {p_up:.1f}% (trained <= {max_tr})",
            }

    return out, {"available": True, "oos_from_date": earliest_oos_date, "fold_count": len(wf_folds)}


def _evaluate_symbol_arrays(
    *,
    norm_sym: str,
    base_sym: str,
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    volumes: np.ndarray,
    dates: list[str],
    source: str,
    eff_horizon: int,
    eff_mode: str,
    lgbm_sigs_override: Optional[dict[int, dict[str, Any]]] = None,
    lgbm_info_override: Optional[dict[str, Any]] = None,
    include_ledger: bool = True,
    logistic_refit_step: int = 5,
) -> dict[str, Any]:
    """Evaluate all 5 causal strategies on preloaded OHLCV arrays for one symbol."""
    n = len(closes)
    if n < 90:
        return {
            "error": f"Insufficient historical data for {base_sym} ({n} daily bars). Need at least 90 bars.",
            "symbol": base_sym,
        }

    latest_idx = n - 1
    latest_date_str = dates[latest_idx]
    latest_dt = datetime.strptime(latest_date_str, "%Y-%m-%d")

    window_bounds: dict[str, tuple[int, str, int]] = {}
    for w_key, w_label, w_days in WINDOWS:
        cutoff_str = (latest_dt - timedelta(days=w_days)).strftime("%Y-%m-%d")
        idx = bisect_left(dates, cutoff_str)
        idx = min(max(0, idx), max(0, latest_idx - 1))
        window_bounds[w_key] = (idx, w_label, w_days)

    scan_start_idx = max(60, window_bounds["5y"][0])

    raw_by_strat: dict[str, dict[int, dict[str, Any]]] = {
        "composite": _evaluate_composite(opens, highs, lows, closes, volumes, scan_start_idx),
        "logistic_v1": _evaluate_logistic_v1(
            highs, lows, closes, volumes, scan_start_idx, eff_horizon, refit_step=logistic_refit_step
        ),
        "order_block": _evaluate_order_block(opens, highs, lows, closes, volumes, dates, scan_start_idx),
        "support_rsi": _evaluate_support_rsi(opens, highs, lows, closes, scan_start_idx),
    }
    if lgbm_sigs_override is not None and lgbm_info_override is not None:
        raw_by_strat["lgbm_v2"] = lgbm_sigs_override
        lgbm_info = lgbm_info_override
    else:
        lgbm_sigs, lgbm_info = _evaluate_lgbm_v2_oos(
            highs, lows, closes, volumes, dates, scan_start_idx, eff_horizon
        )
        raw_by_strat["lgbm_v2"] = lgbm_sigs

    ledger_rows: list[dict[str, Any]] = []
    today_signals: list[dict[str, Any]] = []
    strat_lookup = {s["id"]: s for s in STRATEGY_META}
    win_days_map = {k: d for k, _, d in WINDOWS}

    for meta in STRATEGY_META:
        sid = meta["id"]
        sig_map = raw_by_strat.get(sid) or {}
        latest_trig = sig_map.get(latest_idx)
        hist_only = {k: v for k, v in sig_map.items() if k < latest_idx}
        filtered = _apply_trade_cooldown(hist_only, mode=eff_mode, cooldown_bars=COOLDOWN_BARS)

        enriched_trades: list[dict[str, Any]] = []
        for row in filtered:
            idx = int(row["bar_idx"])
            entry_px = float(closes[idx])
            dir_mult = 1.0 if row["signal"] == "BUY" else -1.0

            rec: dict[str, Any] = {
                "symbol": base_sym,
                "strategy_id": sid,
                "strategy_name": meta["short_name"],
                "bar_idx": idx,
                "date": dates[idx],
                "signal": row["signal"],
                "entry_price": round(entry_px, 2),
                "confidence_pct": row["confidence_pct"],
                "detail": row["detail"],
            }
            for h in HORIZONS:
                if idx + h < n and entry_px > 0:
                    exit_px = float(closes[idx + h])
                    raw_ret = (exit_px / entry_px - 1.0) * 100.0
                    dir_ret = raw_ret * dir_mult
                    rec[f"exit_price_{h}d"] = round(exit_px, 2)
                    rec[f"raw_ret_{h}d_pct"] = round(raw_ret, 2)
                    rec[f"dir_ret_{h}d_pct"] = round(dir_ret, 2)
                else:
                    rec[f"exit_price_{h}d"] = None
                    rec[f"raw_ret_{h}d_pct"] = None
                    rec[f"dir_ret_{h}d_pct"] = None

            prim_ret = rec.get(f"dir_ret_{eff_horizon}d_pct")
            rec["outcome"] = ("WIN" if prim_ret > 0 else "LOSS") if prim_ret is not None else "OPEN"
            enriched_trades.append(rec)
            if include_ledger:
                ledger_rows.append(rec)

        windows_out: dict[str, dict[str, Any]] = {}
        for w_key, _, _ in WINDOWS:
            w_start_idx, _, _ = window_bounds[w_key]
            avail = True
            cov_status = "FULL"
            cov_note = None

            if sid == "lgbm_v2":
                if not lgbm_info.get("available"):
                    avail = False
                    cov_status = "UNAVAILABLE"
                    cov_note = lgbm_info.get("reason")
                else:
                    oos_from = str(lgbm_info.get("oos_from_date") or "")
                    oos_idx = bisect_left(dates, oos_from)
                    if oos_idx > w_start_idx:
                        eff_start = min(oos_idx, latest_idx)
                        cov_status = "OOS_ONLY"
                        cov_note = f"Purged OOS starts {oos_from} (no look-ahead)"
                        windows_out[w_key] = _compute_window_metrics(
                            enriched_trades,
                            horizon=eff_horizon,
                            eval_start_idx=eff_start,
                            latest_idx=latest_idx,
                            dates=dates,
                            available=True,
                            coverage_status=cov_status,
                            coverage_note=cov_note,
                        )
                        continue

            eff_w_start = max(scan_start_idx, w_start_idx)
            if dates[eff_w_start] > (latest_dt - timedelta(days=win_days_map[w_key] - 60)).strftime("%Y-%m-%d"):
                cov_status = "PARTIAL_WARMUP"
                cov_note = f"Evaluated {dates[eff_w_start]} -> {latest_date_str} ({dates[0]} data start)"

            windows_out[w_key] = _compute_window_metrics(
                enriched_trades,
                horizon=eff_horizon,
                eval_start_idx=eff_w_start,
                latest_idx=latest_idx,
                dates=dates,
                available=avail,
                coverage_status=cov_status,
                coverage_note=cov_note,
            )

        today_signals.append({
            "strategy_id": sid,
            "strategy_name": meta["name"],
            "short_name": meta["short_name"],
            "kind": meta["kind"],
            "today_signal": latest_trig["signal"] if latest_trig else "WAIT",
            "confidence_pct": latest_trig["confidence_pct"] if latest_trig else None,
            "detail": latest_trig["detail"] if latest_trig else (
                lgbm_info.get("reason") if (sid == "lgbm_v2" and not lgbm_info.get("available")) else "No trigger on latest close"
            ),
            "accuracy_1y": windows_out["1y"]["win_rate_pct"],
            "signals_1y": windows_out["1y"]["signals"],
            "accuracy_2y": windows_out["2y"]["win_rate_pct"],
            "signals_2y": windows_out["2y"]["signals"],
            "accuracy_3y": windows_out["3y"]["win_rate_pct"],
            "signals_3y": windows_out["3y"]["signals"],
            "accuracy_5y": windows_out["5y"]["win_rate_pct"],
            "signals_5y": windows_out["5y"]["signals"],
            "windows": windows_out,
        })

    best_by_window: dict[str, Optional[dict[str, Any]]] = {}
    for w_key, _, _ in WINDOWS:
        cands = [
            s
            for s in today_signals
            if s["windows"][w_key]["available"] and s["windows"][w_key]["win_rate_pct"] is not None
        ]
        qualified = [s for s in cands if s["windows"][w_key]["signals"] >= 4]
        pool = qualified if qualified else cands
        if not pool:
            best_by_window[w_key] = None
            continue
        winner = max(
            pool,
            key=lambda s: (
                float(s["windows"][w_key]["win_rate_pct"] or 0.0),
                float(s["windows"][w_key]["profit_factor"] or 0.0),
                float(s["windows"][w_key]["avg_return_pct"] or 0.0),
            ),
        )
        wm = winner["windows"][w_key]
        best_by_window[w_key] = {
            "strategy_id": winner["strategy_id"],
            "strategy_name": winner["short_name"],
            "win_rate_pct": wm["win_rate_pct"],
            "wins": wm["wins"],
            "signals": wm["signals"],
            "avg_return_pct": wm["avg_return_pct"],
            "profit_factor": wm["profit_factor"],
        }

    price_series: list[dict[str, Any]] = []
    if include_ledger:
        ledger_rows.sort(key=lambda r: (r["date"], r["strategy_id"]), reverse=True)
        chart_start = window_bounds["5y"][0]
        price_series = [
            {"d": dates[i], "c": round(float(closes[i]), 2)}
            for i in range(chart_start, n)
        ]

    active_calls = [s for s in today_signals if s["today_signal"] in ("BUY", "SELL")]
    return {
        "symbol": base_sym,
        "ticker": norm_sym,
        "as_of_date": latest_date_str,
        "current_price": round(float(closes[latest_idx]), 2),
        "history_start": dates[0],
        "history_bars": n,
        "source": source,
        "horizon_days": eff_horizon,
        "mode": eff_mode,
        "cooldown_bars": COOLDOWN_BARS if eff_mode == "trades" else 0,
        "active_today_count": len(active_calls),
        "today_signals": today_signals,
        "strategies_meta": [strat_lookup[s["id"]] for s in STRATEGY_META],
        "best_by_window": best_by_window,
        "price_series": price_series,
        "ledger": ledger_rows,
        "zero_lookahead_guarantee": (
            f"Every bar t evaluated strictly on OHLCV[0..t]; L2 logistic re-fit <= t-{eff_horizon}D; "
            "LightGBM v2 restricted to chronological purged OOS folds."
        ),
    }


def _cached_rows_to_arrays(rows: list) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, list[str]]:
    """Convert `[date_str, o, h, l, c, v]` cached JSON rows directly into clean NumPy arrays."""
    dates: list[str] = []
    opens: list[float] = []
    highs: list[float] = []
    lows: list[float] = []
    closes: list[float] = []
    volumes: list[float] = []
    for row in rows:
        if len(row) < 5:
            continue
        try:
            c = float(row[4])
        except (TypeError, ValueError):
            continue
        if not math.isfinite(c) or c <= 0:
            continue
        try:
            o = float(row[1]) if row[1] is not None else c
            h = float(row[2]) if row[2] is not None else max(o, c)
            l = float(row[3]) if row[3] is not None else min(o, c)
            v = float(row[5]) if len(row) > 5 and row[5] is not None else 0.0
        except (TypeError, ValueError):
            o, h, l, v = c, c, c, 0.0
        dates.append(str(row[0])[:10])
        o = o if math.isfinite(o) and o > 0 else c
        h = h if math.isfinite(h) and h > 0 else max(o, c)
        l = l if math.isfinite(l) and l > 0 else min(o, c)
        opens.append(o)
        highs.append(max(h, o, c))
        lows.append(min(l, o, c))
        closes.append(c)
        volumes.append(v if math.isfinite(v) and v >= 0 else 0.0)
    return (
        np.asarray(opens, dtype=np.float64),
        np.asarray(highs, dtype=np.float64),
        np.asarray(lows, dtype=np.float64),
        np.asarray(closes, dtype=np.float64),
        np.asarray(volumes, dtype=np.float64),
        dates,
    )


def _load_cached_universe_arrays(
    norm_tickers: list[str],
) -> dict[str, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, list[str]]]:
    """Batch-load 5Y (fallback 2Y/1Y) daily OHLCV arrays for all universe symbols in milliseconds."""
    ensure_db()
    rows_by_sym: dict[str, list] = {}
    remaining = list(dict.fromkeys(norm_tickers))

    with get_db() as conn:
        for period in ("5y", "2y", "1y"):
            if not remaining:
                break
            for i in range(0, len(remaining), 400):
                chunk = remaining[i : i + 400]
                ph = ",".join("?" for _ in chunk)
                db_rows = conn.execute(
                    f"""SELECT symbol, ohlcv_json FROM market_ohlcv_cache
                        WHERE period = ? AND interval = '1d' AND symbol IN ({ph})""",
                    [period, *chunk],
                ).fetchall()
                for r in db_rows:
                    sym = str(r["symbol"]).upper()
                    if sym in rows_by_sym or not r["ohlcv_json"]:
                        continue
                    try:
                        parsed = orjson.loads(r["ohlcv_json"])
                        if parsed and len(parsed) >= 90:
                            rows_by_sym[sym] = parsed
                    except Exception:
                        continue
            remaining = [s for s in remaining if s not in rows_by_sym]

    out: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, list[str]]] = {}
    for sym, rows in rows_by_sym.items():
        arrs = _cached_rows_to_arrays(rows)
        if len(arrs[3]) >= 90:
            out[sym] = arrs
    return out


def audit_symbol_signal_accuracy(
    symbol: str,
    *,
    horizon: int = 10,
    mode: str = "trades",
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Run causal multi-horizon (`1Y/2Y/3Y/5Y`) historical signal audit for a single symbol."""
    eff_horizon = int(horizon) if int(horizon) in HORIZONS else 10
    eff_mode = "all_bars" if str(mode).strip().lower() == "all_bars" else "trades"
    norm_sym = normalize_ticker(symbol)
    base_sym = _clean_base_symbol(norm_sym)

    cache_key = (norm_sym, eff_horizon, eff_mode)
    now_mono = time.monotonic()
    if not force_refresh:
        with _AUDIT_CACHE_LOCK:
            cached = _AUDIT_CACHE.get(cache_key)
            if cached and (now_mono - cached[0]) < _AUDIT_TTL_SEC:
                return cached[1]

    opens, highs, lows, closes, volumes, dates, source = _load_extended_ohlcv(
        norm_sym, force_refresh=force_refresh
    )
    result = _evaluate_symbol_arrays(
        norm_sym=norm_sym,
        base_sym=base_sym,
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        dates=dates,
        source=source,
        eff_horizon=eff_horizon,
        eff_mode=eff_mode,
        include_ledger=True,
        logistic_refit_step=5,
    )
    if not result.get("error"):
        with _AUDIT_CACHE_LOCK:
            _AUDIT_CACHE[cache_key] = (now_mono, result)
    return result


_WARMING_UNIVERSE_KEYS: set[tuple[str, int, str]] = set()
_UNIVERSE_DISK_TTL_SEC = 14400
_SYNC_COLD_CAP = 20


def audit_universe_signal_accuracy(
    universe: str = "nifty100_plus_csv",
    *,
    horizon: int = 10,
    mode: str = "trades",
    force_refresh: bool = False,
    full_scan: bool = False,
) -> dict[str, Any]:
    """Scan cached symbols in a universe showing today's call + proven 1Y/2Y/3Y/5Y accuracy per symbol.

    Uses a persistent cache (`fast_store`) and caps cold synchronous scans of huge universes (>80
    symbols) while completing the full universe asynchronously in the background to avoid HTTP timeouts.
    """
    import threading
    from backend.fast_store import fast_get, fast_set
    from backend.recommender import UNIVERSES
    from backend.universe_store import canonicalize_universe_slug, resolve_universe_tickers

    eff_horizon = int(horizon) if int(horizon) in HORIZONS else 10
    eff_mode = "all_bars" if str(mode).strip().lower() == "all_bars" else "trades"
    eff_universe = canonicalize_universe_slug(universe, base_universes=UNIVERSES, default_key="nifty100")

    cache_key = (eff_universe, eff_horizon, eff_mode)
    disk_key = f"symbol_audit:univ:v2:{eff_universe}:{eff_horizon}:{eff_mode}"
    now_mono = time.monotonic()

    ttl_sec = _effective_audit_ttl_sec()
    if not force_refresh:
        with _AUDIT_CACHE_LOCK:
            cached = _UNIVERSE_AUDIT_CACHE.get(cache_key)
            if cached and (now_mono - cached[0]) < ttl_sec:
                if not cached[1].get("partial") or not full_scan:
                    return cached[1]
        if not os.environ.get("PYTEST_CURRENT_TEST"):
            disk_cached = fast_get(disk_key)
            if isinstance(disk_cached, dict) and disk_cached.get("rows") is not None:
                if not disk_cached.get("partial") or not full_scan:
                    with _AUDIT_CACHE_LOCK:
                        _UNIVERSE_AUDIT_CACHE[cache_key] = (now_mono, disk_cached)
                    return disk_cached

    raw_tickers = resolve_universe_tickers(eff_universe, base_universes=UNIVERSES, default_key="nifty100")
    norm_tickers = [normalize_ticker(t) for t in raw_tickers]
    total_universe = len(norm_tickers)

    is_partial = False
    target_tickers = norm_tickers
    if (
        not full_scan
        and not os.environ.get("PYTEST_CURRENT_TEST")
        and total_universe > _SYNC_COLD_CAP
    ):
        target_tickers = norm_tickers[:_SYNC_COLD_CAP]
        is_partial = True

    arrays_by_sym = _load_cached_universe_arrays(target_tickers)

    start_idx_by_sym: dict[str, int] = {}
    for sym, (_, _, _, _, _, dates) in arrays_by_sym.items():
        latest_dt = datetime.strptime(dates[-1], "%Y-%m-%d")
        cutoff_5y = (latest_dt - timedelta(days=1826)).strftime("%Y-%m-%d")
        start_idx_by_sym[sym] = max(65, bisect_left(dates, cutoff_5y))

    bundle = load_swing_ml_bundle()
    lgbm_batch, lgbm_info = _evaluate_lgbm_v2_batch(
        arrays_by_sym, start_idx_by_sym, eff_horizon, bundle
    )

    def _run_one(sym: str) -> Optional[dict[str, Any]]:
        opens, highs, lows, closes, volumes, dates = arrays_by_sym[sym]
        res = _evaluate_symbol_arrays(
            norm_sym=sym,
            base_sym=_clean_base_symbol(sym),
            opens=opens,
            highs=highs,
            lows=lows,
            closes=closes,
            volumes=volumes,
            dates=dates,
            source="cached_5y",
            eff_horizon=eff_horizon,
            eff_mode=eff_mode,
            lgbm_sigs_override=lgbm_batch.get(sym, {}),
            lgbm_info_override=lgbm_info,
            include_ledger=False,
            logistic_refit_step=25,
        )
        if res.get("error"):
            return None

        # Pick consensus today_signal weighted by highest historical accuracy on this symbol
        today_sigs = res["today_signals"]
        active = [s for s in today_sigs if s["today_signal"] in ("BUY", "SELL")]
        buys = [s for s in active if s["today_signal"] == "BUY"]
        sells = [s for s in active if s["today_signal"] == "SELL"]

        def _best_hist_score(s: dict[str, Any]) -> tuple[float, int]:
            # Prefer 2Y or 5Y or 1Y accuracy with >= 4 signals
            for wk in ("2y", "5y", "1y", "3y"):
                wm = s["windows"][wk]
                if wm.get("available") and wm.get("win_rate_pct") is not None and wm.get("signals", 0) >= 4:
                    return (float(wm["win_rate_pct"]), int(wm["signals"]))
            for wk in ("1y", "2y", "3y", "5y"):
                wm = s["windows"][wk]
                if wm.get("available") and wm.get("win_rate_pct") is not None:
                    return (float(wm["win_rate_pct"]), int(wm["signals"]))
            return (0.0, 0)

        if len(buys) > len(sells):
            today_call = "BUY"
        elif len(sells) > len(buys):
            today_call = "SELL"
        elif buys and sells:
            b_top = max(_best_hist_score(x) for x in buys)
            s_top = max(_best_hist_score(x) for x in sells)
            today_call = "BUY" if b_top >= s_top else "SELL"
        else:
            today_call = "WAIT"

        # Best among models firing the active call today (for ranking actionable setups)
        matching_active = [s for s in active if s["today_signal"] == today_call]
        best_trigger = max(matching_active, key=_best_hist_score) if matching_active else None

        # Overall best model for this symbol on 1Y/2Y/3Y/5Y
        best_by_win = res["best_by_window"]
        best_2y = best_by_win.get("2y") or best_by_win.get("1y") or best_by_win.get("5y")

        compact_triggers = [
            {
                "strategy_id": s["strategy_id"],
                "short_name": s["short_name"],
                "signal": s["today_signal"],
                "accuracy_1y": s["accuracy_1y"],
                "signals_1y": s["signals_1y"],
                "accuracy_2y": s["accuracy_2y"],
                "signals_2y": s["signals_2y"],
                "accuracy_5y": s["accuracy_5y"],
                "signals_5y": s["signals_5y"],
            }
            for s in active
        ]

        # Build clean per-window numbers for either the triggering strategy (if active) or overall best
        ref_strat = best_trigger
        if ref_strat is None and best_2y:
            ref_strat = next((s for s in today_sigs if s["strategy_id"] == best_2y["strategy_id"]), None)

        ref_windows = {}
        if ref_strat:
            for wk in ("1y", "2y", "3y", "5y"):
                wm = ref_strat["windows"][wk]
                ref_windows[wk] = {
                    "win_rate_pct": wm["win_rate_pct"],
                    "wins": wm["wins"],
                    "signals": wm["signals"],
                    "avg_return_pct": wm["avg_return_pct"],
                    "profit_factor": wm.get("profit_factor"),
                    "pnl_per_share_inr": wm.get("pnl_per_share_inr"),
                    "buy_pnl_per_share_inr": wm.get("buy_pnl_per_share_inr"),
                }

        strategies_map: dict[str, dict[str, Any]] = {}
        for s in today_sigs:
            win_summary: dict[str, dict[str, Any]] = {}
            for wk in ("1y", "2y", "3y", "5y"):
                wm = s["windows"][wk]
                win_summary[wk] = {
                    "available": bool(wm.get("available")),
                    "win_rate_pct": wm.get("win_rate_pct"),
                    "wins": int(wm.get("wins") or 0),
                    "signals": int(wm.get("signals") or 0),
                    "avg_return_pct": wm.get("avg_return_pct"),
                    "profit_factor": wm.get("profit_factor"),
                    "pnl_per_share_inr": wm.get("pnl_per_share_inr"),
                    "buy_pnl_per_share_inr": wm.get("buy_pnl_per_share_inr"),
                    "buy_signals": int(wm.get("buy_signals") or 0),
                    "buy_wins": int(wm.get("buy_wins") or 0),
                    "buy_win_rate_pct": wm.get("buy_win_rate_pct"),
                }
            strategies_map[s["strategy_id"]] = {
                "strategy_id": s["strategy_id"],
                "short_name": s["short_name"],
                "today_signal": s["today_signal"],
                "windows": win_summary,
            }

        all_models_windows: dict[str, dict[str, Any]] = {}
        for wk in ("1y", "2y", "3y", "5y"):
            avail_strats = [
                st["windows"][wk]
                for st in strategies_map.values()
                if st["windows"][wk]["available"] and st["windows"][wk]["signals"] > 0
            ]
            tot_sig = sum(w["signals"] for w in avail_strats)
            tot_wins = sum(w["wins"] for w in avail_strats)
            prof_models = sum(
                1
                for w in avail_strats
                if float(w.get("pnl_per_share_inr") or 0.0) > 0.0 and w["signals"] >= 2
            )
            comb_pnl = round(sum(float(w.get("pnl_per_share_inr") or 0.0) for w in avail_strats), 2)
            comb_buy_pnl = round(sum(float(w.get("buy_pnl_per_share_inr") or 0.0) for w in avail_strats), 2)
            avg_ret = (
                round(
                    sum(
                        float(w["avg_return_pct"]) * w["signals"]
                        for w in avail_strats
                        if w.get("avg_return_pct") is not None
                    )
                    / tot_sig,
                    2,
                )
                if tot_sig > 0
                else None
            )
            pfs = [float(w["profit_factor"]) for w in avail_strats if w.get("profit_factor") is not None]
            avg_pf = round(sum(pfs) / len(pfs), 2) if pfs else None
            all_models_windows[wk] = {
                "win_rate_pct": round(tot_wins / tot_sig * 100.0, 1) if tot_sig > 0 else None,
                "wins": tot_wins,
                "signals": tot_sig,
                "avg_return_pct": avg_ret,
                "profit_factor": avg_pf,
                "pnl_per_share_inr": comb_pnl,
                "buy_pnl_per_share_inr": comb_buy_pnl,
                "profitable_models": prof_models,
                "total_models": len(avail_strats),
            }

        return {
            "symbol": res["symbol"],
            "ticker": res["ticker"],
            "current_price": res["current_price"],
            "as_of_date": res["as_of_date"],
            "history_bars": res["history_bars"],
            "today_signal": today_call,
            "buy_votes": len(buys),
            "sell_votes": len(sells),
            "today_triggers": compact_triggers,
            "focus_strategy_id": ref_strat["strategy_id"] if ref_strat else None,
            "focus_strategy_name": ref_strat["short_name"] if ref_strat else None,
            "focus_windows": ref_windows,
            "all_models_windows": all_models_windows,
            "strategies": strategies_map,
            "best_by_window": best_by_win,
        }

    workers = min(8, max(2, (os.cpu_count() or 4)))
    rows: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for item in pool.map(_run_one, arrays_by_sym.keys()):
            if item is not None:
                rows.append(item)

    def _sort_key(row: dict[str, Any]) -> tuple[int, float, int]:
        is_active = 1 if row["today_signal"] in ("BUY", "SELL") else 0
        fw = (row.get("focus_windows") or {}).get("2y") or (row.get("focus_windows") or {}).get("1y") or {}
        wr = float(fw.get("win_rate_pct") or 0.0)
        sigs = int(fw.get("signals") or 0)
        return (is_active, wr, sigs)

    rows.sort(key=_sort_key, reverse=True)
    as_of_date = max((r["as_of_date"] for r in rows), default="")
    buy_cnt = sum(1 for r in rows if r["today_signal"] == "BUY")
    sell_cnt = sum(1 for r in rows if r["today_signal"] == "SELL")

    payload = {
        "universe": eff_universe,
        "universe_count": total_universe,
        "audited_count": len(rows),
        "active_buy_count": buy_cnt,
        "active_sell_count": sell_cnt,
        "as_of_date": as_of_date,
        "horizon_days": eff_horizon,
        "mode": eff_mode,
        "cooldown_bars": COOLDOWN_BARS if eff_mode == "trades" else 0,
        "partial": is_partial,
        "warming_full": is_partial,
        "rows": rows,
    }
    with _AUDIT_CACHE_LOCK:
        if not is_partial or cache_key not in _UNIVERSE_AUDIT_CACHE:
            _UNIVERSE_AUDIT_CACHE[cache_key] = (now_mono, payload)

    if not os.environ.get("PYTEST_CURRENT_TEST") and not is_partial:
        try:
            fast_set(disk_key, payload, ttl_seconds=_UNIVERSE_DISK_TTL_SEC)
        except Exception:
            pass

    # If partial was returned to prevent HTTP gateway timeouts, trigger full scan in background
    if is_partial and not os.environ.get("PYTEST_CURRENT_TEST"):
        with _AUDIT_CACHE_LOCK:
            already = cache_key in _WARMING_UNIVERSE_KEYS
            if not already:
                _WARMING_UNIVERSE_KEYS.add(cache_key)
        if not already:
            def _bg_complete():
                try:
                    audit_universe_signal_accuracy(
                        eff_universe,
                        horizon=eff_horizon,
                        mode=eff_mode,
                        force_refresh=True,
                        full_scan=True,
                    )
                except Exception:
                    pass
                finally:
                    with _AUDIT_CACHE_LOCK:
                        _WARMING_UNIVERSE_KEYS.discard(cache_key)

            threading.Thread(
                target=_bg_complete,
                name=f"warm-audit-{eff_universe}-{eff_horizon}",
                daemon=True,
            ).start()

    return payload


def warm_universe_audit_cache() -> None:
    """Startup background warmer so large universes (`unified`, `nifty100_plus_csv`) load instantaneously."""
    for u in ("unified", "nifty100_plus_csv"):
        try:
            audit_universe_signal_accuracy(u, horizon=10, mode="trades", full_scan=True)
        except Exception:
            pass
