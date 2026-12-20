"""4-Module Cash Equity Move Predictor (Multi-Day to Multi-Week Swing Engine).

Combines four zero-AI-cost quantitative edge layers built specifically for NSE cash equities:
  1. NSE Cash Delivery Volume & Silent Accumulation / Distribution (via nse_delivery)
  2. Mansfield Relative Strength vs NIFTY 50 (^NSEI) + TTM Squeeze + Minervini VCP Contraction
  3. RSI / OBV / Chaikin Money Flow (CMF-20) Divergences + SMC FVG / BOS-CHoCH / Liquidity Sweeps
  4. 4-State Gaussian HMM Regime + Walk-Forward L2-Logistic & State-Analog 5D/10D/20D Forecaster
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import logging
import math
import os
from typing import Any, Optional, Sequence

import numpy as np
import orjson

from backend.db import ensure_db, get_db
from backend.fast_store import fast_get, fast_set
from backend.nse_delivery import get_delivery_metrics, get_delivery_metrics_batch
from backend.orderblocks import analyze_smc_structure
from tradingagents.utils.ticker import normalize_ticker

logger = logging.getLogger("aquapro.swing_predictor")


def _clean_sym(symbol: str) -> str:
    return str(symbol or "").strip().upper().replace(".NS", "").replace(".BO", "")


def _safe_float(v: Any, default: float = 0.0) -> float:
    try:
        f = float(v)
        return f if math.isfinite(f) else default
    except Exception:
        return default


# ---------------------------------------------------------------------------
# Fast SQLite OHLCV Batch Loader (orjson, single query per period)
# ---------------------------------------------------------------------------

def _load_cached_ohlcv_batch(symbols: list[str], interval: str = "1d") -> dict[str, list]:
    """Load cached OHLCV JSON rows for symbols + ^NSEI benchmark from Redis L2 + chunked SQLite queries."""
    ensure_db()
    req_syms = list(dict.fromkeys([normalize_ticker(s) for s in symbols if s] + ["^NSEI"]))
    if not req_syms:
        return {}

    rows_by_sym: dict[str, list] = {}
    remaining = list(req_syms)

    # 1. Try Redis/Valkey L2 first
    try:
        from backend.fast_store import fast_db_scope, get_redis_client

        r = get_redis_client()
        if r is not None:
            scope = fast_db_scope()
            for period in ("2y", "1y", "5y"):
                if not remaining:
                    break
                for i in range(0, len(remaining), 400):
                    chunk = remaining[i : i + 400]
                    rkeys = [f"aquapro:ohlcv:{scope}:{s}|{period}|{interval}" for s in chunk]
                    raws = r.mget(rkeys)
                    for sym, raw in zip(chunk, raws):
                        if sym in rows_by_sym or not raw:
                            continue
                        try:
                            parsed = orjson.loads(raw)
                            if parsed and len(parsed) >= 35:
                                rows_by_sym[sym] = parsed
                        except Exception:
                            continue
                remaining = [s for s in remaining if s not in rows_by_sym]
    except Exception:
        pass

    if not remaining:
        return rows_by_sym

    with get_db() as conn:
        for period in ("2y", "1y", "5y"):
            if not remaining:
                break
            for i in range(0, len(remaining), 400):
                chunk = remaining[i : i + 400]
                ph = ",".join("?" for _ in chunk)
                db_rows = conn.execute(
                    f"""SELECT symbol, ohlcv_json FROM market_ohlcv_cache
                        WHERE period = ? AND interval = ? AND symbol IN ({ph})""",
                    [period, interval, *chunk],
                ).fetchall()
                for r in db_rows:
                    sym = str(r["symbol"])
                    if sym in rows_by_sym or not r["ohlcv_json"]:
                        continue
                    try:
                        parsed = orjson.loads(r["ohlcv_json"])
                        if parsed and len(parsed) >= 35:
                            rows_by_sym[sym] = parsed
                    except Exception:
                        continue
            remaining = [s for s in remaining if s not in rows_by_sym]
    return rows_by_sym


def _rows_to_arrays(rows: list) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, list[str]]:
    dates: list[str] = []
    opens: list[float] = []
    highs: list[float] = []
    lows: list[float] = []
    closes: list[float] = []
    volumes: list[float] = []
    for row in rows:
        if len(row) < 5:
            continue
        c = _safe_float(row[4], float("nan"))
        if not math.isfinite(c) or c <= 0:
            continue
        o = _safe_float(row[1], c)
        h = _safe_float(row[2], max(o, c))
        l = _safe_float(row[3], min(o, c))
        v = _safe_float(row[5] if len(row) > 5 else 0.0, 0.0)
        dates.append(str(row[0])[:10])
        opens.append(o if o > 0 else c)
        highs.append(h if h > 0 else max(o, c))
        lows.append(l if l > 0 else min(o, c))
        closes.append(c)
        volumes.append(max(0.0, v))
    return (
        np.asarray(opens, dtype=np.float64),
        np.asarray(highs, dtype=np.float64),
        np.asarray(lows, dtype=np.float64),
        np.asarray(closes, dtype=np.float64),
        np.asarray(volumes, dtype=np.float64),
        dates,
    )


def _df_to_arrays(hist) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, list[str]]:
    if hist is None or hist.empty or "Close" not in hist.columns:
        empty = np.empty(0, dtype=np.float64)
        return empty, empty, empty, empty, empty, []
    df = hist.dropna(subset=["Close"])
    df = df[df["Close"] > 0]
    c = df["Close"].to_numpy(dtype=np.float64)
    o = df["Open"].to_numpy(dtype=np.float64) if "Open" in df.columns else c.copy()
    h = df["High"].to_numpy(dtype=np.float64) if "High" in df.columns else np.maximum(o, c)
    l = df["Low"].to_numpy(dtype=np.float64) if "Low" in df.columns else np.minimum(o, c)
    v = df["Volume"].to_numpy(dtype=np.float64) if "Volume" in df.columns else np.zeros_like(c)
    dates = [str(idx)[:10] for idx in df.index]
    return o, h, l, c, np.maximum(0.0, v), dates


# ---------------------------------------------------------------------------
# Vectorized Technical & Quant Feature Helpers
# ---------------------------------------------------------------------------

def _ema_series(arr: np.ndarray, period: int) -> np.ndarray:
    n = len(arr)
    out = np.empty(n, dtype=np.float64)
    if n == 0:
        return out
    alpha = 2.0 / (period + 1.0)
    out[0] = arr[0]
    for i in range(1, n):
        out[i] = alpha * arr[i] + (1.0 - alpha) * out[i - 1]
    return out


def _rsi_series(closes: np.ndarray, period: int = 14) -> np.ndarray:
    n = len(closes)
    rsi = np.full(n, 50.0, dtype=np.float64)
    if n <= period:
        return rsi
    deltas = np.diff(closes)
    gains = np.where(deltas > 0, deltas, 0.0)
    losses = np.where(deltas < 0, -deltas, 0.0)
    avg_g = float(np.mean(gains[:period]))
    avg_l = float(np.mean(losses[:period]))
    for i in range(period, len(deltas)):
        avg_g = (avg_g * (period - 1) + gains[i]) / period
        avg_l = (avg_l * (period - 1) + losses[i]) / period
        if avg_l <= 1e-12:
            rsi[i + 1] = 100.0 if avg_g > 0 else 50.0
        else:
            rs = avg_g / avg_l
            rsi[i + 1] = 100.0 - (100.0 / (1.0 + rs))
    return rsi


def _obv_series(closes: np.ndarray, volumes: np.ndarray) -> np.ndarray:
    n = len(closes)
    if n == 0:
        return np.empty(0, dtype=np.float64)
    step = np.zeros(n, dtype=np.float64)
    if n > 1:
        diff = np.diff(closes)
        step[1:] = np.where(diff > 0, volumes[1:], np.where(diff < 0, -volumes[1:], 0.0))
    return np.cumsum(step)


def _cmf_series(highs: np.ndarray, lows: np.ndarray, closes: np.ndarray, volumes: np.ndarray, period: int = 20) -> np.ndarray:
    n = len(closes)
    cmf = np.zeros(n, dtype=np.float64)
    if n < period:
        return cmf
    hl = np.maximum(highs - lows, 1e-9)
    mfm = ((closes - lows) - (highs - closes)) / hl
    mfv = mfm * volumes
    cs_mfv = np.concatenate(([0.0], np.cumsum(mfv)))
    cs_vol = np.concatenate(([0.0], np.cumsum(volumes)))
    win_mfv = cs_mfv[period:] - cs_mfv[:-period]
    win_vol = cs_vol[period:] - cs_vol[:-period]
    valid = win_vol > 1e-9
    cmf[period - 1 :][valid] = win_mfv[valid] / win_vol[valid]
    return np.clip(cmf, -1.0, 1.0)


# ---------------------------------------------------------------------------
# Module 2: Mansfield RS vs NIFTY 50 + TTM Squeeze + Minervini VCP
# ---------------------------------------------------------------------------

def compute_mansfield_rs(
    closes: np.ndarray,
    dates: list[str],
    bench_closes: Optional[np.ndarray],
    bench_dates: Optional[list[str]],
) -> dict[str, Any]:
    if (
        bench_closes is None
        or bench_dates is None
        or len(closes) < 60
        or len(bench_closes) < 60
    ):
        return {
            "available": False,
            "benchmark": "NIFTY 50",
            "mansfield_rs_pct": None,
            "rs_slope_10d": None,
            "rs_rating": "N/A",
        }

    bench_map = {d: float(v) for d, v in zip(bench_dates, bench_closes) if v > 0}
    aligned_stock: list[float] = []
    aligned_bench: list[float] = []
    for d, c in zip(dates, closes):
        bc = bench_map.get(d)
        if bc is not None and bc > 0 and c > 0:
            aligned_stock.append(float(c))
            aligned_bench.append(bc)

    if len(aligned_stock) < 55:
        return {
            "available": False,
            "benchmark": "NIFTY 50",
            "mansfield_rs_pct": None,
            "rs_slope_10d": None,
            "rs_rating": "N/A",
        }

    s_arr = np.asarray(aligned_stock, dtype=np.float64)
    b_arr = np.asarray(aligned_bench, dtype=np.float64)
    ratio = (s_arr / b_arr) * 100.0
    base_win = min(200, max(50, int(len(ratio) * 0.75)))
    if len(ratio) <= base_win:
        base_win = len(ratio) // 2

    cs_ratio = np.concatenate(([0.0], np.cumsum(ratio)))
    rs_series: list[float] = []
    start_i = max(base_win - 1, len(ratio) - 25)
    for idx in range(start_i, len(ratio)):
        lo_i = max(0, idx - base_win + 1)
        sma_base = (cs_ratio[idx + 1] - cs_ratio[lo_i]) / (idx - lo_i + 1)
        if sma_base > 0:
            rs_series.append(((ratio[idx] / sma_base) - 1.0) * 100.0)

    if not rs_series:
        return {
            "available": False,
            "benchmark": "NIFTY 50",
            "mansfield_rs_pct": None,
            "rs_slope_10d": None,
            "rs_rating": "N/A",
        }

    mrs_now = rs_series[-1]
    mrs_10d = rs_series[-11] if len(rs_series) >= 11 else rs_series[0]
    slope_10d = mrs_now - mrs_10d

    if mrs_now >= 4.0 and slope_10d > 0:
        rating = "LEADER"
    elif mrs_now > 0 or slope_10d >= 1.5:
        rating = "OUTPERFORMING"
    elif mrs_now <= -4.0 and slope_10d < 0:
        rating = "LAGGARD"
    else:
        rating = "IN_LINE"

    return {
        "available": True,
        "benchmark": "NIFTY 50",
        "mansfield_rs_pct": round(mrs_now, 2),
        "rs_slope_10d": round(slope_10d, 2),
        "rs_rating": rating,
    }


def compute_squeeze_and_vcp(
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    volumes: np.ndarray,
) -> dict[str, Any]:
    """Compute TTM Volatility Squeeze + Momentum direction + Minervini VCP Tightness Score."""
    n = len(closes)
    if n < 30:
        return {
            "squeeze_on": False,
            "squeeze_fired": False,
            "squeeze_bars": 0,
            "momentum_dir": "FLAT",
            "vcp_score": 0,
            "tight_5d_range_pct": 0.0,
            "vol_dryup_ratio": 1.0,
            "pct_from_52w_high": 0.0,
        }

    period = 20
    prev_c = np.concatenate(([closes[0]], closes[:-1]))
    tr = np.maximum(
        highs - lows,
        np.maximum(np.abs(highs - prev_c), np.abs(lows - prev_c)),
    )
    ema20 = _ema_series(closes, period)
    atr20 = _ema_series(tr, period)

    squeeze_flags: list[bool] = []
    mom_vals: list[float] = []
    start_k = max(period, n - 25)
    for i in range(start_k, n):
        win_c = closes[i - period + 1 : i + 1]
        win_h = highs[i - period + 1 : i + 1]
        win_l = lows[i - period + 1 : i + 1]
        sma20 = float(np.mean(win_c))
        std20 = float(np.std(win_c))
        bb_hi = sma20 + 2.0 * std20
        bb_lo = sma20 - 2.0 * std20
        kc_hi = float(ema20[i]) + 1.5 * float(atr20[i])
        kc_lo = float(ema20[i]) - 1.5 * float(atr20[i])
        squeeze_flags.append(bool(bb_hi < kc_hi and bb_lo > kc_lo))

        donch_mid = 0.5 * (float(np.max(win_h)) + float(np.min(win_l)))
        mid_line = 0.5 * (donch_mid + sma20)
        mom_vals.append(float(closes[i]) - mid_line)

    squeeze_on = bool(squeeze_flags[-1]) if squeeze_flags else False
    squeeze_bars = 0
    for flg in reversed(squeeze_flags):
        if flg:
            squeeze_bars += 1
        else:
            break

    # Fired = not on today, but was on within last 3 bars
    squeeze_fired = bool((not squeeze_on) and any(squeeze_flags[-4:-1]))
    mom_now = mom_vals[-1] if mom_vals else 0.0
    mom_prev = mom_vals[-3] if len(mom_vals) >= 3 else mom_vals[0]
    if mom_now > 0 and mom_now >= mom_prev:
        mom_dir = "UP"
    elif mom_now < 0 and mom_now <= mom_prev:
        mom_dir = "DOWN"
    else:
        mom_dir = "UP" if mom_now > mom_prev else ("DOWN" if mom_now < mom_prev else "FLAT")

    # Minervini VCP Tightness Score (0-100)
    cur_c = float(closes[-1])
    w20_hi, w20_lo = float(np.max(highs[-20:])), float(np.min(lows[-20:]))
    w10_hi, w10_lo = float(np.max(highs[-10:])), float(np.min(lows[-10:]))
    w5_hi, w5_lo = float(np.max(highs[-5:])), float(np.min(lows[-5:]))

    r20 = (w20_hi - w20_lo) / cur_c * 100.0 if cur_c > 0 else 10.0
    r10 = (w10_hi - w10_lo) / cur_c * 100.0 if cur_c > 0 else 10.0
    r5 = (w5_hi - w5_lo) / cur_c * 100.0 if cur_c > 0 else 10.0

    vcp_pts = 0.0
    # Progressive volatility contraction: 20d > 10d > 5d
    if r10 < r20 * 0.88:
        vcp_pts += 25.0
    if r5 < r10 * 0.85:
        vcp_pts += 25.0
    # Very tight 5-day coil (<4.5%)
    if r5 <= 3.5:
        vcp_pts += 20.0
    elif r5 <= 5.5:
        vcp_pts += 10.0

    # Volume dry-up: last 10d vol < 50d avg vol
    vol_10 = float(np.mean(volumes[-10:])) if len(volumes) >= 10 else 0.0
    vol_50 = float(np.mean(volumes[-min(50, n) :])) if n > 0 else 0.0
    vol_dryup = (vol_10 / vol_50) if vol_50 > 0 else 1.0
    if vol_dryup <= 0.82:
        vcp_pts += 15.0
    elif vol_dryup <= 0.95:
        vcp_pts += 7.0

    # Stage-2 proximity to 52-week high & > 50/200 SMA
    hi_52w = float(np.max(highs[-min(252, n) :]))
    pct_from_hi = ((cur_c / hi_52w) - 1.0) * 100.0 if hi_52w > 0 else 0.0
    sma50 = float(np.mean(closes[-min(50, n) :]))
    if pct_from_hi >= -12.0 and cur_c >= sma50 * 0.98:
        vcp_pts += 15.0
    elif pct_from_hi >= -20.0:
        vcp_pts += 7.0

    return {
        "squeeze_on": squeeze_on,
        "squeeze_fired": squeeze_fired,
        "squeeze_bars": int(squeeze_bars),
        "momentum_dir": mom_dir,
        "vcp_score": int(round(min(100.0, vcp_pts))),
        "tight_5d_range_pct": round(r5, 2),
        "vol_dryup_ratio": round(vol_dryup, 2),
        "pct_from_52w_high": round(pct_from_hi, 2),
    }


# ---------------------------------------------------------------------------
# Module 3: RSI / OBV / CMF-20 Divergences
# ---------------------------------------------------------------------------

def compute_divergences(
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    volumes: np.ndarray,
) -> dict[str, Any]:
    n = len(closes)
    if n < 40:
        return {"bias": "NEUTRAL", "items": [], "cmf_20": 0.0, "rsi_14": 50.0}

    rsi = _rsi_series(closes, 14)
    obv = _obv_series(closes, volumes)
    cmf = _cmf_series(highs, lows, closes, volumes, 20)

    cmf_now = float(cmf[-1])
    rsi_now = float(rsi[-1])

    # Split last 36 bars into prior block [-36:-14] vs recent block [-14:]
    p_lo = lows[-36:-14]
    r_lo = lows[-14:]
    p_hi = highs[-36:-14]
    r_hi = highs[-14:]

    p_lo_idx = int(np.argmin(p_lo))
    r_lo_idx = int(np.argmin(r_lo))
    p_hi_idx = int(np.argmax(p_hi))
    r_hi_idx = int(np.argmax(r_hi))

    items: list[dict[str, str]] = []
    bull_pts = 0
    bear_pts = 0

    # Bullish divergences: lower or equal price low, higher indicator trough
    p_min_px = float(p_lo[p_lo_idx])
    r_min_px = float(r_lo[r_lo_idx])
    if p_min_px > 0 and r_min_px <= p_min_px * 1.012:
        p_rsi = float(rsi[-36 + p_lo_idx])
        r_rsi = float(rsi[-14 + r_lo_idx])
        if r_rsi >= p_rsi + 4.0 and r_rsi < 62.0:
            bull_pts += 1
            items.append({
                "indicator": "RSI",
                "direction": "BULLISH",
                "detail": f"Price lower low while RSI climbed {p_rsi:.0f}→{r_rsi:.0f}",
            })
        p_obv = float(obv[-36 + p_lo_idx])
        r_obv = float(obv[-14 + r_lo_idx])
        vol_scale = max(float(np.mean(volumes[-20:])), 1.0)
        if (r_obv - p_obv) > vol_scale * 0.5:
            bull_pts += 1
            items.append({
                "indicator": "OBV",
                "direction": "BULLISH",
                "detail": "Stealth accumulation: OBV making higher low vs price",
            })
        p_cmf = float(cmf[-36 + p_lo_idx])
        r_cmf = float(cmf[-14 + r_lo_idx])
        if r_cmf >= p_cmf + 0.08 and cmf_now > -0.05:
            bull_pts += 1
            items.append({
                "indicator": "CMF",
                "direction": "BULLISH",
                "detail": f"Chaikin Money Flow rising ({p_cmf:+.2f}→{r_cmf:+.2f})",
            })

    # Bearish divergences: higher or equal price high, lower indicator peak
    p_max_px = float(p_hi[p_hi_idx])
    r_max_px = float(r_hi[r_hi_idx])
    if p_max_px > 0 and r_max_px >= p_max_px * 0.988:
        p_rsi = float(rsi[-36 + p_hi_idx])
        r_rsi = float(rsi[-14 + r_hi_idx])
        if r_rsi <= p_rsi - 4.5 and p_rsi >= 58.0:
            bear_pts += 1
            items.append({
                "indicator": "RSI",
                "direction": "BEARISH",
                "detail": f"Price new high while RSI faded {p_rsi:.0f}→{r_rsi:.0f}",
            })
        p_obv = float(obv[-36 + p_hi_idx])
        r_obv = float(obv[-14 + r_hi_idx])
        vol_scale = max(float(np.mean(volumes[-20:])), 1.0)
        if (p_obv - r_obv) > vol_scale * 0.5:
            bear_pts += 1
            items.append({
                "indicator": "OBV",
                "direction": "BEARISH",
                "detail": "Distribution top: OBV dropping while price tested highs",
            })
        p_cmf = float(cmf[-36 + p_hi_idx])
        r_cmf = float(cmf[-14 + r_hi_idx])
        if r_cmf <= p_cmf - 0.08 and cmf_now < 0.08:
            bear_pts += 1
            items.append({
                "indicator": "CMF",
                "direction": "BEARISH",
                "detail": f"Money flow weakening ({p_cmf:+.2f}→{r_cmf:+.2f})",
            })

    bias = "BULLISH" if bull_pts > bear_pts else ("BEARISH" if bear_pts > bull_pts else "NEUTRAL")
    return {
        "bias": bias,
        "items": items[:4],
        "cmf_20": round(cmf_now, 3),
        "rsi_14": round(rsi_now, 1),
    }


# ---------------------------------------------------------------------------
# Module 4A: Pure-NumPy 4-State Gaussian HMM Regime Classifier
# ---------------------------------------------------------------------------

def fit_gaussian_hmm_regime(closes: np.ndarray) -> dict[str, Any]:
    """Fit a fast 4-state diagonal-Gaussian HMM on rolling 5D return & 10D volatility."""
    n = len(closes)
    if n < 70:
        ret_5 = (closes[-1] / closes[-6] - 1.0) * 100.0 if n >= 6 and closes[-6] > 0 else 0.0
        state = "MARKUP" if ret_5 > 1.5 else ("MARKDOWN" if ret_5 < -1.5 else "ACCUMULATION")
        return {
            "state": state,
            "confidence_pct": 55,
            "description": "Insufficient long history for full HMM; short-window regime inferred.",
        }

    tail = closes[-min(n, 360) :]
    log_c = np.log(np.maximum(tail, 1e-6))
    r1 = np.diff(log_c)
    # 5-day smoothed return and 10-day rolling realized volatility
    m = len(r1)
    if m < 25:
        return {"state": "ACCUMULATION", "confidence_pct": 50, "description": "Baseline range regime"}

    # 5-day smoothed return and 10-day rolling realized volatility (vectorized)
    r5_arr = (np.cumsum(np.insert(r1, 0, 0.0))[5:] - np.cumsum(np.insert(r1, 0, 0.0))[:-5]) * 100.0
    win10 = np.lib.stride_tricks.sliding_window_view(r1, 10)
    v10_arr = np.std(win10, axis=1) * 100.0 * math.sqrt(252.0)
    # Align at i in range(10, m): index in r5_arr is i-4, index in v10_arr is i-9 -> slice trailing m-10 items
    X = np.column_stack((r5_arr[6:], v10_arr[1:]))
    T = len(X)
    if T < 30:
        return {"state": "ACCUMULATION", "confidence_pct": 50, "description": "Range regime"}

    # Initialize K=4 centroids cleanly by return quartiles so EM is deterministic and fast
    K = 4
    q_idx = np.argsort(X[:, 0])
    means = np.zeros((K, 2), dtype=np.float64)
    vars_ = np.ones((K, 2), dtype=np.float64)
    chunk = max(1, T // K)
    for k in range(K):
        sl = q_idx[k * chunk : (k + 1) * chunk if k < K - 1 else T]
        means[k] = np.mean(X[sl], axis=0)
        vars_[k] = np.maximum(np.var(X[sl], axis=0), np.array([0.25, 4.0]))

    pi = np.full(K, 1.0 / K)
    A = np.full((K, K), 0.06 / (K - 1))
    np.fill_diagonal(A, 0.94)

    gamma = np.full((T, K), 1.0 / K)
    # 8 fast fully-vectorized diagonal-Gaussian EM iterations (~0.4ms)
    for _ in range(8):
        diff = X[:, None, :] - means[None, :, :]
        log_b = -0.5 * np.sum(np.log(2.0 * math.pi * vars_[None, :, :]) + (diff * diff) / vars_[None, :, :], axis=2)
        log_b = log_b + np.log(np.maximum(pi, 1e-6))[None, :]
        log_b -= np.max(log_b, axis=1, keepdims=True)
        gamma = np.exp(log_b) + 1e-12
        gamma /= np.sum(gamma, axis=1, keepdims=True)

        nk = np.sum(gamma, axis=0) + 1e-6
        pi = nk / np.sum(nk)
        means = (gamma.T @ X) / nk[:, None]
        diff2 = X[:, None, :] - means[None, :, :]
        vars_ = np.maximum(np.sum(gamma[:, :, None] * (diff2 * diff2), axis=0) / nk[:, None], np.array([0.25, 4.0]))

    # Single causal Markov forward filter using sticky transition prior (~0.6ms)
    diff = X[:, None, :] - means[None, :, :]
    log_b = -0.5 * np.sum(np.log(2.0 * math.pi * vars_[None, :, :]) + (diff * diff) / vars_[None, :, :], axis=2)
    log_b -= np.max(log_b, axis=1, keepdims=True)
    B = np.exp(log_b) + 1e-12
    alpha = pi * B[0]
    alpha /= np.sum(alpha) + 1e-15
    for t in range(1, T):
        alpha = (alpha @ A) * B[t]
        alpha /= np.sum(alpha) + 1e-15

    # Assign semantic Wyckoff-style regime names to the 4 states
    # Sort states by mean 5D return ascending: [lowest .. highest]
    order = np.argsort(means[:, 0])
    s_markdown = int(order[0])
    s_markup = int(order[-1])
    mid1, mid2 = int(order[1]), int(order[2])
    # Among middle two states: lower volatility -> ACCUMULATION, higher volatility -> DISTRIBUTION
    if vars_[mid1, 0] + vars_[mid1, 1] * 0.02 <= vars_[mid2, 0] + vars_[mid2, 1] * 0.02:
        s_accum, s_dist = mid1, mid2
    else:
        s_dist, s_accum = mid1, mid2

    label_map = {
        s_accum: "ACCUMULATION",
        s_markup: "MARKUP",
        s_dist: "DISTRIBUTION",
        s_markdown: "MARKDOWN",
    }
    desc_map = {
        "ACCUMULATION": "Low-volatility coiling / base-building regime (often precedes upside expansion)",
        "MARKUP": "Healthy positive-drift uptrend regime",
        "DISTRIBUTION": "Elevated-volatility sideways/topping regime (institutional supply watch)",
        "MARKDOWN": "Negative-drift downtrend regime (capital preservation prioritized)",
    }

    last_probs = alpha
    best_k = int(np.argmax(last_probs))
    state = label_map[best_k]
    conf = int(round(float(last_probs[best_k]) * 100.0))

    return {
        "state": state,
        "confidence_pct": max(30, min(99, conf)),
        "description": desc_map[state],
        "state_means_5d_pct": {
            label_map[k]: round(float(means[k, 0]), 2) for k in range(K)
        },
    }


# ---------------------------------------------------------------------------
# Module 4B: Walk-Forward L2-Logistic + State-Analog 5D/10D/20D Forecaster
# ---------------------------------------------------------------------------

def _build_feature_matrix(
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    volumes: np.ndarray,
) -> np.ndarray:
    """Build causal 7-feature matrix per bar t (shape N x 7) fully vectorized."""
    n = len(closes)
    X = np.zeros((n, 7), dtype=np.float64)
    if n <= 25:
        return X

    rsi = _rsi_series(closes, 14)
    cmf = _cmf_series(highs, lows, closes, volumes, 20)

    c_cs = np.concatenate(([0.0], np.cumsum(closes)))
    v_cs = np.concatenate(([0.0], np.cumsum(volumes)))

    t_idx = np.arange(25, n)
    c_t = closes[t_idx]
    valid_c = c_t > 0

    sma20 = (c_cs[t_idx + 1] - c_cs[t_idx - 19]) / 20.0
    lo50 = np.maximum(0, t_idx - 49)
    sma50 = (c_cs[t_idx + 1] - c_cs[lo50]) / (t_idx - lo50 + 1)

    win20 = np.lib.stride_tricks.sliding_window_view(closes, 20)[t_idx - 19]
    std20 = np.std(win20, axis=1)

    c_10 = closes[t_idx - 10]
    v_5 = (v_cs[t_idx + 1] - v_cs[t_idx - 4]) / 5.0
    v_20 = (v_cs[t_idx + 1] - v_cs[t_idx - 19]) / 20.0

    X[t_idx, 0] = np.where(valid_c, (rsi[t_idx] - 50.0) / 25.0, 0.0)
    X[t_idx, 1] = np.where(valid_c & (c_10 > 0), ((c_t / np.maximum(c_10, 1e-9)) - 1.0) * 10.0, 0.0)
    X[t_idx, 2] = np.where(valid_c & (sma20 > 0), ((c_t / np.maximum(sma20, 1e-9)) - 1.0) * 15.0, 0.0)
    X[t_idx, 3] = np.where(valid_c & (sma50 > 0), ((c_t / np.maximum(sma50, 1e-9)) - 1.0) * 10.0, 0.0)
    X[t_idx, 4] = np.where(valid_c & (v_20 > 0), np.log(np.clip(v_5 / np.maximum(v_20, 1e-9), 0.2, 5.0)), 0.0)
    X[t_idx, 5] = np.where(valid_c & (std20 > 1e-6), np.clip((c_t - sma20) / (2.0 * np.maximum(std20, 1e-9)), -2.0, 2.0), 0.0)
    X[t_idx, 6] = np.where(valid_c, cmf[t_idx] * 3.0, 0.0)

    return np.clip(X, -4.0, 4.0)


def _fit_logistic_l2(X: np.ndarray, y: np.ndarray, l2: float = 6.0) -> np.ndarray:
    """Fit damped Newton-Raphson L2 logistic weights w (bias + d features) in <0.5ms."""
    n, d = X.shape
    Xb = np.hstack([np.ones((n, 1), dtype=np.float64), X])
    w = np.zeros(d + 1, dtype=np.float64)
    reg = np.eye(d + 1, dtype=np.float64) * l2
    reg[0, 0] = 0.25  # tiny bias regularization
    for _ in range(7):
        z = np.clip(Xb @ w, -12.0, 12.0)
        p = 1.0 / (1.0 + np.exp(-z))
        grad = Xb.T @ (p - y) + reg @ w
        wt = np.maximum(p * (1.0 - p), 1e-4)
        H = (Xb.T * wt) @ Xb + reg
        try:
            step = np.linalg.solve(H, grad)
        except np.linalg.LinAlgError:
            break
        w -= step
        if float(np.max(np.abs(step))) < 1e-4:
            break
    return w


def _predict_horizon(
    X: np.ndarray,
    closes: np.ndarray,
    horizon: int,
    extra_log_odds: float = 0.0,
) -> dict[str, Any]:
    n = len(closes)
    start_t = 50
    end_t = n - horizon - 1
    if end_t - start_t < 30:
        # Lightweight fallback when <85 bars exist
        base_p = 50.0 + math.tanh(extra_log_odds * 0.5) * 18.0
        p_up = int(round(max(20.0, min(80.0, base_p))))
        return {
            "horizon_days": horizon,
            "prob_up": p_up,
            "prob_down": 100 - p_up,
            "expected_median_pct": round((p_up - 50) * 0.12, 2),
            "range_p25_pct": round(-1.5 - horizon * 0.12, 2),
            "range_p75_pct": round(1.5 + horizon * 0.15, 2),
        }

    idx = np.arange(start_t, end_t + 1)
    idx = idx[closes[idx] > 0]
    if len(idx) < 30:
        base_p = 50.0 + math.tanh(extra_log_odds * 0.5) * 18.0
        p_up = int(round(max(20.0, min(80.0, base_p))))
        return {
            "horizon_days": horizon,
            "prob_up": p_up,
            "prob_down": 100 - p_up,
            "expected_median_pct": round((p_up - 50) * 0.12, 2),
            "range_p25_pct": round(-1.5 - horizon * 0.12, 2),
            "range_p75_pct": round(1.5 + horizon * 0.15, 2),
        }
    X_tr = X[idx]
    fut_rets = (closes[idx + horizon] / closes[idx] - 1.0) * 100.0
    y_tr = (fut_rets > 0.0).astype(np.float64)

    # Fit L2 logistic regression on strictly historical bars
    w = _fit_logistic_l2(X_tr, y_tr, l2=8.0)
    x_now = np.concatenate(([1.0], X[-1]))
    logit_lr = float(np.clip(x_now @ w, -2.5, 2.5))
    prob_lr = 1.0 / (1.0 + math.exp(-logit_lr))

    # Historical State Analogs (40 nearest trailing states in normalized feature space)
    dists = np.linalg.norm(X_tr - X[-1], axis=1)
    k_analogs = min(40, len(dists))
    top_idx = np.argpartition(dists, k_analogs - 1)[:k_analogs]
    analog_rets = fut_rets[top_idx]
    prob_analog = float(np.mean(analog_rets > 0.0))

    # Blend logistic (55%) + state-analog (45%) + non-price edge log-odds (Delivery/RS/Squeeze/Div/SMC)
    blended_p = 0.55 * prob_lr + 0.45 * prob_analog
    blended_p = max(0.08, min(0.92, blended_p))
    base_logit = math.log(blended_p / (1.0 - blended_p)) + extra_log_odds
    final_p = 1.0 / (1.0 + math.exp(-max(-2.2, min(2.2, base_logit))))

    prob_up = int(round(max(16.0, min(84.0, final_p * 100.0))))
    prob_down = 100 - prob_up

    p25 = float(np.percentile(analog_rets, 25))
    med = float(np.percentile(analog_rets, 50))
    p75 = float(np.percentile(analog_rets, 75))

    return {
        "horizon_days": horizon,
        "prob_up": prob_up,
        "prob_down": prob_down,
        "expected_median_pct": round(med, 2),
        "range_p25_pct": round(p25, 2),
        "range_p75_pct": round(p75, 2),
    }


def _compute_walk_forward_accuracy(X: np.ndarray, closes: np.ndarray, horizon: int = 10) -> dict[str, Any]:
    """Strictly causal expanding walk-forward accuracy check on trailing bars."""
    n = len(closes)
    min_train_end = 110
    if n < min_train_end + horizon + 25:
        return {"accuracy_10d_pct": None, "sample_count": 0}

    eval_points = list(range(max(min_train_end, n - 180), n - horizon, 5))
    if len(eval_points) < 6:
        return {"accuracy_10d_pct": None, "sample_count": 0}

    # Re-train logistic model once per 4 eval points (~5 fits total, <2ms)
    hits = 0
    total = 0
    w = None
    for i, t in enumerate(eval_points):
        train_end = t - horizon
        if train_end <= 60:
            continue
        if w is None or i % 4 == 0:
            tr_idx = np.arange(50, train_end + 1)
            y_tr = (closes[tr_idx + horizon] > closes[tr_idx]).astype(np.float64)
            w = _fit_logistic_l2(X[tr_idx], y_tr, l2=8.0)

        x_t = np.concatenate(([1.0], X[t]))
        p_t = 1.0 / (1.0 + math.exp(-float(np.clip(x_t @ w, -4.0, 4.0))))
        if 0.48 <= p_t <= 0.52:
            continue  # abstain on pure coin-flips
        actual_up = float(closes[t + horizon]) > float(closes[t])
        pred_up = p_t > 0.5
        if pred_up == actual_up:
            hits += 1
        total += 1

    if total < 4:
        return {"accuracy_10d_pct": None, "sample_count": total}
    return {
        "accuracy_10d_pct": round(hits / total * 100.0, 1),
        "sample_count": total,
    }


# ---------------------------------------------------------------------------
# Full Prediction Assembler
# ---------------------------------------------------------------------------

def evaluate_swing_arrays(
    symbol: str,
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    volumes: np.ndarray,
    dates: list[str],
    *,
    bench_closes: Optional[np.ndarray] = None,
    bench_dates: Optional[list[str]] = None,
    delivery_data: Optional[dict[str, Any]] = None,
    ml_v2_override: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    clean = _clean_sym(symbol)
    n = len(closes)
    cur_price = round(float(closes[-1]), 2) if n > 0 else 0.0
    as_of = dates[-1] if dates else None

    if delivery_data is None:
        delivery_data = get_delivery_metrics(clean) or {"available": False, "accumulation_tag": "UNAVAILABLE"}

    rs = compute_mansfield_rs(closes, dates, bench_closes, bench_dates)
    compression = compute_squeeze_and_vcp(highs, lows, closes, volumes)
    divs = compute_divergences(highs, lows, closes, volumes)
    smc = analyze_smc_structure(opens, highs, lows, closes, timestamps=dates)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
    hmm = fit_gaussian_hmm_regime(closes)

    # Aggregate directional prior log-odds from the 4 edge modules
    edge_odds = 0.0
    drivers: list[str] = []
    warnings: list[str] = []

    d_tag = delivery_data.get("accumulation_tag")
    d_z = _safe_float(delivery_data.get("deliv_qty_zscore"), 0.0)
    if d_tag == "SILENT_ACCUMULATION":
        edge_odds += 0.35
        drivers.append(f"Silent Accumulation (+{d_z:.1f}σ Deliv)")
    elif d_tag == "HIGH_DELIV_BREAKOUT":
        edge_odds += 0.30
        drivers.append(f"High-Deliv Breakout ({delivery_data.get('latest_deliv_pct', 0):.0f}%)")
    elif d_tag == "DISTRIBUTION_WARNING":
        edge_odds -= 0.40
        drivers.append(f"Distribution Spike (+{d_z:.1f}σ)")
        warnings.append(f"High-delivery distribution spike (+{d_z:.1f}σ on weak price)")

    if rs.get("available"):
        mrs = _safe_float(rs.get("mansfield_rs_pct"), 0.0)
        slope = _safe_float(rs.get("rs_slope_10d"), 0.0)
        if mrs >= 3.0 and slope > 0:
            edge_odds += 0.25
            drivers.append(f"RS Leader ({mrs:+.1f}% vs NIFTY)")
        elif mrs <= -4.0 and slope < 0:
            edge_odds -= 0.25
            drivers.append(f"RS Laggard ({mrs:+.1f}%)")
            warnings.append(f"Underperforming NIFTY 50 (Mansfield RS {mrs:+.1f}%)")

    sq_on = bool(compression.get("squeeze_on"))
    sq_fired = bool(compression.get("squeeze_fired"))
    mom_dir = str(compression.get("momentum_dir") or "FLAT")
    vcp_score = int(compression.get("vcp_score") or 0)
    if sq_on:
        drivers.append(f"TTM Squeeze ({compression.get('squeeze_bars', 1)}d · {mom_dir})")
        edge_odds += 0.18 if mom_dir == "UP" else (-0.18 if mom_dir == "DOWN" else 0.0)
    elif sq_fired:
        drivers.append(f"Squeeze Fired ({mom_dir})")
        edge_odds += 0.25 if mom_dir == "UP" else (-0.25 if mom_dir == "DOWN" else 0.0)
    if vcp_score >= 65:
        drivers.append(f"VCP Tight ({vcp_score}/100)")
        edge_odds += 0.15

    div_bias = divs.get("bias")
    if div_bias == "BULLISH":
        edge_odds += 0.32
        names = "/".join(x["indicator"] for x in divs.get("items", []) if x["direction"] == "BULLISH")
        drivers.append(f"Bullish {names or 'OBV'} Div")
    elif div_bias == "BEARISH":
        edge_odds -= 0.35
        names = "/".join(x["indicator"] for x in divs.get("items", []) if x["direction"] == "BEARISH")
        drivers.append(f"Bearish {names or 'RSI'} Div")
        warnings.append(f"Bearish {names or 'RSI/OBV'} divergence detected")

    smc_event = smc.get("latest_bos_choch")
    sweep = smc.get("liquidity_sweep")
    if smc_event in ("BULL_CHOCH", "BULL_BOS"):
        edge_odds += 0.22 if smc_event == "BULL_CHOCH" else 0.12
        drivers.append("Bull CHoCH" if smc_event == "BULL_CHOCH" else "Bull BOS")
    elif smc_event in ("BEAR_CHOCH", "BEAR_BOS"):
        edge_odds -= 0.22 if smc_event == "BEAR_CHOCH" else 0.12
        drivers.append("Bear CHoCH" if smc_event == "BEAR_CHOCH" else "Bear BOS")
        if smc_event == "BEAR_CHOCH":
            warnings.append("Daily Bearish CHoCH structure break")
    if sweep and sweep.get("type") == "BULL_SWEEP":
        edge_odds += 0.20
        drivers.append("Bull Liquidity Sweep")
    elif sweep and sweep.get("type") == "BEAR_SWEEP":
        edge_odds -= 0.20
        warnings.append("Bearish Liquidity Sweep (stop hunt above swing high)")

    hmm_state = hmm.get("state")
    if hmm_state == "ACCUMULATION":
        edge_odds += 0.12
    elif hmm_state == "MARKUP":
        edge_odds += 0.15
    elif hmm_state == "DISTRIBUTION":
        edge_odds -= 0.15
        warnings.append("HMM Regime shifted to Distribution")
    elif hmm_state == "MARKDOWN":
        edge_odds -= 0.22
        warnings.append("HMM Regime in Markdown downtrend")

    X = _build_feature_matrix(highs, lows, closes, volumes)
    d5 = _predict_horizon(X, closes, 5, extra_log_odds=edge_odds * 0.90)
    d10 = _predict_horizon(X, closes, 10, extra_log_odds=edge_odds)
    d20 = _predict_horizon(X, closes, 20, extra_log_odds=edge_odds * 0.85)
    wf = _compute_walk_forward_accuracy(X, closes, horizon=10)

    # Blend Cross-Sectional LightGBM v2 + Isotonic calibration when trained & available
    ml_v2 = ml_v2_override
    if ml_v2 is None and n >= 65:
        try:
            from backend.swing_ml import predict_batch_ml_v2
            ml_v2 = predict_batch_ml_v2({clean: (highs, lows, closes, volumes, dates)}).get(clean)
        except Exception:
            ml_v2 = None

    model_version = "logistic_v1"
    if isinstance(ml_v2, dict) and ml_v2.get("prob_up_10d") is not None:
        model_version = "lgbm_v2"
        # Institutional delivery / SMC / divergence edge adjustment on top of LightGBM v2
        edge_pts = max(-6.0, min(6.0, edge_odds * 6.0))
        for hk, mk in (("d5", "prob_up_5d"), ("d10", "prob_up_10d"), ("d20", "prob_up_20d")):
            hz = locals()[hk]
            v2_p = float(ml_v2[mk])
            v1_p = float(hz["prob_up"])
            blended = round(max(16.0, min(84.0, 0.72 * v2_p + 0.28 * v1_p + edge_pts * 0.35)))
            hz["prob_up"] = int(blended)
            hz["prob_down"] = int(100 - blended)
            hz["v2_lgbm_prob_up"] = round(v2_p, 1)

        oos_bm = ml_v2.get("oos_benchmark") or {}
        wf["model_version"] = "lgbm_v2"
        wf["cross_sectional_oos_all_pct"] = oos_bm.get("all_bar_accuracy_pct")
        wf["cross_sectional_oos_top10_pct"] = oos_bm.get("top_10_win_rate_pct")
        wf["cross_sectional_oos_bot10_down_pct"] = oos_bm.get("bottom_10_down_rate_pct")
        wf["tb_top10_win_rate_pct"] = oos_bm.get("tb_top_10_win_rate_pct")
        wf["tb_top10_expectancy_r"] = oos_bm.get("tb_top_10_expectancy_r")
        wf["brier_score"] = oos_bm.get("brier_score")
        wf["oos_samples"] = oos_bm.get("oos_samples")

        triple_barrier = {
            "prob_target_first": ml_v2["prob_triple_barrier"],
            "target_price": ml_v2["target_price"],
            "stop_price": ml_v2["stop_price"],
            "target_pct": ml_v2["target_pct"],
            "stop_pct": ml_v2["stop_pct"],
            "atr_14": ml_v2["atr_14"],
            "expected_r": ml_v2["expected_r"],
            "horizon_days": 12,
        }
    else:
        # Clean ATR fallback for Triple-Barrier levels when v2 artifact isn't present
        if n >= 15:
            tr_a = np.maximum(
                highs[-14:] - lows[-14:],
                np.maximum(np.abs(highs[-14:] - closes[-15:-1]), np.abs(lows[-14:] - closes[-15:-1])),
            )
            atr_val = float(np.mean(tr_a))
        else:
            atr_val = cur_price * 0.015
        atr_val = max(atr_val, cur_price * 0.008)
        tgt_px = round(cur_price + 2.0 * atr_val, 2)
        stp_px = round(max(0.05, cur_price - 1.2 * atr_val), 2)
        tb_p = max(20.0, min(70.0, round(float(d10["prob_up"]) * 0.78, 1)))
        exp_r = round((tb_p / 100.0) * (2.0 / 1.2) - (1.0 - tb_p / 100.0), 2)
        triple_barrier = {
            "prob_target_first": tb_p,
            "target_price": tgt_px,
            "stop_price": stp_px,
            "target_pct": round((tgt_px / cur_price - 1.0) * 100.0, 2) if cur_price > 0 else 0.0,
            "stop_pct": round((stp_px / cur_price - 1.0) * 100.0, 2) if cur_price > 0 else 0.0,
            "atr_14": round(atr_val, 2),
            "expected_r": exp_r,
            "horizon_days": 12,
        }

    if d10["prob_down"] >= 62:
        warnings.append(f"10D Downside probability elevated ({d10['prob_down']}%)")

    # Determine clean headline directional bias first, then ensure Triple-Barrier aligns with direction
    p10 = d10["prob_up"]
    if p10 >= 66:
        forecast_bias = "STRONG UP"
    elif p10 >= 56:
        forecast_bias = "UP"
    elif p10 <= 34:
        forecast_bias = "STRONG DOWN"
    elif p10 <= 44:
        forecast_bias = "DOWN"
    else:
        forecast_bias = "NEUTRAL"

    if forecast_bias in ("DOWN", "STRONG DOWN") and float(triple_barrier.get("target_price") or 0) > cur_price:
        atr_tb = float(triple_barrier.get("atr_14") or max(cur_price * 0.015, cur_price * 0.008))
        tgt_px_b = round(max(0.05, cur_price - 2.0 * atr_tb), 2)
        stp_px_b = round(cur_price + 1.2 * atr_tb, 2)
        prob_bear_first = max(20.0, min(75.0, round(float(d10["prob_down"]) * 0.78, 1)))
        exp_r_b = round((prob_bear_first / 100.0) * (2.0 / 1.2) - (1.0 - prob_bear_first / 100.0), 2)
        triple_barrier["target_price"] = tgt_px_b
        triple_barrier["stop_price"] = stp_px_b
        triple_barrier["target_pct"] = round((tgt_px_b / cur_price - 1.0) * 100.0, 2) if cur_price > 0 else 0.0
        triple_barrier["stop_pct"] = round((stp_px_b / cur_price - 1.0) * 100.0, 2) if cur_price > 0 else 0.0
        triple_barrier["prob_target_first"] = prob_bear_first
        triple_barrier["expected_r"] = exp_r_b
    elif p10 <= 44:
        forecast_bias = "DOWN"
    else:
        forecast_bias = "NEUTRAL"

    is_pre_move = bool(
        sq_on
        or sq_fired
        or vcp_score >= 70
        or d_tag in ("SILENT_ACCUMULATION", "HIGH_DELIV_BREAKOUT")
        or (div_bias in ("BULLISH", "BEARISH") and len(divs.get("items") or []) >= 2)
        or (sweep is not None and int(sweep.get("age_bars") or 99) <= 4)
    )

    try:
        from backend.swing_ml import classify_conviction_tier
        conviction_tier = classify_conviction_tier(
            float(p10),
            prob_triple_barrier=float(triple_barrier["prob_target_first"]),
            is_pre_move=is_pre_move,
            expected_r=float(triple_barrier["expected_r"]),
        )
    except Exception:
        conviction_tier = "MODERATE UP" if p10 >= 54 else ("MODERATE DOWN" if p10 <= 46 else "NO EDGE / SKIP")

    if forecast_bias in ("STRONG UP", "UP"):
        advance_signal = f"{conviction_tier} ({p10}% 10D Up) — {', '.join(drivers[:3]) or hmm_state}"
    elif forecast_bias in ("STRONG DOWN", "DOWN"):
        advance_signal = f"{conviction_tier} ({d10['prob_down']}% 10D Down) — {', '.join(drivers[:3]) or hmm_state}"
    else:
        advance_signal = f"{conviction_tier} ({p10}% 10D Up) — {', '.join(drivers[:3]) or hmm_state}"

    return {
        "symbol": normalize_ticker(clean),
        "ticker": clean,
        "as_of_date": as_of,
        "price": cur_price,
        "model_version": model_version,
        "conviction_tier": conviction_tier,
        "forecast_bias": forecast_bias,
        "is_pre_move": is_pre_move,
        "advance_signal": advance_signal,
        "early_drivers": drivers[:5],
        "early_warnings": warnings[:4],
        "horizons": {"d5": d5, "d10": d10, "d20": d20},
        "triple_barrier": triple_barrier,
        "walk_forward": wf,
        "hmm_regime": hmm,
        "delivery": delivery_data,
        "relative_strength": rs,
        "compression": compression,
        "divergences": divs,
        "smc_structure": smc,
    }


def to_compact_swing_summary(full: dict[str, Any]) -> dict[str, Any]:
    """Return lightweight payload suitable for universe tables & portfolio holdings."""
    h = full.get("horizons") or {}
    d5 = h.get("d5") or {}
    d10 = h.get("d10") or {}
    d20 = h.get("d20") or {}
    comp = full.get("compression") or {}
    deliv = full.get("delivery") or {}
    rs = full.get("relative_strength") or {}
    divs = full.get("divergences") or {}
    smc = full.get("smc_structure") or {}
    hmm = full.get("hmm_regime") or {}
    wf = full.get("walk_forward") or {}
    tb = full.get("triple_barrier") or {}

    return {
        "model_version": full.get("model_version") or "logistic_v1",
        "conviction_tier": full.get("conviction_tier") or "NO EDGE / SKIP",
        "forecast_bias": full.get("forecast_bias"),
        "is_pre_move": bool(full.get("is_pre_move")),
        "advance_signal": full.get("advance_signal"),
        "early_drivers": full.get("early_drivers") or [],
        "early_warnings": full.get("early_warnings") or [],
        "prob_up_5d": d5.get("prob_up"),
        "prob_up_10d": d10.get("prob_up"),
        "prob_up_20d": d20.get("prob_up"),
        "expected_10d_median_pct": d10.get("expected_median_pct"),
        "expected_10d_range": [d10.get("range_p25_pct"), d10.get("range_p75_pct")],
        "triple_barrier": tb,
        "wf_accuracy_10d_pct": wf.get("accuracy_10d_pct"),
        "oos_top10_win_pct": wf.get("cross_sectional_oos_top10_pct"),
        "hmm_state": hmm.get("state"),
        "hmm_confidence_pct": hmm.get("confidence_pct"),
        "deliv_pct": deliv.get("latest_deliv_pct"),
        "deliv_zscore": deliv.get("deliv_qty_zscore"),
        "accumulation_tag": deliv.get("accumulation_tag"),
        "mansfield_rs_pct": rs.get("mansfield_rs_pct"),
        "rs_rating": rs.get("rs_rating"),
        "squeeze_on": bool(comp.get("squeeze_on")),
        "squeeze_fired": bool(comp.get("squeeze_fired")),
        "momentum_dir": comp.get("momentum_dir"),
        "vcp_score": comp.get("vcp_score"),
        "divergence_bias": divs.get("bias"),
        "smc_bias": smc.get("smc_bias"),
        "latest_bos_choch": smc.get("latest_bos_choch"),
    }


def predict_symbol_move(symbol: str, *, hist=None, force_refresh: bool = False) -> dict[str, Any]:
    """Single-symbol full Cash Equity Move Prediction (cached briefly via fast_store)."""
    clean = _clean_sym(symbol)
    norm = normalize_ticker(clean)
    cache_key = f"swing:pred:v2:{clean}"
    if hist is None and not force_refresh and not os.environ.get("PYTEST_CURRENT_TEST"):
        cached = fast_get(cache_key)
        if isinstance(cached, dict) and cached.get("ticker") == clean:
            return cached

    if hist is not None:
        o, h, l, c, v, dates = _df_to_arrays(hist)
        bench_rows = _load_cached_ohlcv_batch(["^NSEI"]).get("^NSEI")
    else:
        batch = _load_cached_ohlcv_batch([norm])
        rows = batch.get(norm)
        bench_rows = batch.get("^NSEI")
        if rows:
            o, h, l, c, v, dates = _rows_to_arrays(rows)
        else:
            from backend.market_cache import get_history
            df = get_history(norm, period="2y")
            if df is None or df.empty or len(df) < 35:
                df = get_history(norm, period="1y")
            o, h, l, c, v, dates = _df_to_arrays(df)
        if bench_rows is None and not os.environ.get("PYTEST_CURRENT_TEST"):
            try:
                from backend.market_cache import get_history
                bdf = get_history("^NSEI", period="2y")
                if bdf is not None and not bdf.empty:
                    _, _, _, bc, _, bd = _df_to_arrays(bdf)
                    bench_rows = list(zip(bd, bc))
            except Exception:
                bench_rows = None

    if len(c) < 25:
        return {"error": f"Insufficient price history for {norm}", "ticker": clean, "symbol": norm}

    if bench_rows and isinstance(bench_rows[0], tuple):
        bench_dates = [x[0] for x in bench_rows]
        bench_closes = np.asarray([x[1] for x in bench_rows], dtype=np.float64)
    elif bench_rows:
        _, _, _, bench_closes, _, bench_dates = _rows_to_arrays(bench_rows)
    else:
        bench_closes, bench_dates = None, None

    payload = evaluate_swing_arrays(
        clean, o, h, l, c, v, dates,
        bench_closes=bench_closes,
        bench_dates=bench_dates,
    )
    if hist is None and not os.environ.get("PYTEST_CURRENT_TEST"):
        try:
            fast_set(cache_key, payload, ttl_seconds=600)
        except Exception:
            pass
        try:
            from backend.swing_ml import record_swing_predictions
            record_swing_predictions([payload])
        except Exception:
            pass
    return payload


def enrich_universe_with_swing_predictions(by_ticker: dict[str, dict], *, force_refresh: bool = False) -> dict[str, Any]:
    """Batch-enrich recommender/portfolio dicts with compact swing_forecast (cached in fast_store)."""
    tickers = [str(k).upper() for k in by_ticker.keys() if k]
    if not tickers:
        return {"enabled": True, "enriched_count": 0}

    use_cache = not os.environ.get("PYTEST_CURRENT_TEST")
    enriched = 0
    pre_move_count = 0
    model_version = "logistic_v1"
    uncached: list[str] = []

    if use_cache and not force_refresh:
        for tkr in tickers:
            cached = fast_get(f"swing:compact:v2:{_clean_sym(tkr)}")
            if isinstance(cached, dict) and cached.get("prob_up_10d") is not None:
                item = by_ticker.get(tkr)
                if item is not None:
                    item["swing_forecast"] = cached
                    enriched += 1
                    if cached.get("model_version") == "lgbm_v2":
                        model_version = "lgbm_v2"
                    if cached.get("is_pre_move"):
                        pre_move_count += 1
                continue
            uncached.append(tkr)
    else:
        uncached = tickers

    if not uncached:
        return {
            "enabled": True,
            "model_version": model_version,
            "enriched_count": enriched,
            "pre_move_count": pre_move_count,
            "delivery_matched": enriched,
        }

    rows_by_sym = _load_cached_ohlcv_batch(uncached)
    bench_rows = rows_by_sym.get("^NSEI")
    if bench_rows:
        _, _, _, bench_closes, _, bench_dates = _rows_to_arrays(bench_rows)
    else:
        bench_closes, bench_dates = None, None

    deliv_map = get_delivery_metrics_batch(uncached)

    # Pre-decode OHLCV arrays once per ticker so LightGBM v2 cross-sectional batching has exact universe ranks
    decoded_arrays: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, list[str]]] = {}
    ml_input: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, list[str]]] = {}
    for tkr in uncached:
        norm = normalize_ticker(tkr)
        rows = rows_by_sym.get(norm)
        if not rows or len(rows) < 35:
            continue
        o, h, l, c, v, dates = _rows_to_arrays(rows)
        if len(c) < 35:
            continue
        decoded_arrays[tkr] = (o, h, l, c, v, dates)
        ml_input[_clean_sym(tkr)] = (h, l, c, v, dates)

    ml_v2_map: dict[str, dict[str, Any]] = {}
    if ml_input:
        try:
            from backend.swing_ml import predict_batch_ml_v2
            ml_v2_map = predict_batch_ml_v2(ml_input)
            if ml_v2_map:
                model_version = "lgbm_v2"
        except Exception:
            ml_v2_map = {}

    def _run_one(tkr: str) -> tuple[str, Optional[dict[str, Any]], Optional[dict[str, Any]]]:
        arrs = decoded_arrays.get(tkr)
        if not arrs:
            return tkr, None, None
        o, h, l, c, v, dates = arrs
        clean = _clean_sym(tkr)
        full = evaluate_swing_arrays(
            tkr, o, h, l, c, v, dates,
            bench_closes=bench_closes,
            bench_dates=bench_dates,
            delivery_data=deliv_map.get(clean) or {"available": False, "accumulation_tag": "UNAVAILABLE"},
            ml_v2_override=ml_v2_map.get(clean),
        )
        return tkr, to_compact_swing_summary(full), full

    full_to_record: list[dict[str, Any]] = []
    cache_batch: dict[str, Any] = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        for tkr, summary, full in pool.map(_run_one, uncached):
            if summary is None:
                continue
            if use_cache:
                cache_batch[f"swing:compact:v2:{_clean_sym(tkr)}"] = summary
            if full is not None:
                full_to_record.append(full)
            item = by_ticker.get(tkr)
            if item is not None:
                item["swing_forecast"] = summary
                enriched += 1
                if summary.get("is_pre_move"):
                    pre_move_count += 1

    if use_cache and cache_batch:
        try:
            from backend.fast_store import fast_set_many
            fast_set_many(cache_batch, ttl_seconds=600)
        except Exception:
            pass

    if use_cache and full_to_record:
        try:
            from backend.swing_ml import record_swing_predictions
            record_swing_predictions(full_to_record)
        except Exception:
            pass

    return {
        "enabled": True,
        "model_version": model_version,
        "enriched_count": enriched,
        "pre_move_count": pre_move_count,
        "delivery_matched": len(deliv_map),
    }
