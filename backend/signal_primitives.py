"""Canonical technical indicator & signal primitives shared across AquaPro engines.

Single source of truth used by `recommender.py`, `simulation.py`, `scanner.py`,
`forward_tester.py`, `performance.py`, and `aquapro/indicators.py` so backtests,
live scans, forward tests, and protection checks never disagree on signal math.
"""

from __future__ import annotations

from datetime import datetime, timezone
import math
from typing import Any, Optional

import numpy as np

from tradingagents.utils.market_calendar import IST


def wilder_rsi(closes: Any, period: int = 14) -> Optional[float]:
    """Wilder's smoothed RSI guarded against NaN/Inf and flat series."""
    arr = np.asarray(closes, dtype=float)
    arr = arr[np.isfinite(arr)]
    if len(arr) < period + 1:
        return None
    deltas = np.diff(arr)
    gains = np.where(deltas > 0, deltas, 0.0)
    losses = np.where(deltas < 0, -deltas, 0.0)
    avg_g = float(np.mean(gains[:period]))
    avg_l = float(np.mean(losses[:period]))
    for i in range(period, len(deltas)):
        avg_g = (avg_g * (period - 1) + float(gains[i])) / period
        avg_l = (avg_l * (period - 1) + float(losses[i])) / period
    if not math.isfinite(avg_g) or not math.isfinite(avg_l):
        return None
    if avg_l <= 1e-12:
        return 100.0 if avg_g > 0 else 50.0
    rs = avg_g / avg_l
    val = 100.0 - 100.0 / (1.0 + rs)
    return float(val) if math.isfinite(val) else None


def compute_atr14(highs: Any, lows: Any, closes: Any, period: int = 14) -> float:
    """Compute 14-bar Average True Range with safe fallback for short series."""
    h = np.asarray(highs, dtype=float)
    l = np.asarray(lows, dtype=float)
    c = np.asarray(closes, dtype=float)
    if len(c) == 0:
        return 0.0
    cur_c = float(c[-1]) if math.isfinite(c[-1]) else 0.0
    if len(c) >= period + 1:
        prev_c = c[-(period + 1) : -1]
        tr = np.maximum(
            h[-period:] - l[-period:],
            np.maximum(np.abs(h[-period:] - prev_c), np.abs(l[-period:] - prev_c)),
        )
        tr = tr[np.isfinite(tr)]
        if len(tr) > 0:
            atr = float(np.mean(tr))
            if math.isfinite(atr) and atr > 0:
                return atr
    bar_range = float(h[-1] - l[-1]) if (math.isfinite(h[-1]) and math.isfinite(l[-1])) else 0.0
    return max(cur_c * 0.015, bar_range)


def partial_day_volume_ratio(
    volumes: Any,
    current_volume: float,
    *,
    is_intraday: bool = False,
    bar_is_forming: bool = False,
    lookback: int = 20,
    now_ist: Optional[datetime] = None,
) -> tuple[float, float, float]:
    """Return `(vol_ratio, avg_volume, effective_volume)` using strictly prior bars.

    Never fabricates a `1.0` fallback when prior average volume is zero.
    """
    vols = np.asarray(volumes, dtype=float)
    prior = vols[-(lookback + 1) : -1] if len(vols) >= lookback + 1 else vols[:-1]
    prior = prior[np.isfinite(prior) & (prior >= 0)]
    avg_volume = float(np.mean(prior)) if len(prior) > 0 else 0.0
    if not math.isfinite(avg_volume) or avg_volume <= 0:
        avg_volume = 0.0

    cur_vol = float(current_volume) if math.isfinite(current_volume) and current_volume > 0 else 0.0
    effective_volume = cur_vol
    if not is_intraday and bar_is_forming and cur_vol > 0:
        dt_ist = now_ist or datetime.now(timezone.utc).astimezone(IST)
        mins_open = max(15, (dt_ist.hour * 60 + dt_ist.minute) - (9 * 60 + 15))
        if 15 <= mins_open < 375:
            effective_volume = cur_vol * min(4.0, 375.0 / mins_open)

    vol_ratio = (effective_volume / avg_volume) if (avg_volume > 0 and effective_volume > 0) else 0.0
    return vol_ratio, avg_volume, effective_volume


def prior_sr_bounds(highs: Any, lows: Any, lookback: int = 60) -> tuple[float, float]:
    """Return `(recent_high, recent_low)` over strictly prior bars (excluding `[-1]`)."""
    h = np.asarray(highs, dtype=float)
    l = np.asarray(lows, dtype=float)
    if len(h) > 1:
        h_slice = h[-(lookback + 1) : -1]
        l_slice = l[-(lookback + 1) : -1]
    else:
        h_slice = h
        l_slice = l
    h_valid = h_slice[np.isfinite(h_slice)]
    l_valid = l_slice[np.isfinite(l_slice)]
    recent_high = float(np.max(h_valid)) if len(h_valid) > 0 else float(h[-1])
    recent_low = float(np.min(l_valid)) if len(l_valid) > 0 else float(l[-1])
    return recent_high, recent_low


def classify_gap(
    current_open: float,
    current_close: float,
    prev_close: float,
    min_gap_pct: float = 2.0,
) -> Optional[dict[str, Any]]:
    """Classify gap-up / gap-down continuation vs fade against prior close."""
    if prev_close <= 0 or not (
        math.isfinite(current_open) and math.isfinite(current_close) and math.isfinite(prev_close)
    ):
        return None
    gap_pct = (current_open - prev_close) / prev_close * 100.0
    if abs(gap_pct) < min_gap_pct:
        return None
    if gap_pct > 0:
        if current_close <= prev_close:
            return {
                "weight_key": "gap_up_open",
                "type": "Gap Up (Filled / Fade)",
                "direction": "FADE",
                "value": f"+{gap_pct:.2f}% faded",
                "gap_pct": gap_pct,
            }
        return {
            "weight_key": "gap_up_filled",
            "type": "Gap Up (Held)",
            "direction": "BULLISH",
            "value": f"+{gap_pct:.2f}%",
            "gap_pct": gap_pct,
        }
    if current_close >= prev_close:
        return {
            "weight_key": "gap_down_filled",
            "type": "Gap Down (Filled - Reversal)",
            "direction": "BULLISH",
            "value": f"{gap_pct:.2f}%",
            "gap_pct": gap_pct,
        }
    return {
        "weight_key": "gap_down_open",
        "type": "Gap Down (Unfilled)",
        "direction": "FADE",
        "value": f"{gap_pct:.2f}%",
        "gap_pct": gap_pct,
    }


def close_breakout_status(
    current_close: float,
    highs: Any,
    lows: Any,
    vol_ratio: float,
    lookback: int = 20,
    bar_unit: str = "d",
) -> Optional[dict[str, Any]]:
    """Detect close-based N-bar breakout or breakdown strictly against prior bars."""
    n_high, n_low = prior_sr_bounds(highs, lows, lookback=lookback)
    if n_high > 0 and current_close > n_high:
        pct = (current_close - n_high) / n_high * 100.0
        if vol_ratio >= 1.5:
            return {
                "weight_key": "breakout_vol_confirmed",
                "type": "Breakout (Volume Confirmed)",
                "direction": "BULLISH",
                "value": f"+{pct:.2f}% above {lookback}{bar_unit} high",
                "pct": pct,
            }
        return {
            "weight_key": "breakout_weak",
            "type": "Breakout (Weak Volume)",
            "direction": "BULLISH",
            "value": f"+{pct:.2f}% above {lookback}{bar_unit} high",
            "pct": pct,
        }
    if n_low > 0 and current_close < n_low:
        pct = (current_close - n_low) / n_low * 100.0
        return {
            "weight_key": "breakdown_support",
            "type": "Breakdown Below Support",
            "direction": "BEARISH",
            "value": f"{pct:.2f}% below {lookback}{bar_unit} low",
            "pct": pct,
        }
    return None


def evaluate_donchian_breakout(
    closes: Any,
    highs: Any,
    lows: Any,
    vol_ratio: float = 1.0,
    channel_days: int = 20,
    trend_days: int = 50,
) -> Optional[dict[str, Any]]:
    """Zero-lookahead 20d Donchian channel breakout confirmed by 50d SMA trend."""
    c = np.asarray(closes, dtype=float)
    if len(c) < max(channel_days + 2, trend_days + 1):
        return None
    cur_close = float(c[-1])
    prev_close = float(c[-2])
    if not (math.isfinite(cur_close) and math.isfinite(prev_close) and cur_close > 0):
        return None
    sma_trend = float(np.mean(c[-trend_days:]))
    ch_high, ch_low = prior_sr_bounds(highs, lows, lookback=channel_days)
    # Require fresh cross above prior channel high (avoid repeat triggers on consecutive bars)
    prior_h, prior_l = prior_sr_bounds(highs[:-1], lows[:-1], lookback=channel_days)
    if ch_high > 0 and cur_close > ch_high and prev_close <= prior_h and cur_close >= sma_trend:
        pct = (cur_close - ch_high) / ch_high * 100.0
        return {
            "direction": "LONG",
            "type": "Donchian Breakout (20d)",
            "pct": round(pct, 2),
            "channel_level": round(ch_high, 2),
            "strength": round(pct + max(0.0, vol_ratio), 2),
        }
    if ch_low > 0 and cur_close < ch_low and prev_close >= prior_l and cur_close <= sma_trend:
        pct = (ch_low - cur_close) / ch_low * 100.0
        return {
            "direction": "SHORT",
            "type": "Donchian Breakdown (20d)",
            "pct": round(pct, 2),
            "channel_level": round(ch_low, 2),
            "strength": round(pct + max(0.0, vol_ratio), 2),
        }
    return None


def evaluate_bollinger_reversion(
    opens: Any,
    closes: Any,
    period: int = 20,
    num_std: float = 2.0,
) -> Optional[dict[str, Any]]:
    """Zero-lookahead Bollinger Band 2-sigma mean-reversion signal with RSI filter."""
    c = np.asarray(closes, dtype=float)
    o = np.asarray(opens, dtype=float)
    if len(c) < period + 2 or len(o) < len(c):
        return None
    cur_close = float(c[-1])
    cur_open = float(o[-1])
    if not (math.isfinite(cur_close) and math.isfinite(cur_open) and cur_close > 0):
        return None
    window = c[-period:]
    mid = float(np.mean(window))
    std = float(np.std(window))
    if not (math.isfinite(mid) and math.isfinite(std) and std > 0):
        return None
    lower = mid - num_std * std
    upper = mid + num_std * std
    rsi = wilder_rsi(c, period=14)
    if rsi is None:
        return None

    if cur_close <= lower * 1.005 and rsi <= 35.0 and cur_close >= cur_open * 0.995:
        dist_pct = (mid - cur_close) / cur_close * 100.0
        return {
            "direction": "LONG",
            "type": "Bollinger Reversion (Oversold)",
            "rsi14": round(rsi, 1),
            "band_level": round(lower, 2),
            "strength": round(max(1.0, (40.0 - rsi) / 5.0 + dist_pct), 2),
        }
    if cur_close >= upper * 0.995 and rsi >= 70.0 and cur_close <= cur_open * 1.005:
        dist_pct = (cur_close - mid) / cur_close * 100.0
        return {
            "direction": "SHORT",
            "type": "Bollinger Reversion (Overbought)",
            "rsi14": round(rsi, 1),
            "band_level": round(upper, 2),
            "strength": round(max(1.0, (rsi - 65.0) / 5.0 + dist_pct), 2),
        }
    return None


def evaluate_golden_cross(
    closes: Any,
    vol_ratio: float = 1.0,
    fast: int = 20,
    slow: int = 50,
) -> Optional[dict[str, Any]]:
    """Zero-lookahead 20/50 SMA crossover (Golden Cross LONG / Death Cross SHORT)."""
    c = np.asarray(closes, dtype=float)
    if len(c) < slow + 2:
        return None
    fast_now = float(np.mean(c[-fast:]))
    slow_now = float(np.mean(c[-slow:]))
    fast_prev = float(np.mean(c[-(fast + 1) : -1]))
    slow_prev = float(np.mean(c[-(slow + 1) : -1]))
    if not all(math.isfinite(x) and x > 0 for x in (fast_now, slow_now, fast_prev, slow_prev)):
        return None

    spread_pct = (fast_now - slow_now) / slow_now * 100.0
    if fast_prev <= slow_prev and fast_now > slow_now and vol_ratio >= 1.0:
        return {
            "direction": "LONG",
            "type": "Golden Cross (20/50 SMA)",
            "spread_pct": round(spread_pct, 2),
            "strength": round(2.0 + abs(spread_pct) + min(3.0, vol_ratio), 2),
        }
    if fast_prev >= slow_prev and fast_now < slow_now and vol_ratio >= 1.0:
        return {
            "direction": "SHORT",
            "type": "Death Cross (20/50 SMA)",
            "spread_pct": round(spread_pct, 2),
            "strength": round(2.0 + abs(spread_pct) + min(3.0, vol_ratio), 2),
        }
    return None


def evaluate_quality_pullback(
    opens: Any,
    closes: Any,
    lows: Any,
    vol_ratio: float = 1.0,
) -> Optional[dict[str, Any]]:
    """Uptrend quality pullback: SMA50 > SMA200 (or >SMA50) + multi-day dip + bullish bounce candle."""
    c = np.asarray(closes, dtype=float)
    o = np.asarray(opens, dtype=float)
    l = np.asarray(lows, dtype=float)
    if len(c) < 60 or len(o) != len(c) or len(l) != len(c):
        return None
    cur_c, cur_o = float(c[-1]), float(o[-1])
    sma20 = float(np.mean(c[-20:]))
    sma50 = float(np.mean(c[-50:]))
    sma200 = float(np.mean(c[-min(200, len(c)):]))
    if not (cur_c > 0 and sma50 > 0 and sma200 > 0):
        return None
    # Uptrend intact, short dip near/below 20-DMA followed by green reversal bar
    if cur_c > sma50 and sma50 >= sma200 * 0.99 and float(l[-1]) <= sma20 * 1.01 and cur_c > cur_o and float(c[-2]) < float(c[-4]):
        pct = (cur_c - cur_o) / cur_o * 100.0
        return {
            "direction": "LONG",
            "type": "Quality Pullback Bounce",
            "strength": round(1.5 + pct + min(2.0, vol_ratio), 2),
        }
    return None


def evaluate_rsi_bounce(opens: Any, closes: Any) -> Optional[dict[str, Any]]:
    """Wilder RSI(14) turning back above 30 (LONG) or dropping below 70 (SHORT)."""
    c = np.asarray(closes, dtype=float)
    o = np.asarray(opens, dtype=float)
    if len(c) < 20 or len(o) != len(c):
        return None
    rsi_now = wilder_rsi(c, period=14)
    rsi_prev = wilder_rsi(c[:-1], period=14)
    if rsi_now is None or rsi_prev is None:
        return None
    if rsi_prev < 32.0 and rsi_now >= 32.0 and float(c[-1]) > float(o[-1]):
        return {"direction": "LONG", "type": "RSI Oversold Rebound", "rsi14": round(rsi_now, 1), "strength": round(35.0 - rsi_prev + 1.0, 2)}
    if rsi_prev > 72.0 and rsi_now <= 70.0 and float(c[-1]) < float(o[-1]):
        return {"direction": "SHORT", "type": "RSI Overbought Rollover", "rsi14": round(rsi_now, 1), "strength": round(rsi_prev - 68.0 + 1.0, 2)}
    return None


def evaluate_momentum_leader(closes: Any, vol_ratio: float = 1.0) -> Optional[dict[str, Any]]:
    """Strong 20d + 60d cash-equity trend momentum continuation."""
    c = np.asarray(closes, dtype=float)
    if len(c) < 62:
        return None
    cur_c = float(c[-1])
    c20 = float(c[-21])
    c60 = float(c[-61])
    sma20 = float(np.mean(c[-20:]))
    if cur_c <= 0 or c20 <= 0 or c60 <= 0:
        return None
    ret20 = (cur_c - c20) / c20 * 100.0
    ret60 = (cur_c - c60) / c60 * 100.0
    if ret20 >= 6.0 and ret60 >= 12.0 and cur_c > sma20 and vol_ratio >= 1.1:
        return {
            "direction": "LONG",
            "type": "Momentum Leader",
            "ret20_pct": round(ret20, 2),
            "ret60_pct": round(ret60, 2),
            "strength": round(ret20 / 4.0 + min(3.0, vol_ratio), 2),
        }
    return None


def evaluate_quality_value(opens: Any, closes: Any, lows: Any) -> Optional[dict[str, Any]]:
    """Low-volatility quality stock trading near lower 52-week/60-day range while above 200d support."""
    c = np.asarray(closes, dtype=float)
    o = np.asarray(opens, dtype=float)
    l = np.asarray(lows, dtype=float)
    if len(c) < 65 or len(o) != len(c):
        return None
    cur_c, cur_o = float(c[-1]), float(o[-1])
    lo60 = float(np.min(l[-61:-1]))
    hi60 = float(np.max(c[-61:-1]))
    sma200 = float(np.mean(c[-min(200, len(c)):]))
    if lo60 <= 0 or hi60 <= lo60 or sma200 <= 0:
        return None
    pos_in_range = (cur_c - lo60) / (hi60 - lo60)
    if 0.0 <= pos_in_range <= 0.28 and cur_c >= sma200 * 0.98 and cur_c > cur_o:
        return {"direction": "LONG", "type": "Quality Value Zone", "range_pos": round(pos_in_range, 2), "strength": round((0.35 - pos_in_range) * 10.0, 2)}
    return None


def evaluate_sector_leader(closes: Any, highs: Any, vol_ratio: float = 1.0) -> Optional[dict[str, Any]]:
    """Short-term relative strength breakout within leading sectors (5d impulse + 20d high test)."""
    c = np.asarray(closes, dtype=float)
    h = np.asarray(highs, dtype=float)
    if len(c) < 25 or len(h) != len(c):
        return None
    cur_c = float(c[-1])
    c5 = float(c[-6])
    hi20 = float(np.max(h[-21:-1]))
    if cur_c <= 0 or c5 <= 0 or hi20 <= 0:
        return None
    ret5 = (cur_c - c5) / c5 * 100.0
    if ret5 >= 3.0 and cur_c >= hi20 * 0.995 and vol_ratio >= 1.25:
        return {"direction": "LONG", "type": "Sector Rotation Leader", "ret5_pct": round(ret5, 2), "strength": round(ret5 + vol_ratio, 2)}
    return None


def evaluate_delivery_accumulation(
    opens: Any,
    highs: Any,
    lows: Any,
    closes: Any,
    vol_ratio: float = 1.0,
) -> Optional[dict[str, Any]]:
    """High-volume strong close near bar high (accumulation footprint) or low (distribution)."""
    c = np.asarray(closes, dtype=float)
    o = np.asarray(opens, dtype=float)
    h = np.asarray(highs, dtype=float)
    l = np.asarray(lows, dtype=float)
    if len(c) < 22:
        return None
    rng = float(h[-1] - l[-1])
    if rng <= 0 or float(c[-1]) <= 0:
        return None
    close_loc = (float(c[-1]) - float(l[-1])) / rng
    if vol_ratio >= 1.8 and close_loc >= 0.78 and float(c[-1]) > float(o[-1]):
        return {"direction": "LONG", "type": "Institutional Accumulation", "close_loc": round(close_loc, 2), "strength": round(vol_ratio + close_loc * 2.0, 2)}
    if vol_ratio >= 1.8 and close_loc <= 0.22 and float(c[-1]) < float(o[-1]):
        return {"direction": "SHORT", "type": "Institutional Distribution", "close_loc": round(close_loc, 2), "strength": round(vol_ratio + (1.0 - close_loc) * 2.0, 2)}
    return None


def evaluate_volatility_squeeze(
    closes: Any,
    highs: Any,
    lows: Any,
    vol_ratio: float = 1.0,
) -> Optional[dict[str, Any]]:
    """Bollinger/Range squeeze expansion: narrow 10d volatility breaking above 20d high."""
    c = np.asarray(closes, dtype=float)
    h = np.asarray(highs, dtype=float)
    l = np.asarray(lows, dtype=float)
    if len(c) < 25:
        return None
    std_recent = float(np.std(c[-11:-1]))
    std_prior = float(np.std(c[-22:-11]))
    hi10 = float(np.max(h[-11:-1]))
    lo10 = float(np.min(l[-11:-1]))
    if std_prior <= 0 or hi10 <= 0 or lo10 <= 0:
        return None
    squeezed = std_recent <= std_prior * 0.78
    cur_c = float(c[-1])
    if squeezed and cur_c > hi10 and vol_ratio >= 1.1:
        return {"direction": "LONG", "type": "Volatility Squeeze Breakout", "strength": round(2.5 + vol_ratio, 2)}
    if squeezed and cur_c < lo10 and vol_ratio >= 1.1:
        return {"direction": "SHORT", "type": "Volatility Squeeze Breakdown", "strength": round(2.5 + vol_ratio, 2)}
    return None


def _session_slice_intraday(df: Any) -> Any:
    """Slice rows matching latest trading date in an intraday DataFrame."""
    if df is None or getattr(df, "empty", True) or len(df) < 3:
        return None
    try:
        idx = df.index
        last_day = idx[-1].date() if hasattr(idx[-1], "date") else str(idx[-1])[:10]
        if hasattr(idx[-1], "date"):
            mask = [getattr(ts, "date", lambda: None)() == last_day for ts in idx]
        else:
            mask = [str(ts)[:10] == last_day for ts in idx]
        sess = df[mask]
        return sess if len(sess) >= 2 else None
    except Exception:
        return None


def _intraday_vwap(sess: Any) -> float:
    h = sess["High"].to_numpy(dtype=float)
    l = sess["Low"].to_numpy(dtype=float)
    c = sess["Close"].to_numpy(dtype=float)
    v = sess["Volume"].fillna(0).to_numpy(dtype=float) if "Volume" in sess.columns else np.ones(len(c))
    typ = (h + l + c) / 3.0
    tot_v = float(np.sum(v))
    if tot_v > 0:
        vwap = float(np.sum(typ * v) / tot_v)
        if math.isfinite(vwap) and vwap > 0:
            return vwap
    return float(np.mean(typ))


def evaluate_orb_breakout(intraday_df: Any) -> Optional[dict[str, Any]]:
    """Intraday Opening Range Breakout (first 2 bars ORB high/low on 15m)."""
    sess = _session_slice_intraday(intraday_df)
    if sess is None or len(sess) < 3:
        return None
    orb_bars = sess.iloc[:2]
    orb_hi = float(orb_bars["High"].max())
    orb_lo = float(orb_bars["Low"].min())
    cur_c = float(sess["Close"].iloc[-1])
    prev_c = float(sess["Close"].iloc[-2])
    if orb_hi <= 0 or orb_lo <= 0 or cur_c <= 0:
        return None
    if cur_c > orb_hi and prev_c <= orb_hi:
        pct = (cur_c - orb_hi) / orb_hi * 100.0
        return {"direction": "LONG", "type": "ORB Breakout (Intraday)", "orb_high": round(orb_hi, 2), "strength": round(2.0 + pct, 2)}
    if cur_c < orb_lo and prev_c >= orb_lo:
        pct = (orb_lo - cur_c) / orb_lo * 100.0
        return {"direction": "SHORT", "type": "ORB Breakdown (Intraday)", "orb_low": round(orb_lo, 2), "strength": round(2.0 + pct, 2)}
    return None


def evaluate_vwap_bounce(intraday_df: Any) -> Optional[dict[str, Any]]:
    """Intraday VWAP Bounce: bar low tests session VWAP and closes above VWAP."""
    sess = _session_slice_intraday(intraday_df)
    if sess is None or len(sess) < 4:
        return None
    vwap = _intraday_vwap(sess)
    cur_c = float(sess["Close"].iloc[-1])
    cur_o = float(sess["Open"].iloc[-1])
    cur_l = float(sess["Low"].iloc[-1])
    cur_h = float(sess["High"].iloc[-1])
    if vwap <= 0 or cur_c <= 0:
        return None
    if cur_l <= vwap * 1.003 and cur_c > vwap and cur_c > cur_o:
        return {"direction": "LONG", "type": "VWAP Bounce (Intraday)", "vwap": round(vwap, 2), "strength": round(2.2 + (cur_c - vwap) / vwap * 100.0, 2)}
    if cur_h >= vwap * 0.997 and cur_c < vwap and cur_c < cur_o:
        return {"direction": "SHORT", "type": "VWAP Rejection (Intraday)", "vwap": round(vwap, 2), "strength": round(2.2 + (vwap - cur_c) / vwap * 100.0, 2)}
    return None


def evaluate_intraday_momentum(intraday_df: Any) -> Optional[dict[str, Any]]:
    """Intraday Momentum: 3 consecutive aligned 15m closes with VWAP & volume thrust."""
    sess = _session_slice_intraday(intraday_df)
    if sess is None or len(sess) < 4:
        return None
    vwap = _intraday_vwap(sess)
    c = sess["Close"].to_numpy(dtype=float)
    vols = sess["Volume"].fillna(0).to_numpy(dtype=float)
    vr, _, _ = partial_day_volume_ratio(vols, float(vols[-1]), is_intraday=True)
    if c[-1] > c[-2] > c[-3] > c[-4] and float(c[-1]) > vwap and vr >= 1.2:
        move = (float(c[-1]) - float(c[-4])) / float(c[-4]) * 100.0
        return {"direction": "LONG", "type": "Intraday Momentum Thrust", "strength": round(move + vr, 2)}
    if c[-1] < c[-2] < c[-3] < c[-4] and float(c[-1]) < vwap and vr >= 1.2:
        move = (float(c[-4]) - float(c[-1])) / float(c[-4]) * 100.0
        return {"direction": "SHORT", "type": "Intraday Downside Thrust", "strength": round(move + vr, 2)}
    return None


def evaluate_scalper_revert(intraday_df: Any) -> Optional[dict[str, Any]]:
    """Intraday mean-reversion scalper when price snaps back after >1.2% VWAP stretch."""
    sess = _session_slice_intraday(intraday_df)
    if sess is None or len(sess) < 5:
        return None
    vwap = _intraday_vwap(sess)
    cur_c = float(sess["Close"].iloc[-1])
    cur_o = float(sess["Open"].iloc[-1])
    prev_l = float(sess["Low"].iloc[-2])
    prev_h = float(sess["High"].iloc[-2])
    if vwap <= 0 or cur_c <= 0:
        return None
    if prev_l <= vwap * 0.988 and cur_c > cur_o and cur_c > float(sess["Close"].iloc[-2]):
        return {"direction": "LONG", "type": "Intraday Scalper Snap-Back", "vwap": round(vwap, 2), "strength": round(2.0 + (vwap - prev_l) / vwap * 50.0, 2)}
    if prev_h >= vwap * 1.012 and cur_c < cur_o and cur_c < float(sess["Close"].iloc[-2]):
        return {"direction": "SHORT", "type": "Intraday Scalper Fade", "vwap": round(vwap, 2), "strength": round(2.0 + (prev_h - vwap) / vwap * 50.0, 2)}
    return None
