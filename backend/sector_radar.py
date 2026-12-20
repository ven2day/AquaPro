"""Sector Rotation RRG (RS-Ratio vs RS-Momentum), Breadth & Intra-Sector Move Predictor.

Identifies:
1. Sectors rotating BEFORE big headline breakouts (IMPROVING quadrant: RS-Momentum > 100
   turning up while RS-Ratio < 100, plus expanding %>20DMA breadth & delivery inflow)
2. Horizon outlook per sector: TODAY, TOMORROW / 1-2 DAYS, FEW DAYS (3-10D), or AVOID
3. Per-stock move direction inside every sector:
   - Likely to Go Up (Leader Breakout, Early Catch-Up / Sympathy, Trend Momentum)
   - Likely to Fall / Weak (Downside Risk, Lagging / Below 20 & 50 DMA)
"""

from __future__ import annotations

import math
import os
import threading
import time
from datetime import datetime
from typing import Any, Optional

import numpy as np

from backend.market_cache import is_nse_open, prefetch_histories
from backend.nse_delivery import get_delivery_metrics_batch
from backend.sector_catalog import NSE_CSV_SECTORS
from backend.signal_primitives import wilder_rsi
from backend.swing_predictor import compute_mansfield_rs
from tradingagents.utils.market_calendar import IST

_RADAR_LOCK = threading.Lock()
_RADAR_COMPUTE_LOCK = threading.Lock()
_RADAR_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        if val is None or val == "":
            return default
        n = float(val)
        return n if math.isfinite(n) else default
    except (TypeError, ValueError):
        return default


def _ema(arr: np.ndarray, span: int) -> np.ndarray:
    alpha = 2.0 / (span + 1.0)
    out = np.empty_like(arr, dtype=np.float64)
    out[0] = arr[0]
    for i in range(1, len(arr)):
        out[i] = alpha * arr[i] + (1.0 - alpha) * out[i - 1]
    return out


def _compute_rrg_metrics(
    sector_closes: np.ndarray,
    bench_closes: np.ndarray,
) -> dict[str, Any]:
    """Compute RS-Ratio (trend vs benchmark) and RS-Momentum (acceleration) centered at 100.0."""
    if len(sector_closes) < 40 or len(bench_closes) < 40:
        return {
            "rs_ratio": 100.0,
            "rs_momentum": 100.0,
            "quadrant": "LAGGING",
            "heading": "FLAT",
            "rs_momentum_delta_5d": 0.0,
            "rs_ratio_delta_5d": 0.0,
            "trail": [{"rs_ratio": 100.0, "rs_momentum": 100.0}],
        }

    rs_line = (sector_closes / np.maximum(bench_closes, 1e-6)) * 100.0
    fast = _ema(rs_line, 10)
    slow = _ema(rs_line, 45)
    # RS-Ratio > 100 when recent 10D relative strength outperforms 45D baseline
    rs_ratio_series = np.clip(100.0 + ((fast / np.maximum(slow, 1e-6)) - 1.0) * 150.0, 90.0, 110.0)

    # RS-Momentum > 100 when RS-Ratio itself is rising vs its 8-day smoothed baseline
    rs_ratio_ma = _ema(rs_ratio_series, 8)
    rs_mom_series = np.clip(100.0 + ((rs_ratio_series / np.maximum(rs_ratio_ma, 1e-6)) - 1.0) * 350.0, 90.0, 110.0)

    cur_r = round(float(rs_ratio_series[-1]), 2)
    cur_m = round(float(rs_mom_series[-1]), 2)
    prev5_idx = max(0, len(rs_ratio_series) - 6)
    prev10_idx = max(0, len(rs_ratio_series) - 11)
    d_r = round(cur_r - float(rs_ratio_series[prev5_idx]), 2)
    d_m = round(cur_m - float(rs_mom_series[prev5_idx]), 2)

    if cur_r >= 100.0 and cur_m >= 100.0:
        quadrant = "LEADING"
    elif cur_r >= 100.0 and cur_m < 100.0:
        quadrant = "WEAKENING"
    elif cur_r < 100.0 and cur_m >= 100.0:
        quadrant = "IMPROVING"
    else:
        quadrant = "LAGGING"

    if d_m > 0.35 and d_r >= 0:
        heading = "ROTATING_NE"
    elif d_m > 0.35:
        heading = "TURNING_UP"
    elif d_m < -0.35 and d_r < 0:
        heading = "ROTATING_SW"
    elif d_m < -0.35:
        heading = "COOLING"
    else:
        heading = "STEADY"

    trail_offsets = [-13, -11, -9, -7, -5, -3, -1]
    n_len = len(rs_ratio_series)
    trail_idxs = sorted(set(max(0, n_len + off) for off in trail_offsets))
    trail = [
        {
            "rs_ratio": round(float(rs_ratio_series[i]), 2),
            "rs_momentum": round(float(rs_mom_series[i]), 2),
            "days_ago": (n_len - 1 - i),
        }
        for i in trail_idxs
    ]

    return {
        "rs_ratio": cur_r,
        "rs_momentum": cur_m,
        "quadrant": quadrant,
        "heading": heading,
        "rs_momentum_delta_5d": d_m,
        "rs_ratio_delta_5d": d_r,
        "trail": trail,
    }


def _load_histories_fast(all_symbols: list[str], force_refresh: bool = False) -> dict[str, dict[str, np.ndarray | list[str]]]:
    """Load 1Y daily OHLCV arrays cleanly using cyclical Redis/SQLite fast path or prefetch fallback."""
    out: dict[str, dict[str, Any]] = {}
    is_test_mode = bool(os.environ.get("PYTEST_CURRENT_TEST")) or getattr(prefetch_histories, "__module__", "") != "backend.market_cache"

    if not is_test_mode and not force_refresh:
        try:
            from backend.cyclical import _load_fast_ohlcv_rows

            yf_syms = [s if s.startswith("^") or s.endswith(".NS") or s.endswith(".BO") else f"{s}.NS" for s in all_symbols]
            rows_map = _load_fast_ohlcv_rows(yf_syms, period="1y")
            for raw_sym, yf_sym in zip(all_symbols, yf_syms):
                rows = rows_map.get(yf_sym)
                if not rows or len(rows) < 25:
                    continue
                dates: list[str] = []
                opens: list[float] = []
                highs: list[float] = []
                lows: list[float] = []
                closes: list[float] = []
                vols: list[float] = []
                for row in rows:
                    c = _safe_float(row[4], -1.0)
                    if c <= 0:
                        continue
                    dates.append(str(row[0])[:10])
                    opens.append(_safe_float(row[1], c))
                    highs.append(_safe_float(row[2], c))
                    lows.append(_safe_float(row[3], c))
                    closes.append(c)
                    vols.append(_safe_float(row[5], 0.0))
                if len(closes) >= 25:
                    out[raw_sym] = {
                        "dates": dates,
                        "open": np.asarray(opens, dtype=np.float64),
                        "high": np.asarray(highs, dtype=np.float64),
                        "low": np.asarray(lows, dtype=np.float64),
                        "close": np.asarray(closes, dtype=np.float64),
                        "volume": np.asarray(vols, dtype=np.float64),
                    }
            if len(out) >= 30 or "^NSEI" in out:
                return out
        except Exception:
            pass

    yf_syms = [s if s.startswith("^") or s.endswith(".NS") or s.endswith(".BO") else f"{s}.NS" for s in all_symbols]
    frames = prefetch_histories(yf_syms, period="1y", interval="1d", max_workers=8, force_refresh=force_refresh)
    for raw_sym, yf_sym in zip(all_symbols, yf_syms):
        df = frames.get(yf_sym)
        if df is None or getattr(df, "empty", True) or "Close" not in df.columns:
            continue
        clean = df.dropna(subset=["Close"])
        if len(clean) < 25:
            continue
        c_arr = np.asarray(clean["Close"].values, dtype=np.float64)
        out[raw_sym] = {
            "dates": [str(idx)[:10] for idx in clean.index],
            "open": np.asarray(clean["Open"].values, dtype=np.float64) if "Open" in clean.columns else c_arr,
            "high": np.asarray(clean["High"].values, dtype=np.float64) if "High" in clean.columns else c_arr,
            "low": np.asarray(clean["Low"].values, dtype=np.float64) if "Low" in clean.columns else c_arr,
            "close": c_arr,
            "volume": np.asarray(clean["Volume"].values, dtype=np.float64) if "Volume" in clean.columns else np.zeros_like(c_arr),
        }
    return out


def _score_stock_move(
    *,
    symbol: str,
    sector_slug: str,
    sector_name: str,
    stock_data: dict[str, Any],
    bench_closes: Optional[np.ndarray],
    bench_dates: Optional[list[str]],
    deliv_info: Optional[dict[str, Any]],
) -> Optional[dict[str, Any]]:
    closes: np.ndarray = stock_data["close"]
    vols: np.ndarray = stock_data["volume"]
    dates: list[str] = stock_data["dates"]
    n = len(closes)
    if n < 25:
        return None

    cur = float(closes[-1])
    prev1 = float(closes[-2]) if n >= 2 else cur
    prev5 = float(closes[-6]) if n >= 6 else float(closes[0])
    prev20 = float(closes[-21]) if n >= 21 else float(closes[0])

    ret_1d = round(((cur / prev1) - 1.0) * 100.0, 2) if prev1 > 0 else 0.0
    ret_5d = round(((cur / prev5) - 1.0) * 100.0, 2) if prev5 > 0 else 0.0
    ret_20d = round(((cur / prev20) - 1.0) * 100.0, 2) if prev20 > 0 else 0.0

    sma20 = float(np.mean(closes[-20:])) if n >= 20 else cur
    sma50 = float(np.mean(closes[-50:])) if n >= 50 else float(np.mean(closes))
    above_20 = cur > sma20
    above_50 = cur > sma50
    dist_sma20_pct = round(((cur / sma20) - 1.0) * 100.0, 2) if sma20 > 0 else 0.0

    high_52w = float(np.max(stock_data["high"][-min(252, n) :]))
    dist_52w_pct = round(((cur / high_52w) - 1.0) * 100.0, 2) if high_52w > 0 else 0.0

    rsi_14 = round(wilder_rsi(closes, period=14), 1)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
    avg_vol20 = float(np.mean(vols[-21:-1])) if n >= 22 else float(np.mean(vols[:-1])) if n >= 2 else 0.0
    vol_ratio = round(float(vols[-1]) / avg_vol20, 2) if avg_vol20 > 0 and vols[-1] > 0 else 1.0

    rs_info = compute_mansfield_rs(closes, dates, bench_closes, bench_dates)
    mrs = _safe_float(rs_info.get("mansfield_rs_pct"), 0.0)
    rs_slope = _safe_float(rs_info.get("rs_slope_10d"), 0.0)
    rs_rating = str(rs_info.get("rs_rating") or "N/A")

    stock_rrg = None
    if bench_closes is not None and bench_dates is not None and len(bench_dates) >= 40:
        bmap = {d: float(v) for d, v in zip(bench_dates, bench_closes) if v > 0}
        al_s: list[float] = []
        al_b: list[float] = []
        for d, c in zip(dates, closes):
            bc = bmap.get(d)
            if bc is not None and bc > 0 and c > 0:
                al_s.append(float(c))
                al_b.append(bc)
        if len(al_s) >= 40:
            stock_rrg = _compute_rrg_metrics(np.asarray(al_s, dtype=np.float64), np.asarray(al_b, dtype=np.float64))

    deliv_z = _safe_float((deliv_info or {}).get("deliv_zscore"), 0.0) if deliv_info else None
    deliv_pct = _safe_float((deliv_info or {}).get("deliv_pct"), 0.0) if deliv_info else None

    # --- Bullish Move Potential (0..100) ---
    up_score = 32.0
    up_reasons: list[str] = []

    if mrs >= 3.0 and rs_slope > 0:
        up_score += 20.0
        up_reasons.append(f"RS Leader +{mrs:.1f}%")
    elif mrs > 0 or rs_slope >= 1.2:
        up_score += 13.0
        up_reasons.append(f"Outperforming RS ({mrs:+.1f}%)")
    elif rs_slope >= 0.8:
        up_score += 8.0
        up_reasons.append(f"RS turning up (+{rs_slope:.1f})")

    if above_20 and above_50:
        up_score += 14.0
        up_reasons.append("Above 20 & 50 DMA")
    elif above_20:
        up_score += 10.0
        up_reasons.append("Reclaimed 20 DMA")
    elif -3.0 <= dist_sma20_pct <= 0.0 and ret_1d > 0.4:
        up_score += 6.0
        up_reasons.append("Bouncing toward 20 DMA")

    if deliv_z is not None and deliv_z >= 1.2:
        up_score += 14.0
        up_reasons.append(f"Delivery surge +{deliv_z:.1f}σ")
    elif deliv_z is not None and deliv_z >= 0.4:
        up_score += 8.0
        up_reasons.append(f"Rising delivery +{deliv_z:.1f}σ")

    if vol_ratio >= 1.6 and ret_1d > 0:
        up_score += 12.0
        up_reasons.append(f"Vol expansion {vol_ratio:.1f}x")
    elif vol_ratio >= 1.2 and ret_1d > 0:
        up_score += 6.0

    if 50.0 <= rsi_14 <= 70.0:
        up_score += 10.0
    elif 40.0 <= rsi_14 < 50.0 and ret_1d > 0.5:
        up_score += 7.0
        up_reasons.append(f"Early RSI bounce ({rsi_14:.0f})")
    elif rsi_14 > 78.0:
        up_score -= 10.0  # Overbought short-term pullback risk

    if ret_5d > 1.5:
        up_score += 6.0
    if -6.0 <= dist_52w_pct <= 0.0:
        up_score += 6.0
        up_reasons.append("Near 52W breakout")

    up_score = round(max(0.0, min(100.0, up_score)), 1)

    # --- Bearish / Fall Risk Score (0..100) ---
    down_score = 22.0
    down_reasons: list[str] = []

    if mrs <= -4.0 and rs_slope < 0:
        down_score += 22.0
        down_reasons.append(f"Weak RS {mrs:.1f}%")
    elif mrs < -1.5:
        down_score += 12.0
        down_reasons.append(f"Lagging NIFTY ({mrs:.1f}%)")

    if not above_20 and not above_50:
        down_score += 18.0
        down_reasons.append("Below 20 & 50 DMA")
    elif not above_20:
        down_score += 10.0
        down_reasons.append("Lost 20 DMA")

    if ret_5d <= -3.0:
        down_score += 14.0
        down_reasons.append(f"5D drop {ret_5d:.1f}%")
    if ret_1d <= -1.2 and vol_ratio >= 1.3:
        down_score += 14.0
        down_reasons.append(f"Heavy sell vol {vol_ratio:.1f}x")
    if rsi_14 < 40.0:
        down_score += 10.0
        down_reasons.append(f"Weak RSI {rsi_14:.0f}")
    elif rsi_14 >= 80.0 and ret_1d < 0:
        down_score += 12.0
        down_reasons.append(f"Overbought reversal (RSI {rsi_14:.0f})")
    if deliv_z is not None and deliv_z < -0.5 and ret_1d < 0:
        down_score += 6.0

    down_score = round(max(0.0, min(100.0, down_score)), 1)

    return {
        "symbol": symbol,
        "sector_slug": sector_slug,
        "sector": sector_name,
        "last_price": round(cur, 2),
        "day_change_pct": ret_1d,
        "ret_5d_pct": ret_5d,
        "ret_20d_pct": ret_20d,
        "above_20dma": above_20,
        "above_50dma": above_50,
        "dist_sma20_pct": dist_sma20_pct,
        "dist_52w_high_pct": dist_52w_pct,
        "rsi_14": rsi_14,
        "vol_ratio": vol_ratio,
        "mansfield_rs_pct": round(mrs, 2) if rs_info.get("available") else None,
        "rs_slope_10d": round(rs_slope, 2) if rs_info.get("available") else None,
        "rs_rating": rs_rating,
        "deliv_zscore": round(deliv_z, 2) if deliv_z is not None else None,
        "deliv_pct": round(deliv_pct, 1) if deliv_pct is not None else None,
        "up_score": up_score,
        "down_score": down_score,
        "up_reasons": up_reasons[:4],
        "down_reasons": down_reasons[:4],
        "rrg": stock_rrg,
    }


def _classify_stock_within_sector(stock: dict[str, Any], sector_quadrant: str, sector_ret_20d: float) -> dict[str, Any]:
    """Final sector-context adjustments + plain setup tags."""
    up = float(stock["up_score"])
    dn = float(stock["down_score"])
    sec_alpha = round(float(stock["ret_20d_pct"]) - sector_ret_20d, 2)
    stock["sector_alpha_20d"] = sec_alpha

    if sector_quadrant in ("LEADING", "IMPROVING"):
        up = min(100.0, up + 5.0)
        if not stock["above_20dma"] and stock["day_change_pct"] > 0 and (stock["deliv_zscore"] or 0) > 0.2:
            up = min(100.0, up + 4.0)
            if "Sector Catch-Up" not in stock["up_reasons"]:
                stock["up_reasons"] = [*stock["up_reasons"][:3], f"{sector_quadrant.title()} sector tailwind"]
    elif sector_quadrant == "LAGGING":
        dn = min(100.0, dn + 6.0)
        if "Lagging sector drag" not in stock["down_reasons"]:
            stock["down_reasons"] = [*stock["down_reasons"][:3], "Lagging sector drag"]

    stock["up_score"] = round(up, 1)
    stock["down_score"] = round(dn, 1)

    if up >= 66.0 and up > dn + 12.0:
        outlook = "STRONG_UP"
        if stock["above_20dma"] and (stock["mansfield_rs_pct"] or 0) >= 2.0:
            setup_type = "Leader Breakout"
        else:
            setup_type = "Early Turn / Accumulation"
    elif up >= 55.0 and up > dn + 6.0:
        outlook = "EARLY_UP"
        setup_type = "Catch-Up / Sympathy" if not stock["above_50dma"] else "Momentum Setup"
    elif dn >= 58.0 and dn >= up:
        outlook = "RISK_DOWN"
        setup_type = "Downside Risk / Lagging"
    else:
        outlook = "NEUTRAL"
        setup_type = "Range / Watch"

    stock["outlook"] = outlook
    stock["setup_type"] = setup_type
    stock["reason"] = (
        " · ".join(stock["up_reasons"])
        if outlook in ("STRONG_UP", "EARLY_UP") and stock["up_reasons"]
        else (" · ".join(stock["down_reasons"]) if outlook == "RISK_DOWN" and stock["down_reasons"] else "Neutral consolidation")
    )
    return stock


def _build_sector_index_closes(
    constituents: list[dict[str, Any]],
    bench_dates: list[str],
) -> np.ndarray:
    """Build equal-weight chained sector index aligned strictly to benchmark trading dates."""
    n_days = len(bench_dates)
    if n_days == 0 or not constituents:
        return np.ones(n_days, dtype=np.float64) * 100.0

    date_to_idx = {d: i for i, d in enumerate(bench_dates)}
    ret_sum = np.zeros(n_days, dtype=np.float64)
    ret_cnt = np.zeros(n_days, dtype=np.float64)

    for sdata in constituents:
        sdates = sdata["dates"]
        sclose = sdata["close"]
        prev_c: Optional[float] = None
        for d, c in zip(sdates, sclose):
            idx = date_to_idx.get(d)
            if idx is None:
                prev_c = float(c)
                continue
            if prev_c is not None and prev_c > 0 and c > 0:
                daily_r = (float(c) / prev_c) - 1.0
                if -0.25 <= daily_r <= 0.25:  # filter unadjusted split spikes
                    ret_sum[idx] += daily_r
                    ret_cnt[idx] += 1.0
            prev_c = float(c)

    mean_ret = np.where(ret_cnt > 0, ret_sum / np.maximum(ret_cnt, 1.0), 0.0)
    idx_curve = np.cumprod(1.0 + mean_ret) * 100.0
    return idx_curve


def compute_sector_radar(force_refresh: bool = False) -> dict[str, Any]:
    """Compute full 15-sector RRG rotation, breadth, horizon outlook, and per-stock UP/DOWN picks."""
    now_ist = datetime.now(IST)
    market_open = bool(is_nse_open(now_ist))
    ttl_s = 120.0 if market_open else 900.0
    fast_key = "sector_radar:v2"

    is_test_mode = bool(os.environ.get("PYTEST_CURRENT_TEST"))
    now_mono = time.monotonic()

    if not force_refresh and not is_test_mode:
        with _RADAR_LOCK:
            cached = _RADAR_CACHE.get(fast_key)
            if cached and (now_mono - cached[0]) < ttl_s:
                return cached[1]
        try:
            from backend.fast_store import fast_get

            fhit = fast_get(fast_key)
            if isinstance(fhit, dict) and fhit.get("sectors"):
                with _RADAR_LOCK:
                    _RADAR_CACHE[fast_key] = (now_mono, fhit)
                return fhit
        except Exception:
            pass

    with _RADAR_COMPUTE_LOCK:
        # Re-check cache after lock acquisition (singleflight)
        if not force_refresh and not is_test_mode:
            with _RADAR_LOCK:
                cached = _RADAR_CACHE.get(fast_key)
                if cached and (time.monotonic() - cached[0]) < ttl_s:
                    return cached[1]

        all_sector_syms: list[str] = []
        seen: set[str] = set()
        for meta in NSE_CSV_SECTORS.values():
            for sym in meta.get("symbols", []):
                if sym not in seen:
                    seen.add(sym)
                    all_sector_syms.append(sym)

        hist_map = _load_histories_fast(["^NSEI", *all_sector_syms], force_refresh=force_refresh)
        bench = hist_map.get("^NSEI")
        bench_closes = bench["close"] if bench else None
        bench_dates = bench["dates"] if bench else None

        deliv_map: dict[str, dict[str, Any]] = {}
        try:
            deliv_map = get_delivery_metrics_batch(all_sector_syms)
        except Exception:
            deliv_map = {}

        nifty_ret_20d = 0.0
        if bench_closes is not None and len(bench_closes) >= 21:
            b_now = float(bench_closes[-1])
            b_20 = float(bench_closes[-21])
            if b_20 > 0:
                nifty_ret_20d = round(((b_now / b_20) - 1.0) * 100.0, 2)

        sectors_out: list[dict[str, Any]] = []
        for slug, meta in NSE_CSV_SECTORS.items():
            syms = list(meta.get("symbols") or [])
            constituents = [hist_map[s] for s in syms if s in hist_map]
            if not constituents:
                continue

            if bench_dates is not None and bench_closes is not None and len(bench_dates) >= 40:
                sec_curve = _build_sector_index_closes(constituents, bench_dates)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
                rrg = _compute_rrg_metrics(sec_curve, bench_closes)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            else:
                rrg = {
                    "rs_ratio": 100.0,
                    "rs_momentum": 100.0,
                    "quadrant": "LAGGING",
                    "heading": "FLAT",
                    "rs_momentum_delta_5d": 0.0,
                    "rs_ratio_delta_5d": 0.0,
                    "trail": [{"rs_ratio": 100.0, "rs_momentum": 100.0}],
                }

            raw_stocks: list[dict[str, Any]] = []
            for s in syms:
                sdata = hist_map.get(s)
                if not sdata:
                    continue
                st = _score_stock_move(
                    symbol=s,
                    sector_slug=slug,
                    sector_name=meta["short_name"],
                    stock_data=sdata,
                    bench_closes=bench_closes,  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
                    bench_dates=bench_dates,  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
                    deliv_info=deliv_map.get(s),
                )
                if st:
                    raw_stocks.append(st)

            if not raw_stocks:
                continue

            n_st = len(raw_stocks)
            avg_1d = round(float(np.mean([s["day_change_pct"] for s in raw_stocks])), 2)
            avg_5d = round(float(np.mean([s["ret_5d_pct"] for s in raw_stocks])), 2)
            avg_20d = round(float(np.mean([s["ret_20d_pct"] for s in raw_stocks])), 2)
            pct_20dma = round((sum(1 for s in raw_stocks if s["above_20dma"]) / n_st) * 100.0, 1)
            pct_50dma = round((sum(1 for s in raw_stocks if s["above_50dma"]) / n_st) * 100.0, 1)
            adv_count = sum(1 for s in raw_stocks if s["day_change_pct"] > 0)
            dec_count = sum(1 for s in raw_stocks if s["day_change_pct"] < 0)
            adv_pct = round((adv_count / n_st) * 100.0, 1)

            deliv_vals = [s["deliv_zscore"] for s in raw_stocks if s["deliv_zscore"] is not None]
            avg_deliv_z = round(float(np.mean(deliv_vals)), 2) if deliv_vals else 0.0
            rs_vs_nifty_20d = round(avg_20d - nifty_ret_20d, 2)

            # Contextualize each stock against its sector
            scored_stocks = [
                _classify_stock_within_sector(st, rrg["quadrant"], avg_20d) for st in raw_stocks
            ]
            top_up = sorted(scored_stocks, key=lambda x: (x["up_score"], -x["down_score"]), reverse=True)
            top_down = sorted(scored_stocks, key=lambda x: (x["down_score"], -x["up_score"]), reverse=True)

            # Compute Sector Growth Potential Score (0..100)
            pot_score = 25.0
            q = rrg["quadrant"]
            if q == "IMPROVING":
                pot_score += 24.0
            elif q == "LEADING":
                pot_score += 20.0
            elif q == "WEAKENING":
                pot_score += 6.0

            pot_score += max(-10.0, min(18.0, (rrg["rs_momentum"] - 100.0) * 4.5))
            pot_score += max(-6.0, min(10.0, rrg["rs_momentum_delta_5d"] * 3.0))
            pot_score += min(16.0, (pct_20dma / 100.0) * 16.0)
            pot_score += min(8.0, (adv_pct / 100.0) * 8.0)
            pot_score += max(-4.0, min(9.0, avg_deliv_z * 6.0))
            pot_score = round(max(0.0, min(100.0, pot_score)), 1)

            # Timing Horizon Classification
            if adv_pct >= 62.0 and avg_1d >= 0.5 and q in ("LEADING", "IMPROVING") and pot_score >= 58.0:
                horizon = "TODAY"
                horizon_label = "Strong Today (Active Flow)"
            elif q == "IMPROVING" and rrg["rs_momentum_delta_5d"] > 0 and pot_score >= 52.0:
                horizon = "TOMORROW"
                horizon_label = "Tomorrow / 1-2 Days (Early Turn)"
            elif q in ("LEADING", "IMPROVING") and pot_score >= 50.0:
                horizon = "FEW_DAYS"
                horizon_label = "Next 3-10 Days (Trend)"
            elif q == "WEAKENING":
                horizon = "COOLING"
                horizon_label = "Cooling / Profit-Take"
            else:
                horizon = "AVOID"
                horizon_label = "Lagging / Weak"

            sectors_out.append(
                {
                    "slug": slug,
                    "name": meta["name"],
                    "short_name": meta["short_name"],
                    "stocks_count": n_st,
                    "potential_score": pot_score,
                    "horizon": horizon,
                    "horizon_label": horizon_label,
                    "quadrant": rrg["quadrant"],
                    "heading": rrg["heading"],
                    "rs_ratio": rrg["rs_ratio"],
                    "rs_momentum": rrg["rs_momentum"],
                    "rs_ratio_delta_5d": rrg["rs_ratio_delta_5d"],
                    "rs_momentum_delta_5d": rrg["rs_momentum_delta_5d"],
                    "trail": rrg["trail"],
                    "ret_1d_pct": avg_1d,
                    "ret_5d_pct": avg_5d,
                    "ret_20d_pct": avg_20d,
                    "rs_vs_nifty_20d": rs_vs_nifty_20d,
                    "pct_above_20dma": pct_20dma,
                    "pct_above_50dma": pct_50dma,
                    "adv_count": adv_count,
                    "dec_count": dec_count,
                    "adv_pct": adv_pct,
                    "avg_deliv_zscore": avg_deliv_z,
                    "top_up_stocks": top_up[:8],
                    "top_down_stocks": top_down[:6],
                    "stocks": top_up,
                }
            )

        sectors_out.sort(key=lambda x: x["potential_score"], reverse=True)

        summary_buckets = {
            "today": [s for s in sectors_out if s["horizon"] == "TODAY"],
            "tomorrow": [s for s in sectors_out if s["horizon"] == "TOMORROW"],
            "few_days": [s for s in sectors_out if s["horizon"] == "FEW_DAYS"],
            "avoid": [s for s in sectors_out if s["horizon"] in ("COOLING", "AVOID")],
        }

        payload = {
            "generated_at": now_ist.isoformat(timespec="seconds"),
            "generated_at_ist": now_ist.strftime("%Y-%m-%d %H:%M IST"),
            "market_open": market_open,
            "benchmark": "NIFTY 50",
            "nifty_ret_20d": nifty_ret_20d,
            "sectors_count": len(sectors_out),
            "summary_buckets": {
                k: [
                    {
                        "slug": s["slug"],
                        "short_name": s["short_name"],
                        "potential_score": s["potential_score"],
                        "quadrant": s["quadrant"],
                        "ret_1d_pct": s["ret_1d_pct"],
                        "ret_5d_pct": s["ret_5d_pct"],
                        "top_picks": [st["symbol"] for st in s["top_up_stocks"][:3]],
                    }
                    for s in lst
                ]
                for k, lst in summary_buckets.items()
            },
            "sectors": sectors_out,
        }

        if sectors_out and not is_test_mode:
            with _RADAR_LOCK:
                _RADAR_CACHE[fast_key] = (time.monotonic(), payload)
            try:
                from backend.fast_store import fast_set

                fast_set(fast_key, payload, ttl_seconds=ttl_s)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            except Exception:
                pass

        return payload


def get_sector_radar_overview(force_refresh: bool = False) -> dict[str, Any]:
    """Return full Sector Radar summary + 15 sectors (with top UP/DOWN picks per sector)."""
    full = compute_sector_radar(force_refresh=force_refresh)
    compact_sectors = [
        {k: v for k, v in s.items() if k != "stocks"}
        for s in full.get("sectors", [])
    ]
    return {
        **{k: v for k, v in full.items() if k != "sectors"},
        "sectors": compact_sectors,
    }


def get_sector_drilldown(sector_slug: str, force_refresh: bool = False) -> dict[str, Any]:
    """Return every constituent stock inside one sector ranked by UP and DOWN scores."""
    full = compute_sector_radar(force_refresh=force_refresh)
    slug = (sector_slug or "").strip().lower()
    sec = next((s for s in full.get("sectors", []) if s["slug"].lower() == slug or s["short_name"].lower() == slug), None)
    if not sec:
        return {"error": f"Sector '{sector_slug}' not found.", "available": [s["slug"] for s in full.get("sectors", [])]}
    return {
        "generated_at_ist": full.get("generated_at_ist"),
        "benchmark": full.get("benchmark"),
        "nifty_ret_20d": full.get("nifty_ret_20d"),
        "sector": sec,
    }


def warm_sector_radar_cache() -> None:
    try:
        compute_sector_radar(force_refresh=False)
    except Exception:
        pass
