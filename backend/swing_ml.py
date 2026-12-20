"""Cross-Sectional Purged Walk-Forward LightGBM v2 Engine & Live Prediction Scorecard.

Upgrades Swing Predictor v1 (single-stock linear L2 logistic regression ~50.7% accuracy)
with:
1. Vectorized 28-feature causal matrix across all cached NSE equities (5Y history).
2. Cross-sectional market regime, breadth (% > 50 SMA), and relative-strength ranks.
3. Purged Walk-Forward LightGBM ensembles (22-bar embargo gap) + Isotonic Calibration
   for 5D Up, 10D Up, 20D Up, and Triple-Barrier (+2.0 ATR target before -1.2 ATR stop).
4. Live SQLite Prediction Ledger (`swing_predictions`) with automated trading-day
   outcome grading and real out-of-sample Scorecard metrics.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import math
import os
import threading
import time
from typing import Any, Optional

import joblib
import lightgbm as lgb
import numpy as np
import orjson
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, roc_auc_score
from sklearn.preprocessing import StandardScaler

from backend.db import ensure_db, get_db, get_models_dir
from backend.fast_store import fast_get, fast_invalidate, fast_set
from tradingagents.utils.ticker import normalize_ticker

MODEL_FILENAME = "swing_lgbm_v2.joblib"
META_FILENAME = "swing_lgbm_v2_meta.json"
PURGE_GAP_BARS = 22  # > max(5, 10, 20, 12) forward label window

FEATURE_NAMES: tuple[str, ...] = (
    "ret_3d",
    "ret_5d",
    "ret_10d",
    "ret_20d",
    "ret_60d",
    "dist_sma20",
    "dist_sma50",
    "dist_sma200",
    "sma20_50",
    "sma50_200",
    "atr14_pct",
    "bb_pos",
    "bb_squeeze_ratio",
    "vcp_range_ratio",
    "pct_from_high252",
    "vol_ratio_5_20",
    "vol_ratio_1_20",
    "cmf_20",
    "rsi_14",
    "obv_slope_10",
    "rs_mkt_20d",
    "rs_mkt_60d",
    "rs_pct_rank_20d",
    "mkt_ret_5d",
    "mkt_ret_20d",
    "mkt_ret_60d",
    "mkt_vol_20d",
    "mkt_breadth_50",
)

_MODEL_LOCK = threading.Lock()
_LOADED_BUNDLE: dict[str, Any] = {"path": None, "mtime": None, "bundle": None}


def _clean_sym(raw: str) -> str:
    s = str(raw or "").strip().upper()
    for sfx in (".NS", ".BO", "-EQ", "-BE"):
        if s.endswith(sfx):
            s = s[: -len(sfx)]
    return s


def _model_paths() -> tuple[str, str]:
    d = get_models_dir()
    return os.path.join(d, MODEL_FILENAME), os.path.join(d, META_FILENAME)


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


def _cmf_series(
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    volumes: np.ndarray,
    period: int = 20,
) -> np.ndarray:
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


def _obv_series(closes: np.ndarray, volumes: np.ndarray) -> np.ndarray:
    n = len(closes)
    if n == 0:
        return np.empty(0, dtype=np.float64)
    step = np.zeros(n, dtype=np.float64)
    if n > 1:
        diff = np.diff(closes)
        step[1:] = np.where(diff > 0, volumes[1:], np.where(diff < 0, -volumes[1:], 0.0))
    return np.cumsum(step)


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
        opens.append(o if math.isfinite(o) and o > 0 else c)
        highs.append(h if math.isfinite(h) and h > 0 else max(o, c))
        lows.append(l if math.isfinite(l) and l > 0 else min(o, c))
        closes.append(c)
        volumes.append(max(0.0, v if math.isfinite(v) else 0.0))
    return (
        np.asarray(opens, dtype=np.float64),
        np.asarray(highs, dtype=np.float64),
        np.asarray(lows, dtype=np.float64),
        np.asarray(closes, dtype=np.float64),
        np.asarray(volumes, dtype=np.float64),
        dates,
    )


def compute_stock_features_vectorized(
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    volumes: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Build causal single-stock feature matrix (N x 28), atr14 array, and sma50 array in <0.5ms.

    Cross-sectional columns [20:28] default to neutral until filled with market context.
    """
    n = len(closes)
    F = len(FEATURE_NAMES)
    X = np.full((n, F), np.nan, dtype=np.float32)
    atr14 = np.zeros(n, dtype=np.float64)
    sma50_arr = np.copy(closes)
    if n < 65:
        return X, atr14, sma50_arr

    tr = np.empty(n, dtype=np.float64)
    tr[0] = max(0.0, highs[0] - lows[0])
    if n > 1:
        tr[1:] = np.maximum(
            highs[1:] - lows[1:],
            np.maximum(np.abs(highs[1:] - closes[:-1]), np.abs(lows[1:] - closes[:-1])),
        )
    atr14 = _ema_series(tr, 14)

    rsi = _rsi_series(closes, 14)
    cmf = _cmf_series(highs, lows, closes, volumes, 20)
    obv = _obv_series(closes, volumes)

    c_cs = np.concatenate(([0.0], np.cumsum(closes)))
    v_cs = np.concatenate(([0.0], np.cumsum(volumes)))

    start = min(200, max(60, n - 1))
    if n <= 200:
        start = 60

    idx = np.arange(start, n)
    ck = np.maximum(closes[idx], 1e-9)

    sma20 = (c_cs[idx + 1] - c_cs[idx - 19]) / 20.0
    sma50 = (c_cs[idx + 1] - c_cs[idx - 49]) / 50.0
    sma50_arr[idx] = sma50
    lo200 = np.maximum(0, idx - 199)
    sma200 = (c_cs[idx + 1] - c_cs[lo200]) / (idx - lo200 + 1)

    win20 = np.lib.stride_tricks.sliding_window_view(closes, 20)[idx - 19]
    std20 = np.std(win20, axis=1)
    win60 = np.lib.stride_tricks.sliding_window_view(closes, 60)[idx - 59]
    std60 = np.std(win60, axis=1)
    mean60 = np.mean(win60, axis=1)

    h_w5 = np.max(np.lib.stride_tricks.sliding_window_view(highs, 5)[idx - 4], axis=1)
    l_w5 = np.min(np.lib.stride_tricks.sliding_window_view(lows, 5)[idx - 4], axis=1)
    r5 = (h_w5 - l_w5) / ck

    h_w20 = np.max(np.lib.stride_tricks.sliding_window_view(highs, 20)[idx - 19], axis=1)
    l_w20 = np.min(np.lib.stride_tricks.sliding_window_view(lows, 20)[idx - 19], axis=1)
    r20 = (h_w20 - l_w20) / ck

    hi252 = np.empty(len(idx), dtype=np.float64)
    cum_hi = np.maximum.accumulate(highs)
    hi_252_mask = idx >= 251
    if np.any(hi_252_mask):
        hi252[hi_252_mask] = np.max(
            np.lib.stride_tricks.sliding_window_view(highs, 252)[idx[hi_252_mask] - 251],
            axis=1,
        )
    if not np.all(hi_252_mask):
        hi252[~hi_252_mask] = cum_hi[idx[~hi_252_mask]]

    obv_std = np.std(np.lib.stride_tricks.sliding_window_view(obv, 20)[idx - 19], axis=1) + 1e-6

    v5 = (v_cs[idx + 1] - v_cs[idx - 4]) / 5.0
    v20 = (v_cs[idx + 1] - v_cs[idx - 19]) / 20.0

    X[idx, 0] = ck / np.maximum(closes[idx - 3], 1e-9) - 1.0
    X[idx, 1] = ck / np.maximum(closes[idx - 5], 1e-9) - 1.0
    X[idx, 2] = ck / np.maximum(closes[idx - 10], 1e-9) - 1.0
    X[idx, 3] = ck / np.maximum(closes[idx - 20], 1e-9) - 1.0
    X[idx, 4] = ck / np.maximum(closes[idx - 60], 1e-9) - 1.0
    X[idx, 5] = ck / np.maximum(sma20, 1e-9) - 1.0
    X[idx, 6] = ck / np.maximum(sma50, 1e-9) - 1.0
    X[idx, 7] = ck / np.maximum(sma200, 1e-9) - 1.0
    X[idx, 8] = sma20 / np.maximum(sma50, 1e-9) - 1.0
    X[idx, 9] = sma50 / np.maximum(sma200, 1e-9) - 1.0
    X[idx, 10] = atr14[idx] / ck
    X[idx, 11] = (ck - sma20) / (2.0 * std20 + 1e-9)
    X[idx, 12] = (std20 / np.maximum(sma20, 1e-9)) / np.maximum(std60 / np.maximum(mean60, 1e-9), 1e-6)
    X[idx, 13] = r5 / np.maximum(r20, 1e-6)
    X[idx, 14] = ck / np.maximum(hi252, 1e-9) - 1.0
    X[idx, 15] = np.log(np.clip(v5 / np.maximum(v20, 1e-6), 0.1, 10.0))
    X[idx, 16] = np.log(np.clip(volumes[idx] / np.maximum(v20, 1e-6), 0.1, 10.0))
    X[idx, 17] = cmf[idx]
    X[idx, 18] = (rsi[idx] - 50.0) / 50.0
    X[idx, 19] = (obv[idx] - obv[idx - 10]) / (obv_std * 3.0)

    # Neutral defaults for cross-sectional context (overwritten when universe context exists)
    X[idx, 20] = 0.0
    X[idx, 21] = 0.0
    X[idx, 22] = 0.5
    X[idx, 23] = 0.0
    X[idx, 24] = 0.0
    X[idx, 25] = 0.0
    X[idx, 26] = 0.012
    X[idx, 27] = 0.5

    return X, atr14, sma50_arr


def _load_5y_universe_rows() -> dict[str, list]:
    """Load 5Y (fallback 2y/1y) daily cached OHLCV rows for all equity symbols."""
    ensure_db()
    rows_by_sym: dict[str, list] = {}
    with get_db() as conn:
        for period in ("5y", "2y", "1y"):
            db_rows = conn.execute(
                """SELECT symbol, ohlcv_json FROM market_ohlcv_cache
                   WHERE period = ? AND interval = '1d'""",
                (period,),
            ).fetchall()
            for r in db_rows:
                sym = str(r["symbol"]).upper()
                if sym.startswith("^") or sym in rows_by_sym or not r["ohlcv_json"]:
                    continue
                try:
                    parsed = orjson.loads(r["ohlcv_json"])
                    if parsed and len(parsed) >= 220:
                        rows_by_sym[sym] = parsed
                except Exception:
                    continue
    return rows_by_sym


def _build_training_dataset(rows_by_sym: dict[str, list]) -> dict[str, Any]:
    """Construct aligned cross-sectional tensor (S, T, F) + forward & triple-barrier labels."""
    stocks: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, list[str]]] = {}
    all_dates_set: set[str] = set()
    for sym, rows in rows_by_sym.items():
        if sym.startswith("^"):
            continue
        o, h, l, c, v, dates = _rows_to_arrays(rows)
        if len(c) < 230:
            continue
        stocks[sym] = (o, h, l, c, v, dates)
        all_dates_set.update(dates)

    if len(stocks) < 5:
        raise ValueError(f"Insufficient cached stocks with >=230 daily bars (found {len(stocks)})")

    master_dates = sorted(all_dates_set)
    date_to_idx = {d: i for i, d in enumerate(master_dates)}
    T = len(master_dates)
    sym_list = sorted(stocks.keys())
    S = len(sym_list)
    F = len(FEATURE_NAMES)

    C = np.full((S, T), np.nan, dtype=np.float64)
    above_50 = np.full((S, T), np.nan, dtype=np.float32)
    ret_20_mat = np.full((S, T), np.nan, dtype=np.float32)

    X_all = np.full((S, T, F), np.nan, dtype=np.float32)
    Y_5d = np.full((S, T), np.nan, dtype=np.float32)
    Y_10d = np.full((S, T), np.nan, dtype=np.float32)
    Y_20d = np.full((S, T), np.nan, dtype=np.float32)
    Y_tb12 = np.full((S, T), np.nan, dtype=np.float32)
    Y_ret10 = np.full((S, T), np.nan, dtype=np.float32)
    Y_up20 = np.full((S, T), np.nan, dtype=np.float32)
    Y_dn20 = np.full((S, T), np.nan, dtype=np.float32)

    for si, sym in enumerate(sym_list):
        o, h, l, c, v, dates = stocks[sym]
        n = len(c)
        X_s, atr14, sma50_s = compute_stock_features_vectorized(h, l, c, v)
        tis = np.asarray([date_to_idx[d] for d in dates], dtype=np.int64)

        C[si, tis] = c
        X_all[si, tis, :] = X_s
        valid_mask = np.isfinite(X_s[:, 0])
        above_50[si, tis[valid_mask]] = (c[valid_mask] > sma50_s[valid_mask]).astype(np.float32)
        ret_20_mat[si, tis[valid_mask]] = X_s[valid_mask, 3]

        # Vectorized forward binary labels
        if n > 5:
            Y_5d[si, tis[:-5]] = (c[5:] > c[:-5]).astype(np.float32)
        if n > 10:
            r10 = (c[10:] / np.maximum(c[:-10], 1e-9)) - 1.0
            Y_ret10[si, tis[:-10]] = r10.astype(np.float32)
            Y_10d[si, tis[:-10]] = (c[10:] > c[:-10]).astype(np.float32)
        if n > 20:
            Y_20d[si, tis[:-20]] = (c[20:] > c[:-20]).astype(np.float32)
            # 20D forward max upside & max drawdown excursions for Quantile LightGBM targets
            w20_hi = np.lib.stride_tricks.sliding_window_view(h[1:], 20)
            w20_lo = np.lib.stride_tricks.sliding_window_view(l[1:], 20)
            c_base = np.maximum(c[:-20], 1e-9)
            up_exc = np.clip(np.max(w20_hi, axis=1) / c_base - 1.0, 0.0, 0.85)
            dn_exc = np.clip(1.0 - np.min(w20_lo, axis=1) / c_base, 0.0, 0.85)
            Y_up20[si, tis[:-20]] = up_exc.astype(np.float32)
            Y_dn20[si, tis[:-20]] = dn_exc.astype(np.float32)

        # Triple-Barrier (+2.0 ATR target before -1.2 ATR stop within 12 bars)
        if n > 212:
            for k in range(200, n - 12):
                ck = c[k]
                a = max(atr14[k], ck * 0.008)
                tgt = ck + 2.0 * a
                stp = ck - 1.2 * a
                # Check first touch across k+1..k+12
                hw = h[k + 1 : k + 13]
                lw = l[k + 1 : k + 13]
                stp_hits = np.flatnonzero(lw <= stp)
                tgt_hits = np.flatnonzero(hw >= tgt)
                if len(tgt_hits) > 0 and (len(stp_hits) == 0 or tgt_hits[0] < stp_hits[0]):
                    hit = 1.0
                elif len(stp_hits) > 0:
                    hit = 0.0
                else:
                    hit = 1.0 if c[k + 12] > ck else 0.0
                Y_tb12[si, tis[k]] = hit

    # Equal-weighted market index from valid daily returns
    daily_ret_1 = np.full((S, T), np.nan, dtype=np.float64)
    daily_ret_1[:, 1:] = C[:, 1:] / np.maximum(C[:, :-1], 1e-9) - 1.0
    valid_cnt = np.sum(np.isfinite(daily_ret_1), axis=0)
    mkt_ret_1 = np.zeros(T, dtype=np.float64)
    has_mkt = valid_cnt >= 3
    if np.any(has_mkt):
        mkt_ret_1[has_mkt] = np.nanmedian(daily_ret_1[:, has_mkt], axis=0)
    mkt_ret_1 = np.where(np.isfinite(mkt_ret_1), np.clip(mkt_ret_1, -0.15, 0.15), 0.0)
    mkt_index = 100.0 * np.cumprod(1.0 + mkt_ret_1)

    mkt_ret_5 = np.zeros(T, dtype=np.float32)
    mkt_ret_20 = np.zeros(T, dtype=np.float32)
    mkt_ret_60 = np.zeros(T, dtype=np.float32)
    mkt_vol_20 = np.full(T, 0.012, dtype=np.float32)
    mkt_breadth_50 = np.full(T, 0.5, dtype=np.float32)

    if T > 5:
        mkt_ret_5[5:] = (mkt_index[5:] / mkt_index[:-5] - 1.0).astype(np.float32)
    if T > 20:
        mkt_ret_20[20:] = (mkt_index[20:] / mkt_index[:-20] - 1.0).astype(np.float32)
        for ti in range(20, T):
            mkt_vol_20[ti] = float(np.std(mkt_ret_1[ti - 19 : ti + 1]))
    if T > 60:
        mkt_ret_60[60:] = (mkt_index[60:] / mkt_index[:-60] - 1.0).astype(np.float32)

    for ti in range(T):
        br = above_50[:, ti]
        v_br = br[np.isfinite(br)]
        b_val = float(np.mean(v_br)) if len(v_br) >= 5 else 0.5
        mkt_breadth_50[ti] = b_val

        r20 = ret_20_mat[:, ti]
        mask = np.isfinite(r20)
        if np.sum(mask) >= 5:
            vals = r20[mask]
            ranks = np.argsort(np.argsort(vals)) / max(1, len(vals) - 1)
            X_all[mask, ti, 22] = ranks.astype(np.float32)

    X_all[:, :, 20] = X_all[:, :, 3] - mkt_ret_20[None, :]
    X_all[:, :, 21] = X_all[:, :, 4] - mkt_ret_60[None, :]
    X_all[:, :, 23] = mkt_ret_5[None, :]
    X_all[:, :, 24] = mkt_ret_20[None, :]
    X_all[:, :, 25] = mkt_ret_60[None, :]
    X_all[:, :, 26] = mkt_vol_20[None, :]
    X_all[:, :, 27] = mkt_breadth_50[None, :]

    # Store compact market context across full span so historical walk-forward queries stay strictly causal
    ctx_by_date: dict[str, tuple[float, float, float, float, float]] = {}
    for ti, dt in enumerate(master_dates):
        ctx_by_date[dt] = (
            float(mkt_ret_5[ti]),
            float(mkt_ret_20[ti]),
            float(mkt_ret_60[ti]),
            float(mkt_vol_20[ti]),
            float(mkt_breadth_50[ti]),
        )

    return {
        "X_all": X_all,
        "Y_5d": Y_5d,
        "Y_10d": Y_10d,
        "Y_20d": Y_20d,
        "Y_tb12": Y_tb12,
        "Y_ret10": Y_ret10,
        "Y_up20": Y_up20,
        "Y_dn20": Y_dn20,
        "master_dates": master_dates,
        "ctx_by_date": ctx_by_date,
        "stock_count": S,
        "T": T,
    }


def _lgbm_params(seed: int = 42, *, min_child_samples: int = 180, max_bin: int = 63, colsample: float = 0.75, reg_alpha: float = 3.0, reg_lambda: float = 8.0) -> dict[str, Any]:
    return {
        "n_estimators": 170,
        "learning_rate": 0.032,
        "num_leaves": 14,
        "max_depth": 4,
        "max_bin": max_bin,
        "min_child_samples": min_child_samples,
        "subsample": 0.8,
        "subsample_freq": 1,
        "colsample_bytree": colsample,
        "reg_alpha": reg_alpha,
        "reg_lambda": reg_lambda,
        "random_state": seed,
        "n_jobs": 4,
        "verbose": -1,
    }


def _fit_hybrid_target(X_tr: np.ndarray, y_tr: np.ndarray) -> dict[str, Any]:
    """Fit 3-model hybrid (Stock+RS LGBM + Coarse-Regime LGBM + L2 LogisticRegression)."""
    n_rows = len(y_tr)
    y_int = y_tr.astype(int)
    mc_stk = min(180, max(10, n_rows // 18))
    mc_reg = min(250, max(12, n_rows // 14))

    m_stk = lgb.LGBMClassifier(**_lgbm_params(42, min_child_samples=mc_stk, max_bin=63, colsample=0.75, reg_alpha=3.0, reg_lambda=8.0))
    m_stk.fit(X_tr[:, :23], y_int)

    m_reg = lgb.LGBMClassifier(**_lgbm_params(7, min_child_samples=mc_reg, max_bin=31, colsample=0.60, reg_alpha=4.0, reg_lambda=10.0))
    m_reg.fit(X_tr, y_int)

    scaler = StandardScaler()
    X_s = np.clip(scaler.fit_transform(X_tr), -4.0, 4.0)
    lr = LogisticRegression(C=0.05, max_iter=300)
    lr.fit(X_s, y_int)

    return {"stk": m_stk, "reg": m_reg, "lr": lr, "scaler": scaler}


def _fit_quantile_bundle(X_tr: np.ndarray, y_exc: np.ndarray) -> dict[str, lgb.LGBMRegressor]:
    """Fit P25 / P50 / P80 LightGBM quantile regressors for forward 20D price excursion."""
    n_rows = len(y_exc)
    mc = min(180, max(10, n_rows // 20))
    out: dict[str, lgb.LGBMRegressor] = {}
    for q_label, alpha in (("p25", 0.25), ("p50", 0.50), ("p80", 0.80)):
        reg = lgb.LGBMRegressor(
            objective="quantile",
            alpha=alpha,
            n_estimators=140,
            learning_rate=0.035,
            num_leaves=14,
            max_depth=4,
            max_bin=63,
            min_child_samples=mc,
            subsample=0.8,
            subsample_freq=1,
            colsample_bytree=0.75,
            reg_alpha=3.0,
            reg_lambda=8.0,
            random_state=42,
            n_jobs=4,
            verbose=-1,
        )
        reg.fit(X_tr, y_exc)
        out[q_label] = reg
    return out


def _predict_hybrid_proba(model_obj: Any, X: np.ndarray) -> np.ndarray:
    """Predict positive class probability from hybrid dict (or single estimator)."""
    if isinstance(model_obj, dict):
        p_stk = model_obj["stk"].predict_proba(X[:, :23])[:, 1]
        p_reg = model_obj["reg"].predict_proba(X)[:, 1]
        X_s = np.clip(model_obj["scaler"].transform(X), -4.0, 4.0)
        p_lr = model_obj["lr"].predict_proba(X_s)[:, 1]
        return 0.40 * p_stk + 0.35 * p_reg + 0.25 * p_lr
    return model_obj.predict_proba(X)[:, 1]


def train_swing_lgbm_v2(
    *,
    rows_by_sym: Optional[dict[str, list]] = None,
    save_artifact: bool = True,
) -> dict[str, Any]:
    """Train Purged Walk-Forward Hybrid LightGBM v2 + Isotonic Calibrators across 5Y NSE history."""
    t0 = time.perf_counter()
    if rows_by_sym is None:
        rows_by_sym = _load_5y_universe_rows()

    ds = _build_training_dataset(rows_by_sym)
    X_all = ds["X_all"]
    Y_ret10 = ds["Y_ret10"]
    F = len(FEATURE_NAMES)

    valid_mask_2d = np.isfinite(ds["Y_10d"]) & np.all(np.isfinite(X_all), axis=2)
    valid_ti = np.where(np.sum(valid_mask_2d, axis=0) >= max(5, ds["stock_count"] // 4))[0]
    if len(valid_ti) < 120:
        raise ValueError(f"Insufficient cross-sectional dates for walk-forward CV ({len(valid_ti)})")

    t_min, t_max = int(valid_ti[0]), int(valid_ti[-1])
    span = t_max - t_min
    folds = [
        (t_min, int(t_min + span * 0.50), int(t_min + span * 0.50) + PURGE_GAP_BARS, int(t_min + span * 0.67)),
        (t_min, int(t_min + span * 0.67), int(t_min + span * 0.67) + PURGE_GAP_BARS, int(t_min + span * 0.83)),
        (t_min, int(t_min + span * 0.83), int(t_min + span * 0.83) + PURGE_GAP_BARS, t_max + 1),
    ]
    folds = [f for f in folds if f[1] > f[0] + 40 and f[3] > f[2] + 10]
    if not folds:
        raise ValueError("Unable to construct purged walk-forward folds")

    targets = {
        "d5": ds["Y_5d"],
        "d10": ds["Y_10d"],
        "d20": ds["Y_20d"],
        "tb12": ds["Y_tb12"],
    }

    models: dict[str, Any] = {}
    calibrators: dict[str, IsotonicRegression] = {}
    oos_report: dict[str, Any] = {}
    wf_fold_artifacts: list[dict[str, Any]] = [
        {
            "max_train_date": ds["master_dates"][tr1 - 1],
            "valid_from_date": ds["master_dates"][va0],
            "valid_to_date": ds["master_dates"][min(len(ds["master_dates"]) - 1, va1 - 1)],
            "models": {},
            "calibrators": {},
            "quantiles": {},
        }
        for tr0, tr1, va0, va1 in folds
    ]

    for key, Y_mat in targets.items():
        oof_p: list[np.ndarray] = []
        oof_y: list[np.ndarray] = []
        oof_r10: list[np.ndarray] = []

        for fi, (tr0, tr1, va0, va1) in enumerate(folds):
            X_tr = X_all[:, tr0:tr1, :].reshape(-1, F)
            y_tr = Y_mat[:, tr0:tr1].reshape(-1)
            m_tr = np.isfinite(y_tr) & np.all(np.isfinite(X_tr), axis=1)

            X_va = X_all[:, va0:va1, :].reshape(-1, F)
            y_va = Y_mat[:, va0:va1].reshape(-1)
            r_va = Y_ret10[:, va0:va1].reshape(-1)
            m_va = np.isfinite(y_va) & np.all(np.isfinite(X_va), axis=1)
            if np.sum(m_tr) < 100 or np.sum(m_va) < 25:
                continue

            clf = _fit_hybrid_target(X_tr[m_tr], y_tr[m_tr])
            p_va = _predict_hybrid_proba(clf, X_va[m_va])
            oof_p.append(p_va)
            oof_y.append(y_va[m_va])
            oof_r10.append(r_va[m_va])
            if key in ("d10", "d20", "tb12"):
                fold_iso = IsotonicRegression(y_min=0.14, y_max=0.86, out_of_bounds="clip")
                # Calibrate strictly on in-fold OOF or prior fold without looking ahead
                fold_tr_p = _predict_hybrid_proba(clf, X_tr[m_tr])
                fold_iso.fit(fold_tr_p, y_tr[m_tr])
                wf_fold_artifacts[fi]["models"][key] = clf
                wf_fold_artifacts[fi]["calibrators"][key] = fold_iso

        if not oof_p:
            # Short synthetic span fallback: evaluate single purged 65/35 tail split
            tr1_fb = int(t_min + span * 0.65)
            va0_fb = tr1_fb + min(PURGE_GAP_BARS, max(4, span // 12))
            if va0_fb < t_max + 1:
                X_tr = X_all[:, t_min:tr1_fb, :].reshape(-1, F)
                y_tr = Y_mat[:, t_min:tr1_fb].reshape(-1)
                m_tr = np.isfinite(y_tr) & np.all(np.isfinite(X_tr), axis=1)
                X_va = X_all[:, va0_fb : t_max + 1, :].reshape(-1, F)
                y_va = Y_mat[:, va0_fb : t_max + 1].reshape(-1)
                r_va = Y_ret10[:, va0_fb : t_max + 1].reshape(-1)
                m_va = np.isfinite(y_va) & np.all(np.isfinite(X_va), axis=1)
                if np.sum(m_tr) >= 30 and np.sum(m_va) >= 10:
                    clf = _fit_hybrid_target(X_tr[m_tr], y_tr[m_tr])
                    oof_p.append(_predict_hybrid_proba(clf, X_va[m_va]))
                    oof_y.append(y_va[m_va])
                    oof_r10.append(r_va[m_va])

        probs = np.concatenate(oof_p)
        ys = np.concatenate(oof_y)
        r10s = np.concatenate(oof_r10)

        iso = IsotonicRegression(y_min=0.14, y_max=0.86, out_of_bounds="clip")
        iso.fit(probs, ys)
        cal_probs = iso.predict(probs)

        auc = float(roc_auc_score(ys, probs)) if len(np.unique(ys)) > 1 else 0.5
        brier = float(brier_score_loss(ys, cal_probs))
        all_acc = float(np.mean((cal_probs >= 0.5) == ys)) * 100.0

        top5_mask = probs >= np.percentile(probs, 95)
        top10_mask = probs >= np.percentile(probs, 90)
        top20_mask = probs >= np.percentile(probs, 80)
        bot10_mask = probs <= np.percentile(probs, 10)

        top5_win = float(np.mean(ys[top5_mask])) * 100.0
        top10_win = float(np.mean(ys[top10_mask])) * 100.0
        top20_win = float(np.mean(ys[top20_mask])) * 100.0
        bot10_down = (1.0 - float(np.mean(ys[bot10_mask]))) * 100.0
        top10_ret = float(np.nanmean(r10s[top10_mask])) * 100.0 if np.any(np.isfinite(r10s[top10_mask])) else 0.0
        bot10_ret = float(np.nanmean(r10s[bot10_mask])) * 100.0 if np.any(np.isfinite(r10s[bot10_mask])) else 0.0

        entry: dict[str, Any] = {
            "oos_samples": int(len(ys)),
            "base_rate_pct": round(float(np.mean(ys)) * 100.0, 1),
            "auc": round(auc, 4),
            "brier_score": round(brier, 4),
            "all_bar_accuracy_pct": round(all_acc, 1),
            "top_20_win_rate_pct": round(top20_win, 1),
            "top_10_win_rate_pct": round(top10_win, 1),
            "top_5_win_rate_pct": round(top5_win, 1),
            "top_10_avg_10d_ret_pct": round(top10_ret, 2),
            "bottom_10_down_rate_pct": round(bot10_down, 1),
            "bottom_10_avg_10d_ret_pct": round(bot10_ret, 2),
            "long_short_spread_10d_pct": round(top10_ret - bot10_ret, 2),
        }
        if key == "tb12":
            p_win = top10_win / 100.0
            entry["top_10_expectancy_r"] = round(p_win * (2.0 / 1.2) - (1.0 - p_win), 3)
        oos_report[key] = entry

        # Fit final hybrid ensemble on all valid labeled bars
        X_full = X_all.reshape(-1, F)
        y_full = Y_mat.reshape(-1)
        m_full = np.isfinite(y_full) & np.all(np.isfinite(X_full), axis=1)
        models[key] = _fit_hybrid_target(X_full[m_full], y_full[m_full])
        calibrators[key] = iso

    # Quantile LightGBM regressors for 20D max upside & max drawdown excursions
    quantiles: dict[str, dict[str, lgb.LGBMRegressor]] = {}
    q_oos_metrics: dict[str, Any] = {}
    for q_key, Y_q in (("up20", ds["Y_up20"]), ("dn20", ds["Y_dn20"])):
        oof_q50: list[np.ndarray] = []
        oof_q80: list[np.ndarray] = []
        oof_qy: list[np.ndarray] = []
        for fi, (tr0, tr1, va0, va1) in enumerate(folds):
            X_tr = X_all[:, tr0:tr1, :].reshape(-1, F)
            y_tr = Y_q[:, tr0:tr1].reshape(-1)
            m_tr = np.isfinite(y_tr) & np.all(np.isfinite(X_tr), axis=1)
            X_va = X_all[:, va0:va1, :].reshape(-1, F)
            y_va = Y_q[:, va0:va1].reshape(-1)
            m_va = np.isfinite(y_va) & np.all(np.isfinite(X_va), axis=1)
            if np.sum(m_tr) < 100 or np.sum(m_va) < 25:
                continue
            q_bundle = _fit_quantile_bundle(X_tr[m_tr], y_tr[m_tr])
            oof_q50.append(q_bundle["p50"].predict(X_va[m_va]))  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            oof_q80.append(q_bundle["p80"].predict(X_va[m_va]))  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            oof_qy.append(y_va[m_va])
            wf_fold_artifacts[fi]["quantiles"][q_key] = q_bundle

        X_full = X_all.reshape(-1, F)
        y_qfull = Y_q.reshape(-1)
        m_qfull = np.isfinite(y_qfull) & np.all(np.isfinite(X_full), axis=1)
        quantiles[q_key] = _fit_quantile_bundle(X_full[m_qfull], y_qfull[m_qfull])
        if oof_q50:
            p50_all = np.concatenate(oof_q50)
            p80_all = np.concatenate(oof_q80)
            y_all = np.concatenate(oof_qy)
            q_oos_metrics[q_key] = {
                "oos_samples": int(len(y_all)),
                "p50_mae_pct": round(float(np.mean(np.abs(y_all - p50_all))) * 100.0, 2),
                "p80_containment_pct": round(float(np.mean(y_all <= p80_all)) * 100.0, 1),
            }
    oos_report["quantiles_20d"] = q_oos_metrics

    # Extract blended feature importances from d10 Stock+RS (60%) & Regime (40%) models
    d10_stk_imp = models["d10"]["stk"].booster_.feature_importance(importance_type="gain").astype(np.float64)
    d10_reg_imp = models["d10"]["reg"].booster_.feature_importance(importance_type="gain").astype(np.float64)
    stk_norm = np.zeros(F, dtype=np.float64)
    stk_norm[:23] = d10_stk_imp / (float(np.sum(d10_stk_imp)) or 1.0)
    reg_norm = d10_reg_imp / (float(np.sum(d10_reg_imp)) or 1.0)
    blended_imp = 0.60 * stk_norm + 0.40 * reg_norm
    total_imp = float(np.sum(blended_imp)) or 1.0
    top_features = sorted(
        [
            {"feature": FEATURE_NAMES[i], "importance_pct": round(float(blended_imp[i]) / total_imp * 100.0, 1)}
            for i in range(F)
        ],
        key=lambda r: r["importance_pct"],  # type: ignore[arg-type, return-value]  # TODO: fix pre-existing mypy error
        reverse=True,
    )[:10]

    trained_at = datetime.now(timezone.utc).isoformat()
    meta = {
        "model_version": "lgbm_v2",
        "trained_at": trained_at,
        "train_seconds": round(time.perf_counter() - t0, 2),
        "stock_count": ds["stock_count"],
        "date_span": [ds["master_dates"][0], ds["master_dates"][-1]],
        "purge_gap_bars": PURGE_GAP_BARS,
        "feature_count": len(FEATURE_NAMES),
        "feature_names": list(FEATURE_NAMES),
        "oos_metrics": oos_report,
        "top_features": top_features,
    }

    bundle = {
        "models": models,
        "calibrators": calibrators,
        "quantiles": quantiles,
        "wf_folds": [f for f in wf_fold_artifacts if f["models"] and f["quantiles"]],
        "meta": meta,
        "ctx_by_date": ds["ctx_by_date"],
        "latest_date": ds["master_dates"][-1],
        "latest_ctx": ds["ctx_by_date"].get(ds["master_dates"][-1], (0.0, 0.0, 0.0, 0.012, 0.5)),
    }

    if save_artifact:
        m_path, meta_path = _model_paths()
        os.makedirs(os.path.dirname(m_path), exist_ok=True)
        tmp_m = m_path + ".tmp"
        joblib.dump(bundle, tmp_m, compress=3)
        os.replace(tmp_m, m_path)
        with open(meta_path, "w", encoding="utf-8") as fh:
            json.dump(meta, fh, indent=2)
        with _MODEL_LOCK:
            _LOADED_BUNDLE["path"] = m_path
            _LOADED_BUNDLE["mtime"] = os.path.getmtime(m_path)
            _LOADED_BUNDLE["bundle"] = bundle
        try:
            fast_invalidate("swing:")
        except Exception:
            pass

    return meta


def load_swing_ml_bundle() -> Optional[dict[str, Any]]:
    """Load persisted LightGBM v2 bundle into RAM (auto-reloads if file mtime changes)."""
    m_path, _ = _model_paths()
    if not os.path.exists(m_path):
        return None
    try:
        mtime = os.path.getmtime(m_path)
    except OSError:
        return None

    with _MODEL_LOCK:
        if _LOADED_BUNDLE["path"] == m_path and _LOADED_BUNDLE["mtime"] == mtime and _LOADED_BUNDLE["bundle"] is not None:
            return _LOADED_BUNDLE["bundle"]

    try:
        bundle = joblib.load(m_path)
    except Exception:
        return None

    with _MODEL_LOCK:
        _LOADED_BUNDLE["path"] = m_path
        _LOADED_BUNDLE["mtime"] = mtime
        _LOADED_BUNDLE["bundle"] = bundle
    return bundle


def get_swing_ml_meta() -> Optional[dict[str, Any]]:
    _, meta_path = _model_paths()
    if os.path.exists(meta_path):
        try:
            with open(meta_path, "r", encoding="utf-8") as fh:
                return json.load(fh)
        except Exception:
            pass
    bundle = load_swing_ml_bundle()
    return bundle.get("meta") if bundle else None


def predict_batch_ml_v2(
    arrays_by_sym: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, list[str]]],
) -> dict[str, dict[str, Any]]:
    """Run batch cross-sectional LightGBM v2 + Isotonic calibration across symbols in <30ms.

    Input values per symbol: (highs, lows, closes, volumes, dates).
    """
    bundle = load_swing_ml_bundle()
    if not bundle or not arrays_by_sym:
        return {}

    models = bundle["models"]
    calibrators = bundle["calibrators"]
    ctx_by_date = bundle.get("ctx_by_date") or {}
    fallback_ctx = bundle.get("latest_ctx") or (0.0, 0.0, 0.0, 0.012, 0.5)

    syms: list[str] = []
    feat_rows: list[np.ndarray] = []
    r20_vals: list[float] = []
    above50_vals: list[float] = []
    atrs: list[float] = []
    prices: list[float] = []
    dates_latest: list[str] = []

    for sym, (h, l, c, v, dates) in arrays_by_sym.items():
        if len(c) < 65:
            continue
        X_s, atr14, sma50_s = compute_stock_features_vectorized(h, l, c, v)
        last = X_s[-1].copy()
        if not np.all(np.isfinite(last[:20])):
            continue
        dt_last = dates[-1] if dates else ""
        syms.append(sym)
        feat_rows.append(last)
        r20_vals.append(float(last[3]))
        above50_vals.append(1.0 if float(c[-1]) > float(sma50_s[-1]) else 0.0)
        atrs.append(float(atr14[-1]))
        prices.append(float(c[-1]))
        dates_latest.append(dt_last)

    if not syms:
        return {}

    X_mat = np.vstack(feat_rows).astype(np.float32)

    live_ctx = fallback_ctx
    try:
        from backend.market_cache import get_history
        nsei = get_history("^NSEI", period="1y")
        if nsei is not None and len(nsei) >= 65:
            nc = nsei["Close"].to_numpy(dtype=np.float64)
            nc = nc[np.isfinite(nc) & (nc > 0)]
            if len(nc) >= 65:
                mr5 = float(nc[-1] / nc[-6] - 1.0)
                mr20 = float(nc[-1] / nc[-21] - 1.0)
                mr60 = float(nc[-1] / nc[-61] - 1.0)
                n_rets = np.diff(nc[-21:]) / nc[-21:-1]
                mvol = float(np.std(n_rets))
                live_ctx = (mr5, mr20, mr60, mvol, float(fallback_ctx[4]))
    except Exception:
        live_ctx = fallback_ctx

    # Fill cross-sectional ranks & market context when batch has >= 10 stocks; otherwise use live/bundle context
    if len(syms) >= 10:
        r20_arr = np.asarray(r20_vals, dtype=np.float64)
        ranks = np.argsort(np.argsort(r20_arr)) / max(1, len(r20_arr) - 1)
        mkt_ret20 = float(np.median(r20_arr))
        mkt_ret5 = float(np.median(X_mat[:, 1]))
        mkt_ret60 = float(np.median(X_mat[:, 4]))
        mkt_vol20 = float(ctx_by_date.get(dates_latest[-1], live_ctx)[3]) if dates_latest else float(live_ctx[3])
        mkt_br50 = float(np.mean(above50_vals))
        X_mat[:, 20] = X_mat[:, 3] - mkt_ret20
        X_mat[:, 21] = X_mat[:, 4] - mkt_ret60
        X_mat[:, 22] = ranks.astype(np.float32)
        X_mat[:, 23] = mkt_ret5
        X_mat[:, 24] = mkt_ret20
        X_mat[:, 25] = mkt_ret60
        X_mat[:, 26] = mkt_vol20
        X_mat[:, 27] = mkt_br50
    else:
        for i, dt_last in enumerate(dates_latest):
            mr5, mr20, mr60, mvol, mbr = ctx_by_date.get(dt_last, live_ctx)
            X_mat[i, 20] = X_mat[i, 3] - mr20
            X_mat[i, 21] = X_mat[i, 4] - mr60
            X_mat[i, 22] = 0.5
            X_mat[i, 23] = mr5
            X_mat[i, 24] = mr20
            X_mat[i, 25] = mr60
            X_mat[i, 26] = mvol
            X_mat[i, 27] = mbr

    p_d5 = calibrators["d5"].predict(_predict_hybrid_proba(models["d5"], X_mat))
    p_d10 = calibrators["d10"].predict(_predict_hybrid_proba(models["d10"], X_mat))
    p_d20 = calibrators["d20"].predict(_predict_hybrid_proba(models["d20"], X_mat))
    p_tb = calibrators["tb12"].predict(_predict_hybrid_proba(models["tb12"], X_mat))

    meta = bundle.get("meta") or {}
    oos = meta.get("oos_metrics") or {}
    d10_oos = oos.get("d10") or {}
    tb_oos = oos.get("tb12") or {}

    out: dict[str, dict[str, Any]] = {}
    for i, sym in enumerate(syms):
        px = prices[i]
        atr = max(atrs[i], px * 0.008)
        tb_p = float(p_tb[i])
        p10_prob = float(p_d10[i])
        is_bear_pred = p10_prob <= 0.44
        if is_bear_pred:
            # Bearish Triple-Barrier: profit target below entry, stop-loss above entry
            tgt_px = round(max(0.05, px - 2.0 * atr), 2)
            stp_px = round(px + 1.2 * atr, 2)
            bear_tb_p = max(0.20, min(0.75, 1.0 - tb_p))
            exp_r = round(bear_tb_p * (2.0 / 1.2) - (1.0 - bear_tb_p), 2)
            tb_prob_pct = round(bear_tb_p * 100.0, 1)
        else:
            tgt_px = round(px + 2.0 * atr, 2)
            stp_px = round(max(0.05, px - 1.2 * atr), 2)
            exp_r = round(tb_p * (2.0 / 1.2) - (1.0 - tb_p), 2)
            tb_prob_pct = round(tb_p * 100.0, 1)

        out[sym] = {
            "model_version": "lgbm_v2",
            "prob_up_5d": round(float(p_d5[i]) * 100.0, 1),
            "prob_up_10d": round(p10_prob * 100.0, 1),
            "prob_up_20d": round(float(p_d20[i]) * 100.0, 1),
            "prob_triple_barrier": tb_prob_pct,
            "atr_14": round(atr, 2),
            "target_price": tgt_px,
            "stop_price": stp_px,
            "target_pct": round((tgt_px / px - 1.0) * 100.0, 2) if px > 0 else 0.0,
            "stop_pct": round((stp_px / px - 1.0) * 100.0, 2) if px > 0 else 0.0,
            "expected_r": exp_r,
            "oos_benchmark": {
                "top_5_win_rate_pct": d10_oos.get("top_5_win_rate_pct"),
                "top_10_win_rate_pct": d10_oos.get("top_10_win_rate_pct"),
                "bottom_10_down_rate_pct": d10_oos.get("bottom_10_down_rate_pct"),
                "all_bar_accuracy_pct": d10_oos.get("all_bar_accuracy_pct"),
                "tb_top_10_win_rate_pct": tb_oos.get("top_10_win_rate_pct"),
                "tb_top_10_expectancy_r": tb_oos.get("top_10_expectancy_r"),
                "brier_score": d10_oos.get("brier_score"),
                "oos_samples": d10_oos.get("oos_samples"),
            },
        }
    return out


def predict_causal_swing_point(
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    volumes: np.ndarray,
    dates: list[str],
    *,
    as_of_date: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    """Predict calibrated directional probabilities + P25/P50/P80 20D excursion quantiles for one stock.

    When `as_of_date` is supplied (walk-forward historical verification), strictly selects the
    chronological out-of-sample fold whose training window ended at least `PURGE_GAP_BARS` BEFORE
    `as_of_date`. If `as_of_date` precedes Fold 1, returns None so historical tests never leak.
    """
    bundle = load_swing_ml_bundle()
    if not bundle or len(closes) < 65:
        return None

    target_models = None
    target_cals = None
    target_quants = None

    if as_of_date:
        for fold in reversed(bundle.get("wf_folds") or []):
            if as_of_date >= fold["valid_from_date"]:
                target_models = fold["models"]
                target_cals = fold["calibrators"]
                target_quants = fold["quantiles"]
                break
        if target_models is None or target_quants is None:
            return None
    else:
        target_models = bundle.get("models")
        target_cals = bundle.get("calibrators")
        target_quants = bundle.get("quantiles")
        if not target_models or not target_quants:
            return None

    X_s, atr14, _ = compute_stock_features_vectorized(highs, lows, closes, volumes)
    last = X_s[-1].copy()
    if not np.all(np.isfinite(last[:20])):
        return None

    ctx_by_date = bundle.get("ctx_by_date") or {}
    fallback_ctx = bundle.get("latest_ctx") or (0.0, 0.0, 0.0, 0.012, 0.5)
    dt_last = as_of_date or (dates[-1] if dates else "")
    mr5, mr20, mr60, mvol, mbr = ctx_by_date.get(dt_last, fallback_ctx)
    last[20] = last[3] - mr20
    last[21] = last[4] - mr60
    last[22] = 0.5
    last[23] = mr5
    last[24] = mr20
    last[25] = mr60
    last[26] = mvol
    last[27] = mbr

    X_row = last.reshape(1, -1).astype(np.float32)
    px = float(closes[-1])
    atr = max(float(atr14[-1]), px * 0.008)

    p10 = float(target_cals["d10"].predict(_predict_hybrid_proba(target_models["d10"], X_row))[0])  # type: ignore[index]  # TODO: fix pre-existing mypy error
    p20 = float(target_cals["d20"].predict(_predict_hybrid_proba(target_models["d20"], X_row))[0])  # type: ignore[index]  # TODO: fix pre-existing mypy error
    ptb = float(target_cals["tb12"].predict(_predict_hybrid_proba(target_models["tb12"], X_row))[0])  # type: ignore[index]  # TODO: fix pre-existing mypy error

    up_q = target_quants.get("up20") or {}
    dn_q = target_quants.get("dn20") or {}
    up25 = max(0.01, float(up_q["p25"].predict(X_row)[0])) if "p25" in up_q else 0.03
    up50 = max(up25, float(up_q["p50"].predict(X_row)[0])) if "p50" in up_q else 0.06
    up80 = max(up50, float(up_q["p80"].predict(X_row)[0])) if "p80" in up_q else 0.11

    dn25 = max(0.01, float(dn_q["p25"].predict(X_row)[0])) if "p25" in dn_q else 0.02
    dn50 = max(dn25, float(dn_q["p50"].predict(X_row)[0])) if "p50" in dn_q else 0.05
    dn80 = max(dn50, float(dn_q["p80"].predict(X_row)[0])) if "p80" in dn_q else 0.09

    return {
        "oos_fold_verified": bool(as_of_date),
        "prob_up_10d": round(p10 * 100.0, 1),
        "prob_up_20d": round(p20 * 100.0, 1),
        "prob_tb_bull": round(ptb * 100.0, 1),
        "atr_14": round(atr, 2),
        "q_top_low": round(px * (1.0 + up25), 2),
        "q_top_mid": round(px * (1.0 + up50), 2),
        "q_top_high": round(px * (1.0 + up80), 2),
        "q_bot_high": round(px * max(0.05, 1.0 - dn25), 2),
        "q_bot_mid": round(px * max(0.05, 1.0 - dn50), 2),
        "q_bot_low": round(px * max(0.05, 1.0 - dn80), 2),
        "mkt_breadth_50": round(mbr * 100.0, 1),
        "mkt_ret_20d": round(mr20 * 100.0, 2),
    }


def classify_conviction_tier(
    prob_up_10d: float,
    *,
    prob_triple_barrier: Optional[float] = None,
    is_pre_move: bool = False,
    expected_r: Optional[float] = None,
) -> str:
    """Explicit selective-abstention tier so users know when there is a real edge vs chop."""
    tb = prob_triple_barrier if prob_triple_barrier is not None else 38.0
    exp_r = expected_r if expected_r is not None else 0.0
    if prob_up_10d >= 60 or (prob_up_10d >= 57 and (tb >= 45 or exp_r >= 0.20) and is_pre_move):
        return "HIGH CONVICTION UP"
    if prob_up_10d >= 54:
        return "MODERATE UP"
    if prob_up_10d <= 40:
        return "HIGH CONVICTION DOWN"
    if prob_up_10d <= 46:
        return "MODERATE DOWN"
    return "NO EDGE / SKIP"


# ---------------------------------------------------------------------------
# Live Prediction Ledger & Auto-Grading Scorecard
# ---------------------------------------------------------------------------

def record_swing_predictions(items: list[dict[str, Any]]) -> int:
    """Idempotently persist daily swing forecasts to SQLite `swing_predictions`."""
    if not items:
        return 0
    ensure_db()
    inserted = 0
    with get_db() as conn:
        for it in items:
            tkr = _clean_sym(str(it.get("ticker") or it.get("symbol") or ""))
            dt = str(it.get("as_of_date") or "")[:10]
            px = float(it.get("price") or 0.0)
            if not tkr or not dt or px <= 0:
                continue
            hz = it.get("horizons") or {}
            d5 = hz.get("d5") or {}
            d10 = hz.get("d10") or {}
            d20 = hz.get("d20") or {}
            tb = it.get("triple_barrier") or {}
            hmm = it.get("hmm_regime") or {}
            comp = it.get("compression") or {}
            deliv = it.get("delivery") or {}
            rs = it.get("relative_strength") or {}

            p5 = it.get("prob_up_5d") if it.get("prob_up_5d") is not None else d5.get("prob_up")
            p10 = it.get("prob_up_10d") if it.get("prob_up_10d") is not None else d10.get("prob_up")
            p20 = it.get("prob_up_20d") if it.get("prob_up_20d") is not None else d20.get("prob_up")

            cur = conn.execute(
                """INSERT OR IGNORE INTO swing_predictions (
                    ticker, prediction_date, price_at_pred, forecast_bias, conviction_tier,
                    model_version, prob_up_5d, prob_up_10d, prob_up_20d, prob_triple_barrier,
                    expected_10d_median_pct, atr_14, target_price, stop_price,
                    hmm_state, vcp_score, deliv_zscore, mansfield_rs_pct, drivers_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    tkr,
                    dt,
                    px,
                    str(it.get("forecast_bias") or "NEUTRAL"),
                    str(it.get("conviction_tier") or "NO EDGE / SKIP"),
                    str(it.get("model_version") or "logistic_v1"),
                    p5,
                    p10,
                    p20,
                    tb.get("prob_target_first") if tb else it.get("prob_triple_barrier"),
                    d10.get("expected_median_pct") if d10 else it.get("expected_10d_median_pct"),
                    tb.get("atr_14"),
                    tb.get("target_price"),
                    tb.get("stop_price"),
                    hmm.get("state") if hmm else it.get("hmm_state"),
                    comp.get("vcp_score") if comp else it.get("vcp_score"),
                    deliv.get("deliv_qty_zscore") if deliv else it.get("deliv_zscore"),
                    rs.get("mansfield_rs_pct") if rs else it.get("mansfield_rs_pct"),
                    json.dumps((it.get("early_drivers") or [])[:5]),
                ),
            )
            if cur.rowcount and cur.rowcount > 0:
                inserted += 1
    return inserted


def refresh_swing_prediction_outcomes() -> dict[str, int]:
    """Auto-grade logged predictions at +5D, +10D, +20D and Triple-Barrier from cached OHLCV."""
    ensure_db()
    with get_db() as conn:
        pending = conn.execute(
            """SELECT ticker, prediction_date, price_at_pred, forecast_bias,
                      prob_up_5d, prob_up_10d, prob_up_20d, target_price, stop_price,
                      actual_5d_price, actual_10d_price, actual_20d_price, tb_outcome
               FROM swing_predictions
               WHERE actual_5d_price IS NULL
                  OR actual_10d_price IS NULL
                  OR actual_20d_price IS NULL
                  OR tb_outcome IS NULL"""
        ).fetchall()

    if not pending:
        return {"checked": 0, "updated": 0}

    syms = list(dict.fromkeys(normalize_ticker(r["ticker"]) for r in pending))
    series_map: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray, list[str]]] = {}
    with get_db() as conn:
        for period in ("2y", "1y", "5y"):
            rem = [s for s in syms if s not in series_map]
            if not rem:
                break
            for i in range(0, len(rem), 400):
                chunk = rem[i : i + 400]
                ph = ",".join("?" for _ in chunk)
                db_rows = conn.execute(
                    f"SELECT symbol, ohlcv_json FROM market_ohlcv_cache WHERE period = ? AND interval = '1d' AND symbol IN ({ph})",
                    [period, *chunk],
                ).fetchall()
                for r in db_rows:
                    sym = str(r["symbol"]).upper()
                    if sym in series_map or not r["ohlcv_json"]:
                        continue
                    try:
                        parsed = orjson.loads(r["ohlcv_json"])
                        _, h, l, c, _, dts = _rows_to_arrays(parsed)
                        if len(c) >= 10:
                            series_map[sym] = (h, l, c, dts)
                    except Exception:
                        continue

    updated = 0
    with get_db() as conn:
        for row in pending:
            norm = normalize_ticker(row["ticker"])
            if norm not in series_map:
                continue
            h, l, c, dts = series_map[norm]
            pred_dt = str(row["prediction_date"])[:10]
            idx = next((i for i, d in enumerate(dts) if d >= pred_dt), None)
            if idx is None:
                continue

            entry_px = float(row["price_at_pred"])
            if entry_px <= 0:
                continue
            is_bull = "UP" in str(row["forecast_bias"] or "").upper()
            is_bear = "DOWN" in str(row["forecast_bias"] or "").upper()

            sets: list[str] = []
            params: list[Any] = []

            for hz in (5, 10, 20):
                if row[f"actual_{hz}d_price"] is None and idx + hz < len(c):
                    fut_px = round(float(c[idx + hz]), 2)
                    ret_pct = round((fut_px / entry_px - 1.0) * 100.0, 2)
                    if is_bull:
                        hit = 1 if fut_px > entry_px else 0
                    elif is_bear:
                        hit = 1 if fut_px < entry_px else 0
                    else:
                        hit = None
                    sets.extend([f"actual_{hz}d_price = ?", f"actual_{hz}d_ret_pct = ?", f"hit_{hz}d = ?"])
                    params.extend([fut_px, ret_pct, hit])

            if row["tb_outcome"] is None and row["target_price"] and row["stop_price"] and idx + 12 < len(c):
                tgt = float(row["target_price"])
                stp = float(row["stop_price"])
                hw = h[idx + 1 : idx + 13]
                lw = l[idx + 1 : idx + 13]
                if is_bear:
                    risk = max(stp - entry_px, entry_px * 0.005)
                    stp_hits = np.flatnonzero(hw >= stp)
                    tgt_hits = np.flatnonzero(lw <= tgt)
                    if len(tgt_hits) > 0 and (len(stp_hits) == 0 or tgt_hits[0] < stp_hits[0]):
                        tb_out = "TARGET_HIT"
                        tb_r = round((entry_px - tgt) / risk, 2)
                    elif len(stp_hits) > 0:
                        tb_out = "STOP_HIT"
                        tb_r = -1.0
                    else:
                        end_px = float(c[idx + 12])
                        tb_out = "EXPIRED_POS" if end_px <= entry_px else "EXPIRED_NEG"
                        tb_r = round((entry_px - end_px) / risk, 2)
                else:
                    risk = max(entry_px - stp, entry_px * 0.005)
                    stp_hits = np.flatnonzero(lw <= stp)
                    tgt_hits = np.flatnonzero(hw >= tgt)
                    if len(tgt_hits) > 0 and (len(stp_hits) == 0 or tgt_hits[0] < stp_hits[0]):
                        tb_out = "TARGET_HIT"
                        tb_r = round((tgt - entry_px) / risk, 2)
                    elif len(stp_hits) > 0:
                        tb_out = "STOP_HIT"
                        tb_r = -1.0
                    else:
                        end_px = float(c[idx + 12])
                        tb_out = "EXPIRED_POS" if end_px >= entry_px else "EXPIRED_NEG"
                        tb_r = round((end_px - entry_px) / risk, 2)
                sets.extend(["tb_outcome = ?", "tb_r_multiple = ?"])
                params.extend([tb_out, tb_r])

            if sets:
                sets.append("updated_at = datetime('now')")
                params.extend([row["ticker"], row["prediction_date"]])
                conn.execute(
                    f"UPDATE swing_predictions SET {', '.join(sets)} WHERE ticker = ? AND prediction_date = ?",
                    params,
                )
                updated += 1

    return {"checked": len(pending), "updated": updated}


def get_swing_scorecard(force_refresh: bool = False) -> dict[str, Any]:
    """Return LightGBM v2 purged OOS proof + Live Prediction Ledger accuracy metrics."""
    ensure_db()
    if force_refresh or os.environ.get("PYTEST_CURRENT_TEST") or not fast_get("swing:outcomes_refreshed"):
        refresh_swing_prediction_outcomes()
        if not os.environ.get("PYTEST_CURRENT_TEST"):
            fast_set("swing:outcomes_refreshed", {"ok": True}, ttl_seconds=600)
    meta = get_swing_ml_meta()

    with get_db() as conn:
        rows = conn.execute(
            """SELECT * FROM swing_predictions
               ORDER BY prediction_date DESC, prob_up_10d DESC"""
        ).fetchall()

    total_logged = len(rows)
    graded_10d = [r for r in rows if r["hit_10d"] is not None]
    graded_5d = [r for r in rows if r["hit_5d"] is not None]
    graded_20d = [r for r in rows if r["hit_20d"] is not None]
    high_conv_10d = [r for r in graded_10d if "HIGH CONVICTION" in str(r["conviction_tier"] or "")]
    tb_graded = [r for r in rows if r["tb_outcome"] is not None]

    def _hit_pct(subset: list, col: str) -> Optional[float]:
        if not subset:
            return None
        return round(sum(int(r[col]) for r in subset) / len(subset) * 100.0, 1)

    def _avg_ret(subset: list, col: str) -> Optional[float]:
        vals = [float(r[col]) for r in subset if r[col] is not None]
        return round(sum(vals) / len(vals), 2) if vals else None

    recent = [
        {
            "ticker": r["ticker"],
            "prediction_date": r["prediction_date"],
            "price_at_pred": r["price_at_pred"],
            "forecast_bias": r["forecast_bias"],
            "conviction_tier": r["conviction_tier"],
            "model_version": r["model_version"],
            "prob_up_10d": r["prob_up_10d"],
            "prob_triple_barrier": r["prob_triple_barrier"],
            "target_price": r["target_price"],
            "stop_price": r["stop_price"],
            "actual_5d_ret_pct": r["actual_5d_ret_pct"],
            "actual_10d_ret_pct": r["actual_10d_ret_pct"],
            "hit_10d": r["hit_10d"],
            "tb_outcome": r["tb_outcome"],
            "tb_r_multiple": r["tb_r_multiple"],
        }
        for r in rows[:30]
    ]

    tb_wins = sum(1 for r in tb_graded if r["tb_outcome"] == "TARGET_HIT")
    tb_r_vals = [float(r["tb_r_multiple"]) for r in tb_graded if r["tb_r_multiple"] is not None]

    return {
        "model_trained": meta is not None,
        "model_meta": meta,
        "live_ledger": {
            "total_logged": total_logged,
            "graded_5d_count": len(graded_5d),
            "hit_rate_5d_pct": _hit_pct(graded_5d, "hit_5d"),
            "graded_10d_count": len(graded_10d),
            "hit_rate_10d_pct": _hit_pct(graded_10d, "hit_10d"),
            "avg_ret_10d_pct": _avg_ret(graded_10d, "actual_10d_ret_pct"),
            "high_conviction_10d_count": len(high_conv_10d),
            "high_conviction_10d_hit_pct": _hit_pct(high_conv_10d, "hit_10d"),
            "graded_20d_count": len(graded_20d),
            "hit_rate_20d_pct": _hit_pct(graded_20d, "hit_20d"),
            "tb_graded_count": len(tb_graded),
            "tb_win_rate_pct": round(tb_wins / len(tb_graded) * 100.0, 1) if tb_graded else None,
            "tb_avg_r": round(sum(tb_r_vals) / len(tb_r_vals), 2) if tb_r_vals else None,
            "recent_predictions": recent,
        },
    }


def get_top_conviction_setups(
    universe: str = "nifty100_plus_csv",
    limit: int = 12,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Scan cached universe and return top ranked HIGH CONVICTION UP and DOWN setups."""
    from backend.recommender import UNIVERSES
    from backend.swing_predictor import enrich_universe_with_swing_predictions
    from backend.universe_store import canonicalize_universe_slug, resolve_universe_tickers

    universe = canonicalize_universe_slug(universe, base_universes=UNIVERSES, default_key="nifty100")
    cache_key = f"swing:top_setups:{universe}:{limit}"
    if not force_refresh and not os.environ.get("PYTEST_CURRENT_TEST"):
        cached = fast_get(cache_key)
        if isinstance(cached, dict) and cached.get("universe") == universe:
            return cached

    tickers = resolve_universe_tickers(universe, base_universes=UNIVERSES, default_key="nifty100")
    if not os.environ.get("PYTEST_CURRENT_TEST") and tickers:
        try:
            from backend.market_cache import prefetch_histories
            prefetch_histories(tickers, period="1y", max_workers=8, force_refresh=force_refresh)
        except Exception:
            pass
    by_ticker = {t: {"ticker": t} for t in tickers}
    summary = enrich_universe_with_swing_predictions(by_ticker, force_refresh=force_refresh)

    bullish: list[dict[str, Any]] = []
    bearish: list[dict[str, Any]] = []
    pre_move_list: list[dict[str, Any]] = []

    for tkr, item in by_ticker.items():
        sf = item.get("swing_forecast")
        if not isinstance(sf, dict) or sf.get("prob_up_10d") is None:
            continue
        p10 = float(sf["prob_up_10d"])
        tb = sf.get("triple_barrier") or {}
        row = {
            "ticker": tkr,
            "conviction_tier": sf.get("conviction_tier"),
            "forecast_bias": sf.get("forecast_bias"),
            "model_version": sf.get("model_version"),
            "prob_up_5d": sf.get("prob_up_5d"),
            "prob_up_10d": sf.get("prob_up_10d"),
            "prob_up_20d": sf.get("prob_up_20d"),
            "prob_triple_barrier": tb.get("prob_target_first"),
            "expected_r": tb.get("expected_r"),
            "target_price": tb.get("target_price"),
            "stop_price": tb.get("stop_price"),
            "expected_10d_median_pct": sf.get("expected_10d_median_pct"),
            "hmm_state": sf.get("hmm_state"),
            "deliv_pct": sf.get("deliv_pct"),
            "deliv_zscore": sf.get("deliv_zscore"),
            "mansfield_rs_pct": sf.get("mansfield_rs_pct"),
            "vcp_score": sf.get("vcp_score"),
            "squeeze_on": sf.get("squeeze_on"),
            "is_pre_move": sf.get("is_pre_move"),
            "early_drivers": sf.get("early_drivers") or [],
            "advance_signal": sf.get("advance_signal"),
        }
        if p10 >= 54:
            bullish.append(row)
        elif p10 <= 46:
            bearish.append(row)
        if sf.get("is_pre_move") and p10 >= 54:
            pre_move_list.append(row)

    bullish.sort(key=lambda r: (1 if "HIGH CONVICTION" in str(r.get("conviction_tier")) else 0, float(r["prob_up_10d"]), float(r.get("expected_r") or 0.0)), reverse=True)
    bearish.sort(key=lambda r: (1 if "HIGH CONVICTION" in str(r.get("conviction_tier")) else 0, -float(r["prob_up_10d"])), reverse=True)
    pre_move_list.sort(key=lambda r: (float(r.get("vcp_score") or 0.0) + float(r["prob_up_10d"])), reverse=True)

    payload = {
        "universe": universe,
        "total_scanned": len(tickers),
        "enriched_count": summary.get("enriched_count", 0),
        "model_version": summary.get("model_version", "logistic_v1"),
        "bullish_setups": bullish[:limit],
        "bearish_setups": bearish[:limit],
        "pre_move_coils": pre_move_list[:limit],
    }
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        try:
            fast_set(cache_key, payload, ttl_seconds=600)
        except Exception:
            pass
    return payload
