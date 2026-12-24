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


# ── Three-Layer Entry Quality Engine (No-Top / Confirmed-Bottom / No-Knife) ──


def _ema_last(values: np.ndarray, period: int) -> Optional[float]:
    arr = values[np.isfinite(values)]
    if len(arr) < period:
        return None
    k = 2.0 / (period + 1.0)
    ema = float(np.mean(arr[:period]))
    for v in arr[period:]:
        ema = (float(v) - ema) * k + ema
    return ema if math.isfinite(ema) else None


def _wilder_rsi_series(closes: np.ndarray, period: int = 14) -> np.ndarray:
    n = len(closes)
    out = np.full(n, np.nan, dtype=np.float64)
    if n < period + 1:
        return out
    deltas = np.diff(closes)
    gains = np.where(np.isfinite(deltas) & (deltas > 0), deltas, 0.0)
    losses = np.where(np.isfinite(deltas) & (deltas < 0), -deltas, 0.0)
    avg_g = float(np.mean(gains[:period]))
    avg_l = float(np.mean(losses[:period]))
    out[period] = 100.0 if (avg_l <= 1e-12 and avg_g > 0) else (50.0 if avg_l <= 1e-12 else 100.0 - 100.0 / (1.0 + avg_g / avg_l))
    for i in range(period, len(deltas)):
        avg_g = (avg_g * (period - 1) + float(gains[i])) / period
        avg_l = (avg_l * (period - 1) + float(losses[i])) / period
        if avg_l <= 1e-12:
            out[i + 1] = 100.0 if avg_g > 0 else 50.0
        else:
            out[i + 1] = 100.0 - 100.0 / (1.0 + avg_g / avg_l)
    return out


def compute_cmf_value(
    highs: Any,
    lows: Any,
    closes: Any,
    volumes: Any,
    period: int = 20,
) -> tuple[Optional[float], Optional[float]]:
    """Return `(cmf_now, cmf_prev_5)` Chaikin Money Flow without external deps."""
    h = np.asarray(highs, dtype=float)
    l = np.asarray(lows, dtype=float)
    c = np.asarray(closes, dtype=float)
    v = np.asarray(volumes, dtype=float)
    n = min(len(h), len(l), len(c), len(v))
    if n < period:
        return None, None
    h, l, c, v = h[-n:], l[-n:], c[-n:], v[-n:]
    rng = h - l
    valid_rng = rng > 1e-12
    num = (c - l) - (h - c)
    mfm = np.zeros(n, dtype=float)
    np.divide(num, rng, out=mfm, where=valid_rng)
    mfv = mfm * np.where(np.isfinite(v) & (v > 0), v, 0.0)
    vols = np.where(np.isfinite(v) & (v > 0), v, 0.0)

    def _win(end_idx: int) -> Optional[float]:
        start = end_idx - period
        if start < 0:
            return None
        vs = float(np.sum(vols[start:end_idx]))
        if vs <= 0:
            return None
        return round(float(np.clip(float(np.sum(mfv[start:end_idx])) / vs, -1.0, 1.0)), 3)

    cmf_now = _win(n)
    cmf_prev = _win(n - 5) if n >= period + 5 else None
    return cmf_now, cmf_prev


def evaluate_extension_gate(
    closes: Any,
    highs: Any,
    lows: Any,
    *,
    atr14: float,
    rsi14: Optional[float] = None,
    recent_high: Optional[float] = None,
    is_intraday: bool = False,
) -> dict[str, Any]:
    """Layer 1 — Hard Anti-Top Veto: detect overextended price action & compute pullback limit."""
    c = np.asarray(closes, dtype=float)
    h = np.asarray(highs, dtype=float)
    l = np.asarray(lows, dtype=float)
    if len(c) < 22 or not math.isfinite(float(c[-1])) or float(c[-1]) <= 0:
        return {
            "is_extended": False,
            "hard_veto": False,
            "score": 0.0,
            "reasons": [],
            "pullback_limit": None,
            "dist_ema20_pct": 0.0,
            "dist_sma50_pct": None,
            "dist_sma200_pct": None,
            "ret_5_pct": 0.0,
            "ret_20_pct": 0.0,
            "bb_pct_b": None,
        }

    price = float(c[-1])
    atr = float(atr14) if (math.isfinite(atr14) and atr14 > 0) else max(price * 0.015, 0.01)
    ema20 = _ema_last(c[-80:], 20) or float(np.mean(c[-20:]))
    sma50 = float(np.mean(c[-50:])) if len(c) >= 50 else None
    sma200 = float(np.mean(c[-200:])) if len(c) >= 200 else None

    dist_ema20_pct = (price - ema20) / ema20 * 100.0 if ema20 > 0 else 0.0
    dist_ema20_atr = (price - ema20) / atr if atr > 0 else 0.0
    dist_sma50_pct = ((price - sma50) / sma50 * 100.0) if (sma50 and sma50 > 0) else None
    dist_sma200_pct = ((price - sma200) / sma200 * 100.0) if (sma200 and sma200 > 0) else None

    ret_5_pct = ((price - float(c[-6])) / float(c[-6]) * 100.0) if (len(c) >= 6 and float(c[-6]) > 0) else 0.0
    ret_20_pct = ((price - float(c[-21])) / float(c[-21]) * 100.0) if (len(c) >= 21 and float(c[-21]) > 0) else 0.0

    # Bollinger %B (20, 2)
    win20 = c[-20:]
    bb_mid = float(np.mean(win20))
    bb_std = float(np.std(win20))
    bb_pct_b: Optional[float] = None
    if bb_std > 1e-9:
        bb_lo = bb_mid - 2.0 * bb_std
        bb_hi = bb_mid + 2.0 * bb_std
        bb_pct_b = round((price - bb_lo) / max(bb_hi - bb_lo, 1e-9), 3)

    if rsi14 is None:
        rsi14 = wilder_rsi(c, period=14)

    # Thresholds scaled cleanly for intraday (2h/4h) vs daily cash swings
    ema_atr_cap = 1.8 if is_intraday else 2.2
    ema_pct_cap = 4.0 if is_intraday else 8.0
    ret5_cap = 5.0 if is_intraday else 10.0
    ret20_cap = 10.0 if is_intraday else 20.0

    hard_reasons: list[str] = []
    soft_reasons: list[str] = []
    heat = 0.0

    if dist_ema20_atr > ema_atr_cap or dist_ema20_pct > ema_pct_cap:
        hard_reasons.append(f"+{dist_ema20_pct:.1f}% ({dist_ema20_atr:.1f}×ATR) above 20-EMA")
        heat += 32.0
    elif dist_ema20_pct > ema_pct_cap * 0.65:
        soft_reasons.append(f"+{dist_ema20_pct:.1f}% stretched above 20-EMA")
        heat += 14.0

    if not is_intraday and dist_sma50_pct is not None:
        if dist_sma50_pct > 15.0:
            hard_reasons.append(f"+{dist_sma50_pct:.1f}% above 50-SMA")
            heat += 26.0
        elif dist_sma50_pct > 10.5:
            soft_reasons.append(f"+{dist_sma50_pct:.1f}% above 50-SMA")
            heat += 10.0

    if not is_intraday and dist_sma200_pct is not None:
        if dist_sma200_pct > 28.0:
            hard_reasons.append(f"+{dist_sma200_pct:.1f}% above 200-SMA")
            heat += 24.0
        elif dist_sma200_pct > 20.0:
            soft_reasons.append(f"+{dist_sma200_pct:.1f}% above 200-SMA")
            heat += 10.0

    if ret_5_pct > ret5_cap:
        hard_reasons.append(f"Up +{ret_5_pct:.1f}% in 5 bars (chasing surge)")
        heat += 24.0
    elif ret_5_pct > ret5_cap * 0.65:
        soft_reasons.append(f"Fast 5-bar run (+{ret_5_pct:.1f}%)")
        heat += 9.0

    if ret_20_pct > ret20_cap:
        hard_reasons.append(f"Up +{ret_20_pct:.1f}% in 20 bars (extended leg)")
        heat += 22.0
    elif ret_20_pct > ret20_cap * 0.72:
        soft_reasons.append(f"Elevated 20-bar gain (+{ret_20_pct:.1f}%)")
        heat += 8.0

    if rsi14 is not None:
        if rsi14 >= 68.0:
            hard_reasons.append(f"RSI {rsi14:.0f} overbought (>68)")
            heat += 25.0
        elif rsi14 > 65.0:
            soft_reasons.append(f"RSI {rsi14:.0f} stretched (>65)")
            heat += 14.0

    if bb_pct_b is not None and bb_pct_b >= 0.90 and ((rsi14 is not None and rsi14 >= 60.0) or ret_5_pct >= 4.0):
        soft_reasons.append(f"Hugging upper Bollinger band (%B {bb_pct_b:.2f})")
        heat += 12.0

    # Overhead resistance room OR chasing right after clearing 60-bar high without consolidation
    if recent_high is not None and recent_high > 0:
        room = recent_high - price
        if 0.0 <= room < 1.2 * atr and (rsi14 is None or rsi14 >= 54.0):
            soft_reasons.append(f"Only {room / price * 100.0:.1f}% below resistance ₹{recent_high:,.2f}")
            heat += 10.0
        elif room < 0.0 and (ret_5_pct > (3.5 if is_intraday else 6.0) or (rsi14 is not None and rsi14 > 62.0)):
            soft_reasons.append(f"Chasing breakout above ₹{recent_high:,.2f} without pullback")
            heat += 12.0

    hard_veto = len(hard_reasons) >= 1
    is_extended = hard_veto or len(soft_reasons) >= 2
    reasons = (hard_reasons + soft_reasons)[:5]

    # Suggested pullback limit zone (20-EMA, or 50-SMA if 20-EMA is still stretched, or 1.2×ATR dip)
    anchor_candidates = [v for v in (ema20, sma50) if v is not None and 0 < v < price * 0.995]
    if anchor_candidates:
        raw_limit = max(anchor_candidates)
        if sma50 and raw_limit == ema20 and dist_sma50_pct and dist_sma50_pct > 15.0:
            raw_limit = (ema20 + sma50) / 2.0
    else:
        raw_limit = price - 1.2 * atr
    # Floor above extreme low; cap slightly below current price when extended
    pullback_limit = round(min(raw_limit, price * 0.985) if is_extended else raw_limit, 2)

    return {
        "is_extended": bool(is_extended),
        "hard_veto": bool(hard_veto),
        "score": round(max(0.0, min(100.0, heat)), 1),
        "reasons": reasons,
        "pullback_limit": pullback_limit,
        "dist_ema20_pct": round(dist_ema20_pct, 2),
        "dist_sma50_pct": round(dist_sma50_pct, 2) if dist_sma50_pct is not None else None,
        "dist_sma200_pct": round(dist_sma200_pct, 2) if dist_sma200_pct is not None else None,
        "ret_5_pct": round(ret_5_pct, 2),
        "ret_20_pct": round(ret_20_pct, 2),
        "bb_pct_b": bb_pct_b,
    }


def evaluate_bottom_turnaround(
    opens: Any,
    highs: Any,
    lows: Any,
    closes: Any,
    volumes: Any,
    *,
    floor_level: Optional[float] = None,
    atr14: Optional[float] = None,
    cmf20: Optional[float] = None,
    cmf_prev: Optional[float] = None,
    deliv_zscore: Optional[float] = None,
    deliv_tag: Optional[str] = None,
    best_bull_ob: Optional[dict[str, Any]] = None,
    sector_quadrant: Optional[str] = None,
    hmm_state: Optional[str] = None,
    is_bottom_zone: bool = False,
    is_pullback_zone: bool = False,
    vol_ratio: Optional[float] = None,
) -> dict[str, Any]:
    """Layer 2 — Anti-Falling-Knife Turnaround Confirmations (require >= 2 of 5 on closed bars)."""
    o = np.asarray(opens, dtype=float)
    h = np.asarray(highs, dtype=float)
    l = np.asarray(lows, dtype=float)
    c = np.asarray(closes, dtype=float)
    v = np.asarray(volumes, dtype=float)
    n = min(len(o), len(h), len(l), len(c), len(v))
    if n < 20 or float(c[-1]) <= 0:
        return {
            "confirmed": False,
            "confirm_count": 0,
            "triggers": [],
            "trigger_details": [],
            "bullish_divergence": False,
            "entry_setup": "NO_SETUP",
        }

    o, h, l, c, v = o[-n:], h[-n:], l[-n:], c[-n:], v[-n:]
    cur_o, cur_h, cur_l, cur_c = float(o[-1]), float(h[-1]), float(l[-1]), float(c[-1])
    prev_o, prev_h, prev_l, prev_c = float(o[-2]), float(h[-2]), float(l[-2]), float(c[-2])
    rng = max(cur_h - cur_l, 1e-9)
    body = abs(cur_c - cur_o)
    lower_wick = min(cur_o, cur_c) - cur_l
    close_loc = (cur_c - cur_l) / rng
    chg_pct = (cur_c - prev_c) / prev_c * 100.0 if prev_c > 0 else 0.0

    if vol_ratio is None:
        vol_ratio, _, _ = partial_day_volume_ratio(v, float(v[-1]), is_intraday=False)
    if cmf20 is None or cmf_prev is None:
        cmf_auto, cmf_p_auto = compute_cmf_value(h, l, c, v, period=20)
        cmf20 = cmf_auto if cmf20 is None else cmf20
        cmf_prev = cmf_p_auto if cmf_prev is None else cmf_prev

    triggers: list[str] = []
    details: list[str] = []

    # 1) Price-action reclaim / spring / hammer / bullish engulfing
    spring_reclaim = bool(floor_level and floor_level > 0 and cur_l <= floor_level * 1.005 and cur_c > floor_level)
    hammer = bool(lower_wick >= max(body * 1.6, rng * 0.42) and close_loc >= 0.55 and cur_c >= prev_c * 0.992)
    engulf = bool(cur_c > cur_o and prev_c < prev_o and cur_c >= prev_o and cur_o <= prev_c)
    break_prev_hi = bool(cur_c > cur_o and cur_c > prev_h)
    higher_low_green = bool(cur_l > prev_l and cur_c > cur_o and close_loc >= 0.6)
    if spring_reclaim or hammer or engulf or break_prev_hi or higher_low_green:
        triggers.append("RECLAIM_CANDLE")
        if spring_reclaim:
            details.append(f"Spring reclaim back above floor ₹{floor_level:,.2f}")
        elif engulf:
            details.append("Bullish engulfing reversal candle")
        elif hammer:
            details.append("Hammer / lower-wick buyer rejection")
        elif break_prev_hi:
            details.append("Green close above prior bar high")
        else:
            details.append("Higher-low green close in upper range")

    # 2) Momentum hook OR bullish RSI divergence
    rsi_arr = _wilder_rsi_series(c, period=14)
    rsi_now = float(rsi_arr[-1]) if np.isfinite(rsi_arr[-1]) else None
    rsi_prev = float(rsi_arr[-2]) if np.isfinite(rsi_arr[-2]) else None
    rsi_min5 = float(np.nanmin(rsi_arr[-5:])) if np.any(np.isfinite(rsi_arr[-5:])) else None
    rsi_hook = bool(
        rsi_now is not None
        and rsi_prev is not None
        and (
            (rsi_prev < 32.0 and rsi_now >= 32.0)
            or (rsi_min5 is not None and rsi_min5 < 40.0 and rsi_now >= rsi_prev + 1.0 and rsi_now <= 58.0)
        )
    )
    bull_div = False
    if n >= 36 and np.any(np.isfinite(rsi_arr[-36:-10])) and np.any(np.isfinite(rsi_arr[-10:])):
        p_lo_idx = int(np.argmin(l[-36:-10]))
        r_lo_idx = int(np.argmin(l[-10:]))
        p_lo = float(l[-36 + p_lo_idx])
        r_lo = float(l[-10 + r_lo_idx])
        p_rsi = float(rsi_arr[-36 + p_lo_idx]) if np.isfinite(rsi_arr[-36 + p_lo_idx]) else math.nan
        r_rsi = float(rsi_arr[-10 + r_lo_idx]) if np.isfinite(rsi_arr[-10 + r_lo_idx]) else math.nan
        if math.isfinite(p_rsi) and math.isfinite(r_rsi) and r_lo <= p_lo * 1.015 and r_rsi >= p_rsi + 2.5 and r_rsi <= 50.0:
            bull_div = True

    if rsi_hook or bull_div:
        triggers.append("MOMENTUM_HOOK")
        if bull_div:
            details.append("Bullish RSI divergence (price low held, momentum rising)")
        elif rsi_now is not None and rsi_prev is not None:
            details.append(f"RSI hooking up ({rsi_prev:.0f} → {rsi_now:.0f})")

    # 3) Institutional absorption (Delivery % Z-score on flat/green bar, CMF turn, or strong-close volume)
    d_tag = str(deliv_tag or "").upper()
    deliv_accum = bool(
        (deliv_zscore is not None and deliv_zscore >= 1.0 and chg_pct >= -0.35 and d_tag != "DISTRIBUTION_WARNING")
        or d_tag in ("SILENT_ACCUMULATION", "INSTITUTIONAL_ACCUMULATION", "ACCUMULATION")
    )
    cmf_turn = bool(
        cmf20 is not None
        and cmf_prev is not None
        and cmf20 > -0.05
        and cmf20 >= cmf_prev + 0.04
    )
    vol_absorb = bool(vol_ratio >= 1.45 and cur_c >= cur_o and close_loc >= 0.65)
    if deliv_accum or cmf_turn or vol_absorb:
        triggers.append("INST_ABSORPTION")
        if deliv_accum and deliv_zscore is not None:
            details.append(f"Delivery accumulation ({deliv_zscore:+.1f}σ on non-red bar)")
        elif cmf_turn and cmf20 is not None and cmf_prev is not None:
            details.append(f"CMF-20 improving ({cmf_prev:+.2f} → {cmf20:+.2f})")
        else:
            details.append(f"Strong buyer volume absorption ({vol_ratio:.1f}× avg)")

    # 4) SMC demand zone (untested/valid Bull Order Block nearby)
    if best_bull_ob and not best_bull_ob.get("invalidated"):
        ob_dist = best_bull_ob.get("dist_pct")
        ob_q = float(best_bull_ob.get("quality") or 0.0)
        if ob_dist is not None and float(ob_dist) <= 3.0 and ob_q >= 60.0:
            triggers.append("SMC_DEMAND")
            details.append(f"Bull Order Block demand ₹{best_bull_ob.get('bot')}–₹{best_bull_ob.get('top')} (Q{ob_q:.0f})")

    # 5) Context tailwind (Sector RRG turning/leading OR HMM accumulation/markup)
    sq = str(sector_quadrant or "").upper()
    hs = str(hmm_state or "").upper()
    if sq in ("LEADING", "IMPROVING") or hs in ("ACCUMULATION", "MARKUP"):
        triggers.append("CONTEXT_TAILWIND")
        parts = []
        if sq in ("LEADING", "IMPROVING"):
            parts.append(f"sector {sq}")
        if hs in ("ACCUMULATION", "MARKUP"):
            parts.append(f"regime {hs}")
        details.append("Tailwind: " + " · ".join(parts))

    confirm_count = len(triggers)
    confirmed = confirm_count >= 2
    if is_bottom_zone and confirmed:
        entry_setup = "BOTTOM_CONFIRMED"
    elif is_pullback_zone and confirmed:
        entry_setup = "PULLBACK_BUY"
    elif is_bottom_zone or is_pullback_zone:
        entry_setup = "WATCH_FLOOR"
    else:
        entry_setup = "NO_SETUP"

    return {
        "confirmed": confirmed,
        "confirm_count": confirm_count,
        "triggers": triggers,
        "trigger_details": details,
        "bullish_divergence": bull_div,
        "entry_setup": entry_setup,
    }


def evaluate_breakdown_risk(
    opens: Any,
    highs: Any,
    lows: Any,
    closes: Any,
    volumes: Any,
    *,
    floor_level: Optional[float] = None,
    atr14: Optional[float] = None,
    rsi14: Optional[float] = None,
    bounce_decay: bool = False,
    touches: int = 0,
    deliv_zscore: Optional[float] = None,
    deliv_tag: Optional[str] = None,
    cmf20: Optional[float] = None,
    cmf_prev: Optional[float] = None,
    smc_event: Optional[str] = None,
    best_bull_ob: Optional[dict[str, Any]] = None,
    sector_quadrant: Optional[str] = None,
    mansfield_rs_pct: Optional[float] = None,
    hmm_state: Optional[str] = None,
    bearish_news: bool = False,
    earnings_soon: bool = False,
    bullish_divergence: bool = False,
    vol_ratio: Optional[float] = None,
) -> dict[str, Any]:
    """Layer 3 — Falling-Knife / Going-Lower Risk Score (0-100)."""
    o = np.asarray(opens, dtype=float)
    h = np.asarray(highs, dtype=float)
    l = np.asarray(lows, dtype=float)
    c = np.asarray(closes, dtype=float)
    v = np.asarray(volumes, dtype=float)
    n = min(len(o), len(h), len(l), len(c), len(v))
    if n < 20 or float(c[-1]) <= 0:
        return {"score": 0.0, "grade": "LOW", "reasons": []}

    o, h, l, c, v = o[-n:], h[-n:], l[-n:], c[-n:], v[-n:]
    cur_o, cur_h, cur_l, cur_c = float(o[-1]), float(h[-1]), float(l[-1]), float(c[-1])
    prev_c = float(c[-2])
    rng = max(cur_h - cur_l, 1e-9)
    close_loc = (cur_c - cur_l) / rng
    chg_pct = (cur_c - prev_c) / prev_c * 100.0 if prev_c > 0 else 0.0
    ret_5_pct = ((cur_c - float(c[-6])) / float(c[-6]) * 100.0) if (n >= 6 and float(c[-6]) > 0) else 0.0

    if vol_ratio is None:
        vol_ratio, _, _ = partial_day_volume_ratio(v, float(v[-1]), is_intraday=False)
    if cmf20 is None or cmf_prev is None:
        cmf_auto, cmf_p_auto = compute_cmf_value(h, l, c, v, period=20)
        cmf20 = cmf_auto if cmf20 is None else cmf20
        cmf_prev = cmf_p_auto if cmf_prev is None else cmf_prev

    score = 0.0
    reasons: list[str] = []

    # 1) Floor fatigue / broken floor / weak bottom-range close (cap 22)
    f_pts = 0.0
    if floor_level is not None and floor_level > 0:
        if cur_c < floor_level * 0.995:
            f_pts += 16.0
            reasons.append(f"Closed below support floor ₹{floor_level:,.2f}")
        elif bounce_decay and touches >= 3:
            f_pts += 12.0
            reasons.append(f"Floor fatigue ({touches} touches with shrinking bounces)")
        if cur_c <= floor_level * 1.035 and cur_c < cur_o and close_loc <= 0.25:
            f_pts += 8.0
            reasons.append("Weak red close near bottom of bar at support")
    elif cur_c < cur_o and close_loc <= 0.20 and ret_5_pct <= -4.0:
        f_pts += 8.0
        reasons.append("Weak close at session lows during slide")
    score += min(22.0, f_pts)

    # 2) Heavy-volume / high-delivery red selling (cap 22)
    s_pts = 0.0
    d_tag = str(deliv_tag or "").upper()
    if d_tag == "DISTRIBUTION_WARNING" or (deliv_zscore is not None and deliv_zscore >= 1.0 and chg_pct <= -0.5 and cur_c <= cur_o):
        s_pts += 18.0
        z_txt = f" ({deliv_zscore:+.1f}σ)" if deliv_zscore is not None else ""
        reasons.append(f"Institutional distribution / high delivery on down day{z_txt}")
    elif vol_ratio >= 1.6 and cur_c < cur_o and close_loc <= 0.30:
        s_pts += 12.0
        reasons.append(f"Heavy red volume selling ({vol_ratio:.1f}× avg)")
    score += min(22.0, s_pts)

    # 3) Negative money flow & no divergence near lows (cap 12; pure oversold alone often mean-reverts on NSE blue chips)
    m_pts = 0.0
    if cmf20 is not None and cmf20 < -0.10:
        m_pts += 6.0
        if cmf_prev is not None and cmf20 < cmf_prev:
            m_pts += 3.0
            reasons.append(f"Negative falling money flow (CMF {cmf20:+.2f})")
        else:
            reasons.append(f"Outflow pressure (CMF {cmf20:+.2f})")
    lo20 = float(np.min(l[-20:]))
    if lo20 > 0 and cur_c <= lo20 * 1.02 and not bullish_divergence:
        rsi_arr = _wilder_rsi_series(c, period=14)
        if np.isfinite(rsi_arr[-1]) and np.isfinite(rsi_arr[-6]) and float(rsi_arr[-1]) < float(rsi_arr[-6]) - 1.5:
            m_pts += 4.0
            reasons.append("New low with falling RSI (no bullish divergence)")
    score += min(12.0, m_pts)

    # 4) Bearish structure break & declining MA stack (cap 20)
    st_pts = 0.0
    ev = str(smc_event or "").upper()
    if ev in ("BEAR_BOS", "BEAR_CHOCH"):
        st_pts += 14.0
        reasons.append(f"Bearish structure break ({ev})")
    if best_bull_ob and best_bull_ob.get("invalidated"):
        st_pts += 6.0
        reasons.append("Bull Order Block invalidated")
    if n >= 50:
        sma20 = float(np.mean(c[-20:]))
        sma50 = float(np.mean(c[-50:]))
        sma200 = float(np.mean(c[-200:])) if n >= 200 else None
        if sma200 is not None and cur_c < sma20 < sma50 < sma200:
            st_pts += 6.0
            reasons.append("Full bearish stack (Price < 20 < 50 < 200 SMA)")
        elif cur_c < sma20 < sma50 and sma50 < float(np.mean(c[-55:-5])):
            st_pts += 4.0
            reasons.append("Downtrend below falling 20 & 50 SMA")
    score += min(20.0, st_pts)

    # 5) Regime & sector drag (cap 14)
    rg_pts = 0.0
    hs = str(hmm_state or "").upper()
    sq = str(sector_quadrant or "").upper()
    if hs == "MARKDOWN":
        rg_pts += 8.0
        reasons.append("HMM regime in MARKDOWN")
    if sq in ("LAGGING", "WEAKENING"):
        rg_pts += 4.0
        reasons.append(f"Sector RRG {sq}")
    if mansfield_rs_pct is not None and mansfield_rs_pct <= -5.0:
        rg_pts += 4.0
        reasons.append(f"Weak relative strength (RS {mansfield_rs_pct:+.1f}%)")
    score += min(14.0, rg_pts)

    # 6) Expanding volatility on red slide / unfilled gap down (cap 18 — empirically highest MAE driver)
    v_pts = 0.0
    if n >= 35 and ret_5_pct <= -3.0:
        atr_recent = compute_atr14(h, l, c, period=14)
        atr_prior = compute_atr14(h[:-14], l[:-14], c[:-14], period=14)
        if atr_prior > 0 and (atr_recent / atr_prior) >= 1.20:
            v_pts += 6.0
            reasons.append(f"Expanding selloff volatility ({atr_recent / atr_prior:.2f}× ATR)")
    gap_info = classify_gap(cur_o, cur_c, prev_c, min_gap_pct=2.0)
    if gap_info and gap_info.get("weight_key") == "gap_down_open":
        v_pts += 14.0
        reasons.append("Unfilled gap-down pressure (-8.6% avg MAE cohort)")
    score += min(18.0, v_pts)

    # 7) Catalyst pressure (cap 18)
    c_pts = 0.0
    if bearish_news:
        c_pts += 12.0
        reasons.append("Negative news sentiment catalyst")
    if earnings_soon:
        c_pts += 8.0
        reasons.append("Earnings event gap risk")
    score += min(18.0, c_pts)

    final_score = round(max(0.0, min(100.0, score)), 1)
    if final_score >= 60.0:
        grade = "FALLING_KNIFE"
    elif final_score >= 30.0:
        grade = "WATCH"
    else:
        grade = "LOW"

    return {
        "score": final_score,
        "grade": grade,
        "reasons": reasons[:6],
    }
