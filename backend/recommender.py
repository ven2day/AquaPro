"""Unified Recommendation Engine — combines all strategies into a ranked list of trade ideas.

For each stock in the universe:
1. Check all signals (gap, volume, breakout, S/R proximity, cyclical)
2. Score based on confluence (how many signals align)
3. Weight by historical strategy win rate
4. Return top-ranked opportunities with clear BUY/SELL/HOLD recommendations
"""

import math
import os
import threading
from typing import Any
import yfinance as yf
import numpy as np
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any
from backend.scanner import NIFTY_50, NIFTY_100, BSE_250, UNIVERSES
from backend.market_cache import (
    _ttl_seconds,
    get_cached_history_only,
    get_history,
    is_bar_stale,
    normalize_yf_symbol,
    peek_history_meta,
    prefetch_histories,
)
from backend.orderblocks import (
    apply_p90_flow_strength,
    compute_volume_profile_metrics,
    evaluate_flow_confluence,
    locate_actionable_order_block,
)
from backend.signal_primitives import (
    classify_gap,
    close_breakout_status,
    compute_atr14,
    evaluate_bottom_turnaround,
    evaluate_breakdown_risk,
    evaluate_extension_gate,
    partial_day_volume_ratio,
    prior_sr_bounds,
    wilder_rsi,
)
from tradingagents.utils.market_calendar import IST


# Historical win rates (baseline — will be overridden by live performance data if available)
DEFAULT_WEIGHTS = {
    "gap_up_filled": 1.5,      # Gap up that filled = strong buying
    "gap_down_filled": 1.5,    # Gap down that filled = strong buying (reversal)
    "gap_up_open": -0.5,       # Unfilled gap up = fade signal (historically 35% win rate)
    "gap_down_open": -0.5,     # Unfilled gap down = fade signal
    "volume_bullish": 2.0,     # Volume spike with green candle
    "volume_bearish": -2.0,    # Volume spike with red candle
    "breakout_vol_confirmed": 3.0,  # Best signal: 71% win rate
    "breakout_weak": 1.0,      # Breakout without volume = moderate
    "near_support": 2.0,       # Price near support = bounce candidate
    "near_resistance": -1.5,   # Price near resistance = rejection candidate
    "breakdown_support": -2.5, # Price broke below support = strong bearish
    "cyclical_bullish": 1.5,   # Current month historically bullish
    "cyclical_bearish": -1.5,  # Current month historically bearish
    "rsi_oversold": 1.5,       # RSI < 30 = oversold bounce candidate
    "rsi_overbought": -1.0,    # RSI > 70 = overbought pullback risk
    "uptrend_strong": 1.0,     # Price above 50 SMA and 200 SMA
    "golden_stack": 1.5,       # Positional trend: 20 > 50 > 200 SMA with positive 60d momentum
    "downtrend_strong": -1.0,  # Price below 50 SMA and 200 SMA
    # DhanHQ v2 Live Multi-Stream Intelligence & CAS Closing Auction weights
    "dhan_news_bullish": 1.5,         # Positive Dhan sentiment news catalyst
    "dhan_news_bearish": -1.75,       # Negative Dhan sentiment news risk veto
    "dhan_mover_bullish": 1.25,       # NSE Top Gainer / Volume Shocker confirmation
    "dhan_mover_bearish": -1.0,       # NSE Top Loser pressure
    "dhan_oi_long_buildup": 1.25,     # F&O Open Interest Gainer + rising price
    "dhan_oi_short_buildup": -1.25,   # F&O Open Interest Gainer + falling price
    "dhan_tech_bullish": 1.25,        # Dhan 24-Indicator bullish consensus
    "dhan_tech_bearish": -1.25,       # Dhan 24-Indicator bearish consensus
    "dhan_fundamental_bullish": 1.0,  # Strong ROE + Debt/Equity + Institutional shareholding
    "dhan_fundamental_bearish": -1.0, # Negative ROE or excessive leverage warning
    "dhan_cas_bullish": 1.75,         # 3:15-3:30 PM CAS buy order-book imbalance (BTST)
    "dhan_cas_bearish": -1.75,        # 3:15-3:30 PM CAS sell order-book pressure
}


_CYC_MEM_LOCK = threading.Lock()
_CYC_MONTH_CACHE: dict[str, dict[str, tuple[float, int]]] = {}


def _load_cyclical_month_map(symbols: list[str], now_ist_dt: datetime) -> dict[str, tuple[float, int]]:
    """Return cached {ticker_upper: (avg_month_return, n_years)} for the current month."""
    key = f"cyc_month:v1:{now_ist_dt.year}-{now_ist_dt.month}-{1 if now_ist_dt.day >= 25 else 0}"
    with _CYC_MEM_LOCK:
        cached_map = _CYC_MONTH_CACHE.get(key)
        if cached_map:
            return cached_map

    if not os.environ.get("PYTEST_CURRENT_TEST"):
        try:
            from backend.fast_store import fast_get

            disk_map = fast_get(key)
            if isinstance(disk_map, dict) and len(disk_map) >= 50:
                parsed = {str(k): (float(v[0]), int(v[1])) for k, v in disk_map.items() if isinstance(v, (list, tuple)) and len(v) >= 2}
                with _CYC_MEM_LOCK:
                    _CYC_MONTH_CACHE[key] = parsed
                return parsed
        except Exception:
            pass

    # Compute fast from cached 5y SQLite JSON rows (only needs date + Close, no full DataFrame construction)
    out: dict[str, tuple[float, int]] = {}
    try:
        import orjson
        from backend.db import ensure_db, get_db

        ensure_db()
        norm_syms = list({normalize_yf_symbol(s) for s in symbols})
        cur_mo = now_ist_dt.month
        cur_yr = now_ist_dt.year
        with get_db() as conn:
            for i in range(0, len(norm_syms), 400):
                chunk = norm_syms[i : i + 400]
                ph = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    f"SELECT symbol, ohlcv_json FROM market_ohlcv_cache WHERE period = '5y' AND interval = '1d' AND symbol IN ({ph})",
                    chunk,
                ).fetchall()
                for r in rows:
                    raw = r["ohlcv_json"]
                    if not raw:
                        continue
                    try:
                        bars = orjson.loads(raw)
                    except Exception:
                        continue
                    if not bars or len(bars) < 400:
                        continue
                    by_ym: dict[tuple[int, int], list[float]] = {}
                    for b in bars:
                        if len(b) < 5 or b[4] is None:
                            continue
                        ds = str(b[0])
                        try:
                            yr = int(ds[:4])
                            mo = int(ds[5:7])
                            c = float(b[4])
                        except (TypeError, ValueError):
                            continue
                        if mo != cur_mo or (yr == cur_yr and now_ist_dt.day < 25):
                            continue
                        if (yr, mo) not in by_ym:
                            by_ym[(yr, mo)] = [c, c]
                        else:
                            by_ym[(yr, mo)][1] = c
                    samples = [
                        ((last_c / first_c) - 1.0) * 100.0
                        for (first_c, last_c) in by_ym.values()
                        if first_c > 0 and math.isfinite(last_c / first_c)
                    ]
                    if len(samples) >= 2:
                        sym_u = str(r["symbol"]).upper()
                        base_u = sym_u.split(".", 1)[0]
                        val = (round(sum(samples) / len(samples), 4), len(samples))
                        out[sym_u] = val
                        out[base_u] = val
    except Exception:
        pass

    if out and not os.environ.get("PYTEST_CURRENT_TEST"):
        with _CYC_MEM_LOCK:
            _CYC_MONTH_CACHE.clear()
            _CYC_MONTH_CACHE[key] = out
        try:
            from backend.fast_store import fast_get, fast_set

            fast_set(key, {k: [v[0], v[1]] for k, v in out.items()}, ttl_seconds=43200)
        except Exception:
            pass
    return out


# Live-tuned overrides loaded from the settings table at the start of each
# `recommend()` call. Defaults to a copy of DEFAULT_WEIGHTS until the
# signal_performance "Apply" endpoint persists overrides.
_ACTIVE_WEIGHTS: dict[str, float] = dict(DEFAULT_WEIGHTS)


def _refresh_active_weights() -> tuple[dict[str, float], str | None]:
    """Pull tuned overrides (if any) from settings and return `(weights, regime)`.

    Three-layer merge:
        1. DEFAULT_WEIGHTS (hardcoded baseline)
        2. recommender_tuned_weights (Tier 1.1: global signal tuning)
        3. recommender_regime_weights[current_regime] (Tier 4.1: conditional)
    """
    global _ACTIVE_WEIGHTS, _ACTIVE_REGIME
    try:
        from backend.signal_performance import get_active_weights_for_regime
        current_regime = None
        try:
            from backend.market_regime import get_current_regime
            current_regime = (get_current_regime() or {}).get("regime")
        except Exception:
            pass
        weights = get_active_weights_for_regime(current_regime)
        _ACTIVE_REGIME = current_regime
        _ACTIVE_WEIGHTS = weights
        return weights, current_regime
    except Exception:
        weights = dict(DEFAULT_WEIGHTS)
        _ACTIVE_WEIGHTS = weights
        _ACTIVE_REGIME = None
        return weights, None


# Tracks the regime that produced the currently-loaded weights, surfaced in
# the recommendation response so the UI can display "weights tuned for HIGH_VOL".
_ACTIVE_REGIME: str | None = None


def _sanitize_json_safe(obj):
    """Recursively replace NaN/Inf floats with None so Starlette strict JSON never fails."""
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if hasattr(obj, "item"):
        try:
            v = obj.item()
            if isinstance(v, float) and not math.isfinite(v):
                return None
            return v
        except Exception:
            pass
    if isinstance(obj, dict):
        return {k: _sanitize_json_safe(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize_json_safe(v) for v in obj]
    if isinstance(obj, tuple):
        return [_sanitize_json_safe(v) for v in obj]
    return obj


def _compute_rsi(closes, period=14):
    """Wilder's smoothed RSI calculation guarded against NaN/Inf values."""
    return wilder_rsi(closes, period=period)


def _normalize_interval(interval: str | None) -> str:
    iv = (interval or "1d").strip().lower()
    return iv if iv in ("1d", "2h", "4h") else "1d"


CANONICAL_STRATEGY_LABELS: dict[str, str] = {
    "breakout": "Breakout",
    "volume": "Volume Surge",
    "gap": "Gap Move",
    "sr_bounce": "Support / Reversal",
    "trend": "Trend Alignment",
    "seasonal": "Seasonality & Macro",
    "dhan_catalyst": "Dhan Catalyst & Movers",
    "cas_auction": "CAS Auction & BTST",
}


def extract_strategy_tags(signals: list[dict]) -> list[str]:
    """Map individual signal triggers into canonical strategy family tags."""
    found: set[str] = set()
    for s in signals or []:
        t = str(s.get("type") or "")
        if t.startswith("CAS Auction"):
            found.add("cas_auction")
        elif t.startswith("Dhan "):
            found.add("dhan_catalyst")
            if "Volume Shocker" in t:
                found.add("volume")
            elif "24-Tech" in t:
                found.add("trend")
        elif "Breakout" in t or "Breakdown" in t:
            found.add("breakout")
            if "Volume Confirmed" in t:
                found.add("volume")
        elif "Volume Spike" in t:
            found.add("volume")
        elif t.startswith("Gap "):
            found.add("gap")
            if "Reversal" in t:
                found.add("sr_bounce")
        elif "Support" in t or "Resistance" in t or t.startswith("RSI "):
            found.add("sr_bounce")
        elif "Uptrend" in t or "Downtrend" in t or "Golden Stack" in t:
            found.add("trend")
        elif "Cyclical" in t or "FII/DII" in t:
            found.add("seasonal")
    order = (
        "breakout",
        "volume",
        "sr_bounce",
        "gap",
        "trend",
        "seasonal",
        "dhan_catalyst",
        "cas_auction",
    )
    return [k for k in order if k in found]


def build_plain_summary(direction: str, signals: list[dict]) -> str:
    """Create a plain-English 1-line summary of why a stock has its current rating."""
    if not signals:
        return "Holding neutral — no strategy triggers active on the latest bar."
    is_bear = direction in ("SELL", "STRONG SELL")
    target_dir = "BEARISH" if is_bear else "BULLISH"
    aligned = [s for s in signals if s.get("direction") == target_dir]
    chosen = aligned if aligned else signals
    chosen_sorted = sorted(chosen, key=lambda s: abs(float(s.get("weight") or 0)), reverse=True)[:3]
    parts = []
    for s in chosen_sorted:
        st = str(s.get("type") or "").strip()
        sv = str(s.get("value") or "").strip()
        parts.append(f"{st} ({sv})" if sv and len(sv) <= 36 else st)
    if direction == "NEUTRAL":
        return "Watch setup: " + " · ".join(parts)
    return " · ".join(parts)


_RECOMMEND_LOCKS_GUARD = threading.Lock()
_RECOMMEND_LOCKS: dict[str, threading.Lock] = {}


def _get_recommend_lock(key: str) -> threading.Lock:
    with _RECOMMEND_LOCKS_GUARD:
        lock = _RECOMMEND_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _RECOMMEND_LOCKS[key] = lock
        return lock


def _analyze_stock(
    ticker: str,
    force_refresh: bool = False,
    interval: str = "1d",
    include_forming: bool = True,
    weights_override: dict[str, float] | None = None,
    prefetched_hist: Any = None,
) -> dict | None:
    """Analyze a single stock and return signals + score + data freshness."""
    try:
        iv = _normalize_interval(interval)
        is_intraday = iv in ("2h", "4h")
        hist_period = "6mo" if is_intraday else "1y"
        bar_unit = iv if is_intraday else "d"
        weights = dict(weights_override) if weights_override is not None else (DEFAULT_WEIGHTS if is_intraday else _ACTIVE_WEIGHTS)
        symbol = ticker if ("." in ticker or ticker.startswith("^")) else f"{ticker}.NS"
        real_mc = getattr(get_history, "__module__", "") == "backend.market_cache"
        if prefetched_hist is not None:
            from backend.market_cache import is_bar_forming
            hist = prefetched_hist
            meta = peek_history_meta(symbol, period=hist_period, interval=iv) if real_mc else None
        elif real_mc:
            from backend.market_cache import get_history_meta, is_bar_forming
            hist, meta = get_history_meta(
                symbol,
                period=hist_period,
                interval=iv,
                force_refresh=force_refresh,
            )
        else:
            hist = get_history(symbol, period=hist_period)
            meta = None

        if hist.empty:
            return None

        bar_is_forming = False
        if real_mc:
            bar_is_forming = is_bar_forming(hist.index[-1], iv)
            if not include_forming and bar_is_forming and len(hist) > 1:
                hist = hist.iloc[:-1]
                bar_is_forming = False

        if hist.empty or len(hist) < 50:
            return None

        raw_last_idx = hist.index[-1]
        if is_intraday and hasattr(raw_last_idx, "strftime"):
            latest_bar_date = raw_last_idx.strftime("%Y-%m-%d %H:%M")
        elif meta and meta.get("latest_bar"):
            latest_bar_date = str(meta.get("latest_bar"))
        else:
            latest_bar_date = raw_last_idx.strftime("%Y-%m-%d") if hasattr(raw_last_idx, "strftime") else str(raw_last_idx)[:10]

        now_utc = datetime.now(timezone.utc)
        data_fetched_at = (meta or {}).get("fetched_at") or now_utc.isoformat()
        data_fetched_at_ist = (meta or {}).get("fetched_at_ist") or now_utc.astimezone(IST).strftime("%Y-%m-%d %H:%M:%S IST")
        data_source = (meta or {}).get("source") or ("dhan_or_cache" if real_mc else "direct")
        cache_hit = False if force_refresh else bool((meta or {}).get("age_seconds", 0) > 1.0)
        stale_bar = is_bar_stale(latest_bar_date, interval=iv)

        opens = hist["Open"].values
        closes = hist["Close"].values
        highs = hist["High"].values
        lows = hist["Low"].values
        volumes = hist["Volume"].values

        current_close = float(closes[-1])
        current_open = float(hist.iloc[-1]["Open"])
        current_high = float(highs[-1])
        current_low = float(lows[-1])
        prev_close = float(closes[-2])
        if (
            not math.isfinite(current_close)
            or not math.isfinite(prev_close)
            or prev_close <= 0
            or current_close <= 0
        ):
            return None
        current_volume = float(volumes[-1])
        vol_ratio, avg_volume, effective_volume = partial_day_volume_ratio(
            volumes,
            current_volume,
            is_intraday=is_intraday,
            bar_is_forming=bar_is_forming,
        )

        signals = []
        score = 0.0
        direction = "NEUTRAL"

        # === GAP ANALYSIS ===
        gap_info = classify_gap(current_open, current_close, prev_close, min_gap_pct=2.0)
        if gap_info:
            w = float(weights[gap_info["weight_key"]])
            score += w
            signals.append({
                "type": gap_info["type"],
                "direction": gap_info["direction"],
                "value": gap_info["value"],
                "weight": w,
            })

        # === VOLUME SPIKE ===
        if avg_volume > 0 and effective_volume > 0 and vol_ratio >= 2.0:
            price_change = (current_close - prev_close) / prev_close * 100
            if price_change > 0.5 and current_close >= current_open:
                score += weights["volume_bullish"]
                signals.append({"type": "Volume Spike (Bullish)", "direction": "BULLISH", "value": f"{vol_ratio:.1f}x avg", "weight": weights["volume_bullish"]})
            elif price_change < -0.5 and current_close <= current_open:
                score += weights["volume_bearish"]
                signals.append({"type": "Volume Spike (Bearish)", "direction": "BEARISH", "value": f"{vol_ratio:.1f}x avg", "weight": weights["volume_bearish"]})

        # === BREAKOUT (close beyond strictly prior 20-bar high/low; zero-volume cannot confirm) ===
        brk_info = close_breakout_status(current_close, highs, lows, vol_ratio, lookback=20, bar_unit=bar_unit)
        if brk_info:
            w = float(weights[brk_info["weight_key"]])
            score += w
            signals.append({
                "type": brk_info["type"],
                "direction": brk_info["direction"],
                "value": brk_info["value"],
                "weight": w,
            })

        # === SUPPORT/RESISTANCE PROXIMITY (strictly prior 60 bars so breakouts don't self-penalize) ===
        recent_high, recent_low = prior_sr_bounds(highs, lows, lookback=60)
        distance_to_high = (recent_high - current_close) / current_close * 100
        distance_to_low = (current_close - recent_low) / current_close * 100

        if 0.0 <= distance_to_low < 2.0:  # Within 2% above prior 60-bar low
            score += weights["near_support"]
            signals.append({"type": "Near Major Support", "direction": "BULLISH", "value": f"{distance_to_low:.1f}% above low", "weight": weights["near_support"]})
        elif 0.0 <= distance_to_high < 2.0:  # Within 2% below prior 60-bar high
            score += weights["near_resistance"]
            signals.append({"type": "Near Major Resistance", "direction": "BEARISH", "value": f"{distance_to_high:.1f}% below high", "weight": weights["near_resistance"]})

        # === RSI (Wilder's smoothed over full series) ===
        if len(closes) >= 15:
            rsi = _compute_rsi(closes)
            if rsi is not None and rsi < 30:
                score += weights["rsi_oversold"]
                signals.append({"type": "RSI Oversold", "direction": "BULLISH", "value": f"RSI {rsi:.1f}", "weight": weights["rsi_oversold"]})
            elif rsi is not None and rsi > 70:
                score += weights["rsi_overbought"]
                signals.append({"type": "RSI Overbought", "direction": "BEARISH", "value": f"RSI {rsi:.1f}", "weight": weights["rsi_overbought"]})
        else:
            rsi = None

        # === CYCLICAL (MONTHLY — require >=2 completed historical years of this month) ===
        if not is_intraday and hasattr(hist.index, "month"):
            now_ist_dt = datetime.now(IST)
            current_month = now_ist_dt.month
            current_year = now_ist_dt.year
            avg_month_return: float | None = None
            n_month_years = 0

            cyc_key_mem = f"cyc_month:v1:{current_year}-{current_month}-{1 if now_ist_dt.day >= 25 else 0}"
            cyc_map = _CYC_MONTH_CACHE.get(cyc_key_mem) if real_mc else None
            if cyc_map:
                hit_cyc = cyc_map.get(symbol.upper()) or cyc_map.get(ticker.upper())
                if hit_cyc is not None:
                    avg_month_return, n_month_years = hit_cyc

            if avg_month_return is None:
                cyc_hist = hist
                if real_mc and not os.environ.get("PYTEST_CURRENT_TEST") and cyc_map is None:
                    try:
                        df_5y = get_cached_history_only(symbol, period="5y", interval="1d")
                        if df_5y is not None and len(df_5y) >= 400:
                            cyc_hist = df_5y
                    except Exception:
                        pass
                if hasattr(cyc_hist.index, "month"):
                    monthly_closes = cyc_hist["Close"].groupby([cyc_hist.index.year, cyc_hist.index.month]).agg(["first", "last"])
                    monthly_rets = ((monthly_closes["last"] / monthly_closes["first"]) - 1.0) * 100.0
                    month_samples = [
                        float(ret) for (yr, mo), ret in monthly_rets.items()
                        if mo == current_month
                        and not (yr == current_year and now_ist_dt.day < 25)
                        and math.isfinite(ret)
                    ]
                    if len(month_samples) >= 2:
                        avg_month_return = float(np.mean(month_samples))
                        n_month_years = len(month_samples)

            if avg_month_return is not None and n_month_years >= 2:
                if avg_month_return > 1.5:
                    score += weights["cyclical_bullish"]
                    signals.append({"type": "Cyclical (Bullish Month)", "direction": "BULLISH", "value": f"+{avg_month_return:.2f}% avg ({n_month_years}y)", "weight": weights["cyclical_bullish"]})
                elif avg_month_return < -1.5:
                    score += weights["cyclical_bearish"]
                    signals.append({"type": "Cyclical (Bearish Month)", "direction": "BEARISH", "value": f"{avg_month_return:.2f}% avg ({n_month_years}y)", "weight": weights["cyclical_bearish"]})

        # === TREND (Moving Averages) & HORIZON CLASSIFICATION ===
        sma20 = float(np.mean(closes[-20:])) if len(closes) >= 20 else current_close
        sma50 = float(np.mean(closes[-50:])) if len(closes) >= 50 else current_close
        sma100 = float(np.mean(closes[-100:])) if len(closes) >= 100 else None
        sma200 = float(np.mean(closes[-200:])) if len(closes) >= 200 else None

        # 14-day ATR for tomorrow entry/SL/target sizing
        atr14 = compute_atr14(highs, lows, closes, period=14)

        trend_baseline = sma200 if sma200 is not None else sma100
        if sma200 is not None:
            if current_close > sma50 > sma200:
                score += weights["uptrend_strong"]
                signals.append({"type": "Strong Uptrend", "direction": "BULLISH", "value": "Price > 50 SMA > 200 SMA", "weight": weights["uptrend_strong"]})
                ret_60d = (current_close - float(closes[-60])) / float(closes[-60]) * 100 if len(closes) >= 60 else 0.0
                if sma20 > sma50 > sma200 and ret_60d > 2.0:
                    w_gs = weights.get("golden_stack", 1.5)
                    score += w_gs
                    signals.append({"type": "Positional Golden Stack", "direction": "BULLISH", "value": f"20>50>200 SMA (+{ret_60d:.1f}% 60{bar_unit})", "weight": w_gs})
            elif current_close < sma50 < sma200:
                score += weights["downtrend_strong"]
                signals.append({"type": "Strong Downtrend", "direction": "BEARISH", "value": "Price < 50 SMA < 200 SMA", "weight": weights["downtrend_strong"]})
        elif sma100 is not None and current_close > sma50 > sma100:
            score += weights["uptrend_strong"]
            signals.append({"type": "Strong Uptrend", "direction": "BULLISH", "value": "Price > 50 SMA > 100 SMA", "weight": weights["uptrend_strong"]})

        # === LIVE ORDERFLOW / FOOTPRINT SIGNAL (when real DhanHQ live bars exist) ===
        footprint_signal: dict | None = None
        if include_forming:
            try:
                from backend.footprint import get_footprint_recorder

                fp_sig = get_footprint_recorder().get_signal(ticker, timeframe="5m")
                footprint_signal = fp_sig
                adj = float(fp_sig.get("score_adjustment") or 0.0)
                if fp_sig.get("available") and abs(adj) > 0.0:
                    score += adj
                    signals.append({
                        "type": "Order Flow (Footprint)",
                        "direction": "BULLISH" if adj > 0 else "BEARISH",
                        "value": str(fp_sig.get("headline") or ""),
                        "weight": round(adj, 2),
                    })
            except Exception:
                footprint_signal = None

        # === QUANT PLAYBOOK SWEET-SPOT CONSENSUS SIGNAL (4-level, zero-network cache lookup) ===
        playbook_consensus: dict | None = None
        try:
            from backend.quant_playbook import get_playbook_symbol_consensus

            pb_sig = get_playbook_symbol_consensus(ticker)
            if pb_sig:
                playbook_consensus = pb_sig
                w_pb = float(pb_sig.get("weight") or 0.0)
                if abs(w_pb) > 0.0:
                    score += w_pb
                    signals.append({
                        "type": f"Playbook Consensus ({pb_sig.get('signal')})",
                        "direction": "BULLISH" if w_pb > 0 else "BEARISH",
                        "value": str(pb_sig.get("headline") or ""),
                        "weight": round(w_pb, 2),
                    })
                elif pb_sig.get("crowded"):
                    signals.append({
                        "type": "Playbook Crowded Warning",
                        "direction": "NEUTRAL",
                        "value": str(pb_sig.get("headline") or ""),
                        "weight": 0.0,
                    })
        except Exception:
            playbook_consensus = None

        # Separate Short-Term (1-15d breakout/volume/swing) vs Long-Term (positional trend) scores
        st_types = {
            "Gap Up (Held)", "Gap Up (Filled)", "Gap Down (Filled - Reversal)",
            "Volume Spike (Bullish)", "Breakout (Volume Confirmed)",
            "Breakout (Weak Volume)", "Near Major Support", "RSI Oversold",
            "Order Flow (Footprint)",
        }
        lt_types = {"Strong Uptrend", "Positional Golden Stack", "Cyclical (Bullish Month)", "Near Major Support"}
        short_term_score = round(sum(s["weight"] for s in signals if s["type"] in st_types), 2)
        if current_close > sma20 and rsi is not None and 40 <= rsi <= 68:
            short_term_score = round(short_term_score + 0.5, 2)

        long_term_score = round(sum(s["weight"] for s in signals if s["type"] in lt_types), 2)
        if trend_baseline is not None and current_close > trend_baseline and current_close > sma50:
            # Healthy positional trend capped at 25% above baseline SMA and RSI <= 65 to avoid chasing tops
            dist_base = (current_close - trend_baseline) / trend_baseline * 100
            if dist_base <= 25:
                long_term_score = round(long_term_score + 1.5, 2)
            if rsi is not None and 35 <= rsi <= 65:
                long_term_score = round(long_term_score + 1.0, 2)

        is_st = short_term_score >= 2.0
        is_lt = long_term_score >= 2.5
        if is_st and is_lt:
            horizon = "BOTH"
        elif is_lt:
            horizon = "LONG_TERM"
        else:
            horizon = "SHORT_TERM"

        # Primary setup label
        bullish_names = [s["type"] for s in signals if s["direction"] == "BULLISH"]
        if any("Breakout" in n for n in bullish_names):
            setup_type = "Breakout Setup"
        elif any("Volume" in n for n in bullish_names):
            setup_type = "Volume Accumulation"
        elif any("Support" in n or "RSI Oversold" in n or "Reversal" in n for n in bullish_names):
            setup_type = "Support / Reversal"
        elif "Strong Uptrend" in bullish_names:
            setup_type = "Positional Uptrend"
        else:
            setup_type = bullish_names[0] if bullish_names else "Mixed Setup"

        # Actionable entry zone, stop-loss, and profit targets (ATR + swing levels)
        swing_low_5 = float(np.min(lows[-5:]))
        swing_high_5 = float(np.max(highs[-5:]))
        entry_limit = round(current_close, 2)
        rr_mult = 2.5 if (horizon == "LONG_TERM" or is_intraday) else 2.0

        if score >= 0:
            entry_zone_low = round(max(recent_low, current_close - (0.35 if is_intraday else 0.5) * atr14), 2)
            entry_zone_high = round(current_close + 0.15 * atr14, 2)
            if is_intraday:
                sl_raw = max(swing_low_5 * 0.996, entry_limit - 1.2 * atr14)
                stop_loss = round(max(entry_limit * 0.96, min(sl_raw, entry_limit * 0.992)), 2)
            elif horizon == "LONG_TERM" and sma50 < current_close:
                sl_raw = max(sma200 * 0.97 if sma200 else recent_low * 0.98, entry_limit - 2.5 * atr14)
                stop_loss = round(min(sl_raw, entry_limit * 0.985), 2)
            else:
                sl_raw = max(recent_low * 0.99, entry_limit - 1.5 * atr14)
                stop_loss = round(min(sl_raw, entry_limit * 0.985), 2)
            risk = max(entry_limit - stop_loss, entry_limit * 0.008)
            target_1 = round(entry_limit + 1.5 * risk, 2)
            target_2 = round(entry_limit + rr_mult * risk, 2)
        else:
            entry_zone_low = round(current_close - 0.15 * atr14, 2)
            entry_zone_high = round(min(recent_high, current_close + (0.35 if is_intraday else 0.5) * atr14), 2)
            sl_raw = min(swing_high_5 * 1.004, entry_limit + (1.2 if is_intraday else 1.5) * atr14)
            stop_loss = round(min(entry_limit * 1.04, max(sl_raw, entry_limit * 1.008)), 2)
            risk = max(stop_loss - entry_limit, entry_limit * 0.008)
            target_1 = round(entry_limit - 1.5 * risk, 2)
            target_2 = round(entry_limit - rr_mult * risk, 2)

        # === DETERMINE OVERALL RECOMMENDATION ===
        if score >= 4.0:
            direction = "STRONG BUY"
        elif score >= 2.0:
            direction = "BUY"
        elif score <= -4.0:
            direction = "STRONG SELL"
        elif score <= -2.0:
            direction = "SELL"
        else:
            direction = "NEUTRAL"

        # Count only weighted (non-evidence-only) aligned signals
        bullish_signals = [
            s for s in signals
            if s.get("direction") == "BULLISH" and not s.get("evidence_only") and abs(float(s.get("weight") or 0.0)) > 1e-9
        ]
        bearish_signals = [
            s for s in signals
            if s.get("direction") in ("BEARISH", "FADE") and not s.get("evidence_only") and abs(float(s.get("weight") or 0.0)) > 1e-9
        ]

        # Confidence: based on number of aligned signals AND score magnitude
        aligned_count = max(len(bullish_signals), len(bearish_signals))
        confidence = "HIGH" if aligned_count >= 4 else ("MEDIUM" if aligned_count >= 2 else "LOW")

        abs_score = abs(score)
        base_prob = 50.0
        score_edge = min(abs_score * 4, 30)
        alignment_bonus = min(aligned_count * 2, 15)
        success_probability = round(min(base_prob + score_edge + alignment_bonus, 85), 0)
        if abs_score < 2:
            success_probability = 50

        price_change_day = (current_close - prev_close) / prev_close * 100

        strategy_tags = extract_strategy_tags(signals)
        plain_summary = build_plain_summary(direction, signals)

        vp = compute_volume_profile_metrics(
            opens=opens,
            highs=highs,
            lows=lows,
            closes=closes,
            volumes=volumes,
            lookback_bars=(32 if is_intraday else 20),
        )
        ob_dir = 1 if score >= 0 else -1
        ob_info = locate_actionable_order_block(
            opens=opens,
            highs=highs,
            lows=lows,
            closes=closes,
            volumes=volumes,
            direction=ob_dir,
            timestamps=hist.index,
            atr14=atr14,
            vwap=vp.get("vwap"),
            is_intraday=is_intraday,
        )
        primary_ob = ob_info.get("primary")
        flow_confluence = evaluate_flow_confluence(
            ltp=current_close,
            vwap=vp.get("vwap"),
            poc=vp.get("poc"),
            buy_pct=vp.get("buy_pct"),
            cvd=vp.get("cvd"),
            volume=vp.get("volume"),
        )

        # Three-layer entry quality (computed cleanly from closed/current bars; refined post-enrichment with delivery/HMM/RRG)
        ext_info = evaluate_extension_gate(
            closes=closes,
            highs=highs,
            lows=lows,
            atr14=atr14,
            rsi14=rsi,
            recent_high=recent_high,
            is_intraday=is_intraday,
        )
        span_60 = max(recent_high - recent_low, 1e-9)
        pos_60_pct = max(0.0, min(100.0, (current_close - recent_low) / span_60 * 100.0))
        is_bottom_zone = bool(span_60 / max(recent_low, 1e-9) >= 0.08 and pos_60_pct <= 35.0 and distance_to_low <= 4.0)
        is_pullback_zone = bool(
            (sma200 is not None and current_close >= sma200 * 0.98)
            and (recent_high > 0 and 6.0 <= (recent_high - current_close) / recent_high * 100.0 <= 24.0)
            and (
                abs(current_close - sma50) / max(sma50, 1e-9) <= 0.035
                or (sma200 is not None and abs(current_close - sma200) / max(sma200, 1e-9) <= 0.035)
                or (primary_ob and primary_ob.get("bull") and float(primary_ob.get("dist_pct") or 99.0) <= 3.0)
            )
        )
        tail_n = min(65, len(closes))
        turn_base = evaluate_bottom_turnaround(
            opens[-tail_n:],
            highs[-tail_n:],
            lows[-tail_n:],
            closes[-tail_n:],
            volumes[-tail_n:],
            floor_level=recent_low if is_bottom_zone else None,
            atr14=atr14,
            best_bull_ob=(primary_ob if (primary_ob and primary_ob.get("bull")) else None),
            is_bottom_zone=is_bottom_zone,
            is_pullback_zone=is_pullback_zone,
            vol_ratio=vol_ratio,
        )
        knife_base = evaluate_breakdown_risk(
            opens[-tail_n:],
            highs[-tail_n:],
            lows[-tail_n:],
            closes[-tail_n:],
            volumes[-tail_n:],
            floor_level=recent_low if is_bottom_zone else None,
            atr14=atr14,
            rsi14=rsi,
            best_bull_ob=(primary_ob if (primary_ob and primary_ob.get("bull")) else None),
            bullish_divergence=bool(turn_base.get("bullish_divergence")),
            vol_ratio=vol_ratio,
        )

        return {
            "ticker": ticker,
            "symbol": symbol,
            "interval": iv,
            "bar_status": "FORMING" if bar_is_forming else "CLOSED",
            "price": round(current_close, 2),
            "change_pct": round(price_change_day, 2),
            "rsi": round(rsi, 1) if rsi else None,
            "score": round(score, 2),
            "direction": direction,
            "confidence": confidence,
            "success_probability": int(success_probability),
            "signals": signals,
            "strategy_tags": strategy_tags,
            "plain_summary": plain_summary,
            "footprint_signal": footprint_signal,
            "playbook_consensus": playbook_consensus,
            "bullish_signal_count": len(bullish_signals),
            "bearish_signal_count": len(bearish_signals),
            "near_support": round(recent_low, 2),
            "near_resistance": round(recent_high, 2),
            "horizon": horizon,
            "short_term_score": short_term_score,
            "long_term_score": long_term_score,
            "setup_type": setup_type,
            "extension": ext_info,
            "turnaround": turn_base,
            "breakdown_risk": knife_base,
            "entry_timing": (
                "FALLING_KNIFE"
                if knife_base["grade"] == "FALLING_KNIFE"
                else (
                    "WAIT_PULLBACK"
                    if ext_info["is_extended"]
                    else (
                        "BOTTOM_CONFIRMED"
                        if (is_bottom_zone and turn_base["confirmed"])
                        else (
                            "PULLBACK_BUY"
                            if (is_pullback_zone and turn_base["confirmed"])
                            else ("WATCH_FLOOR" if (is_bottom_zone or is_pullback_zone) else "NEUTRAL")
                        )
                    )
                )
            ),
            "_entry_flags": {
                "is_bottom_zone": is_bottom_zone,
                "is_pullback_zone": is_pullback_zone,
                "vol_ratio": round(vol_ratio, 3),
                "chg_pct": round(price_change_day, 3),
                "cur_c_lt_o": bool(current_close < current_open),
            },
            "_tp_ctx": {
                "swing_low_5": round(swing_low_5, 4),
                "swing_high_5": round(swing_high_5, 4),
                "sma50": round(sma50, 4),
                "sma200": round(sma200, 4) if sma200 is not None else None,
            },
            "trade_plan": {
                "entry_limit": entry_limit,
                "entry_zone_low": entry_zone_low,
                "entry_zone_high": entry_zone_high,
                "stop_loss": stop_loss,
                "ob_stop_loss": primary_ob["ob_sl"] if primary_ob else None,
                "target_1": target_1,
                "target_2": target_2,
                "atr_14": round(atr14, 2),
                "rr_ratio": rr_mult,
            },
            "order_block": primary_ob,
            "order_block_zones": ob_info.get("zones", []),
            "flow_confluence": flow_confluence,
            "data_fetched_at": data_fetched_at,
            "data_fetched_at_ist": data_fetched_at_ist,
            "latest_bar_date": latest_bar_date,
            "data_source": data_source,
            "cache_hit": cache_hit,
            "is_stale_bar": stale_bar,
        }
    except Exception as e:
        return None


def _recompute_classification(result: dict, new_score: float) -> dict:
    """Centralized post-overlay classification for direction, confidence, and probability."""
    sigs = result.get("signals") or []
    weighted = [
        s for s in sigs
        if not s.get("evidence_only") and abs(float(s.get("weight") or 0.0)) > 1e-9
    ]
    bull_count = sum(1 for s in weighted if s.get("direction") == "BULLISH")
    bear_count = sum(1 for s in weighted if s.get("direction") in ("BEARISH", "FADE"))
    result["bullish_signal_count"] = bull_count
    result["bearish_signal_count"] = bear_count

    rounded = round(float(new_score), 2)
    if rounded >= 4.0:
        direction = "STRONG BUY"
    elif rounded >= 2.0:
        direction = "BUY"
    elif rounded <= -4.0:
        direction = "STRONG SELL"
    elif rounded <= -2.0:
        direction = "SELL"
    else:
        direction = "NEUTRAL"

    aligned = bull_count if rounded >= 0 else bear_count
    confidence = "HIGH" if (aligned >= 4 or abs(rounded) >= 5.5) else ("MEDIUM" if aligned >= 2 else "LOW")

    abs_score = abs(rounded)
    # Smooth, monotonic probability curve (no discontinuous jump at |score|=2.0)
    raw_prob = 50.0 + min(abs_score * 3.5, 22.0) + min(aligned * 2.0, 12.0)
    if direction == "NEUTRAL":
        raw_prob = min(raw_prob, 54.0)
    success_probability = int(round(min(max(raw_prob, 50.0), 85.0), 0))

    result["score"] = rounded
    result["direction"] = direction
    result["confidence"] = confidence
    result["success_probability"] = success_probability
    return result


def _rebuild_trade_plan(result: dict) -> dict:
    """Recompute trade_plan after all overlays so targets/stops always match final direction."""
    tp = dict(result.get("trade_plan") or {})
    price = float(result.get("price") or 0.0)
    if price <= 0:
        result.pop("_tp_ctx", None)
        return result

    atr14 = float(tp.get("atr_14") or (price * 0.015))
    rr_mult = float(tp.get("rr_ratio") or 2.0)
    is_intraday = result.get("interval") in ("2h", "4h")
    horizon = result.get("horizon") or "SHORT_TERM"
    recent_low = float(result.get("near_support") or (price * 0.96))
    recent_high = float(result.get("near_resistance") or (price * 1.04))
    ctx = result.pop("_tp_ctx", None) or {}
    swing_low_5 = float(ctx.get("swing_low_5") or recent_low)
    swing_high_5 = float(ctx.get("swing_high_5") or recent_high)
    sma50 = float(ctx.get("sma50") or price)
    sma200 = ctx.get("sma200")

    entry_limit = round(price, 2)
    is_bull = float(result.get("score") or 0.0) >= 0

    # Re-align primary order_block if overlays flipped the score direction
    ob_zones = result.get("order_block_zones") or []
    if ob_zones:
        want_dir = "BULLISH" if is_bull else "BEARISH"
        cur_ob = result.get("order_block")
        if not isinstance(cur_ob, dict) or cur_ob.get("dir") != want_dir:
            matching = [
                z for z in ob_zones
                if isinstance(z, dict)
                and z.get("dir") == want_dir
                and not z.get("invalidated")
                and (
                    (is_bull and float(z.get("mid") or price) <= price * 1.03)
                    or (not is_bull and float(z.get("mid") or price) >= price * 0.97)
                )
            ]
            result["order_block"] = matching[0] if matching else None
            tp["ob_stop_loss"] = result["order_block"].get("ob_sl") if result["order_block"] else None

    if is_bull:
        entry_zone_low = round(max(recent_low, price - (0.35 if is_intraday else 0.5) * atr14), 2)
        entry_zone_high = round(price + 0.15 * atr14, 2)
        if is_intraday:
            sl_raw = max(swing_low_5 * 0.996, entry_limit - 1.2 * atr14)
            stop_loss = round(max(entry_limit * 0.96, min(sl_raw, entry_limit * 0.992)), 2)
        elif horizon == "LONG_TERM" and sma50 < price:
            sl_raw = max(sma200 * 0.97 if sma200 else recent_low * 0.98, entry_limit - 2.5 * atr14)
            stop_loss = round(min(sl_raw, entry_limit * 0.985), 2)
        else:
            sl_raw = max(recent_low * 0.99, entry_limit - 1.5 * atr14)
            stop_loss = round(min(sl_raw, entry_limit * 0.985), 2)
        risk = max(entry_limit - stop_loss, entry_limit * 0.008)
        target_1 = round(entry_limit + 1.5 * risk, 2)
        target_2 = round(entry_limit + rr_mult * risk, 2)
        # Preserve Dhan Pivot R1/R2 blend if valid on the bullish side
        di = result.get("dhan_intel") or {}
        piv_r1 = di.get("pivot_r1")
        piv_r2 = di.get("pivot_r2")
        if piv_r1 and price * 1.006 <= piv_r1 <= price * 1.08:
            blended_t1 = round((target_1 * 0.6) + (piv_r1 * 0.4), 2)
            if blended_t1 > entry_limit:
                target_1 = blended_t1
            if piv_r2 and piv_r2 > target_1 and piv_r2 <= price * 1.14:
                target_2 = round((target_2 * 0.5) + (piv_r2 * 0.5), 2)
        if target_2 < target_1:
            target_2 = round(target_1 + 0.5 * risk, 2)
    else:
        entry_zone_low = round(price - 0.15 * atr14, 2)
        entry_zone_high = round(min(recent_high, price + (0.35 if is_intraday else 0.5) * atr14), 2)
        sl_raw = min(swing_high_5 * 1.004, entry_limit + (1.2 if is_intraday else 1.5) * atr14)
        stop_loss = round(min(entry_limit * 1.04, max(sl_raw, entry_limit * 1.008)), 2)
        risk = max(stop_loss - entry_limit, entry_limit * 0.008)
        target_1 = round(entry_limit - 1.5 * risk, 2)
        target_2 = round(entry_limit - rr_mult * risk, 2)
        di = result.get("dhan_intel") or {}
        piv_s1 = di.get("pivot_s1")
        if piv_s1 and price * 0.92 <= piv_s1 <= price * 0.994:
            blended_t1 = round((target_1 * 0.6) + (piv_s1 * 0.4), 2)
            if blended_t1 < entry_limit:
                target_1 = blended_t1
        if target_2 > target_1:
            target_2 = round(target_1 - 0.5 * risk, 2)

    tp["entry_limit"] = entry_limit
    tp["entry_zone_low"] = entry_zone_low
    tp["entry_zone_high"] = entry_zone_high
    tp["stop_loss"] = stop_loss
    tp["target_1"] = target_1
    tp["target_2"] = target_2
    result["trade_plan"] = tp
    return result


def _apply_market_bias(result: dict, bias: dict) -> dict:
    """Apply market-wide FII/DII bias to a single stock result."""
    if not bias or bias.get("score_adjustment", 0) == 0:
        return result

    adj = bias["score_adjustment"]
    new_score = round(result["score"] + adj, 2)

    # Add FII/DII as a visible signal
    fii_signal = {
        "type": f"FII/DII Flow ({bias['bias']})",
        "direction": "BULLISH" if adj > 0 else ("BEARISH" if adj < 0 else "NEUTRAL"),
        "value": bias["reasoning"],
        "weight": adj,
    }
    result["signals"] = list(result.get("signals", [])) + [fii_signal]
    _recompute_classification(result, float(result.get("score", 0)) + adj)
    result["market_bias_applied"] = bias["bias"]
    return result


def _apply_concentration_filter(result: dict, concentration_check: dict) -> dict:
    """Apply sector concentration penalty if adding this trade would over-expose."""
    if not concentration_check:
        return result

    sector = concentration_check.get("sector", "Other")
    result["sector"] = sector

    adj = concentration_check.get("score_adjustment", 0)
    if adj == 0:
        return result

    new_score = round(result["score"] + adj, 2)
    warnings = concentration_check.get("warnings", [])

    conc_signal = {
        "type": f"Sector Concentration ({sector})",
        "direction": "BEARISH",
        "value": "; ".join(warnings) if warnings else "Approaching sector limit",
        "weight": adj,
    }
    result["signals"] = list(result.get("signals", [])) + [conc_signal]
    result["concentration_warning"] = "; ".join(warnings) if warnings else None
    result["concentration_breach"] = concentration_check.get("would_breach", False)
    _recompute_classification(result, new_score)
    return result


def _apply_event_filter(result: dict, event_filter: dict) -> dict:
    """Apply event-based score adjustment (earnings, RBI, Budget, etc)."""
    if not event_filter or not event_filter.get("has_event"):
        return result

    adj = event_filter.get("score_adjustment", 0)
    if adj == 0:
        return result

    new_score = round(result["score"] + adj, 2)

    # Add event as a visible "signal"
    warning = event_filter.get("warning") or "Upcoming event"
    event_signal = {
        "type": f"Event Risk ({warning})",
        "direction": "BEARISH",
        "value": warning,
        "weight": adj,
    }
    result["signals"] = list(result.get("signals", [])) + [event_signal]
    result["event_warning"] = warning
    result["upcoming_events"] = event_filter.get("events", [])
    _recompute_classification(result, new_score)
    return result


def recommend(
    universe: str = "nifty100",
    min_signals: int = 2,
    apply_market_bias: bool = True,
    apply_event_filter: bool = True,
    apply_concentration_check: bool = True,
    total_capital: float = 500000,
    force_refresh: bool = False,
    interval: str = "1d",
    include_forming: bool = True,
    apply_dhan_intel: bool | None = None,
    live: bool = False,
) -> dict:
    """Run recommendation engine across a stock universe.

    Args:
        universe: nifty50, nifty100, or bse250
        min_signals: minimum number of aligned signals to recommend
        apply_market_bias: if True, FII/DII flow adjusts each stock's score
        apply_event_filter: if True, upcoming earnings/RBI/Budget penalize scores
        apply_concentration_check: if True, penalize stocks that would over-concentrate sector
        total_capital: portfolio capital for concentration % calculation
        force_refresh: if True, bypass cache and pull fresh OHLCV for ALL symbols
        interval: candle timeframe ('1d', '2h', or '4h')
        include_forming: if True, include live in-progress 2h/4h bar; if False, closed bars only
        live: if True during NSE market hours, ensures ~55s live quote freshness instead of 5m stale cache
    """
    from backend.market_cache import (
        expected_latest_trading_day,
        get_data_freshness_report,
        is_nse_open,
        record_active_watch,
    )
    from backend.fast_store import fast_get, fast_invalidate, fast_set
    from backend.universe_store import canonicalize_universe_slug

    universe = canonicalize_universe_slug(universe, base_universes=UNIVERSES, default_key="nifty100")

    iv = _normalize_interval(interval)
    is_intraday = iv in ("2h", "4h")
    hist_period = "6mo" if is_intraday else "1y"
    market_open_now = bool(is_nse_open())

    real_mc = getattr(get_history, "__module__", "") == "backend.market_cache"
    if real_mc and not os.environ.get("PYTEST_CURRENT_TEST"):
        try:
            record_active_watch(universe, iv, period=hist_period, wake_if_needed=True)
        except Exception:
            pass

    fast_key = f"recommend:{universe}:{min_signals}:{iv}:{int(include_forming)}"
    use_fast = (
        real_mc
        and apply_market_bias
        and apply_event_filter
        and apply_concentration_check
        and total_capital == 500000
        and apply_dhan_intel is not False
    )
    def _is_cached_usable(cached_payload: Any) -> bool:
        if not (
            isinstance(cached_payload, dict)
            and cached_payload.get("universe") == universe
            and cached_payload.get("interval", "1d") == iv
        ):
            return False
        if not live:
            return True
        df_meta = cached_payload.get("data_freshness") or {}
        ts_str = str(df_meta.get("newest_fetched_at") or df_meta.get("refreshed_at") or "")
        age_sec = None
        if ts_str:
            try:
                dt_ts = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
                if dt_ts.tzinfo is None:
                    dt_ts = dt_ts.replace(tzinfo=timezone.utc)
                age_sec = (datetime.now(timezone.utc) - dt_ts).total_seconds()
            except Exception:
                age_sec = None
        if market_open_now and (age_sec is None or age_sec >= 50.0):
            return False
        if not market_open_now and (age_sec is None or age_sec >= 120.0) and int(df_meta.get("stale_count") or 0) > 0:
            try:
                cov = get_data_freshness_report(universe=universe, period=hist_period, interval=iv).get("universe_coverage", {})
                if int(cov.get("expired_ttl_symbols") or 0) > 0:
                    return False
            except Exception:
                pass
        return True

    if use_fast and not force_refresh:
        cached_payload = fast_get(fast_key)
        if isinstance(cached_payload, dict) and _is_cached_usable(cached_payload):
            return cached_payload

    lock = _get_recommend_lock(fast_key)
    with lock:
        if use_fast and not force_refresh:
            cached_payload = fast_get(fast_key)
            if isinstance(cached_payload, dict) and _is_cached_usable(cached_payload):
                return cached_payload
        if force_refresh:
            fast_invalidate("recommend:")
            fast_invalidate("daily_verdict")

        return _recommend_uncached(
            universe=universe,
            min_signals=min_signals,
            apply_market_bias=apply_market_bias,
            apply_event_filter=apply_event_filter,
            apply_concentration_check=apply_concentration_check,
            total_capital=total_capital,
            force_refresh=force_refresh,
            iv=iv,
            is_intraday=is_intraday,
            hist_period=hist_period,
            include_forming=include_forming,
            apply_dhan_intel=apply_dhan_intel,
            live=live,
            market_open_now=market_open_now,
            real_mc=real_mc,
            fast_key=fast_key,
            use_fast=use_fast,
        )


def _recommend_uncached(
    *,
    universe: str,
    min_signals: int,
    apply_market_bias: bool,
    apply_event_filter: bool,
    apply_concentration_check: bool,
    total_capital: float,
    force_refresh: bool,
    iv: str,
    is_intraday: bool,
    hist_period: str,
    include_forming: bool,
    apply_dhan_intel: bool | None,
    live: bool,
    market_open_now: bool,
    real_mc: bool,
    fast_key: str,
    use_fast: bool,
) -> dict:
    from backend.fast_store import fast_get, fast_set
    from backend.market_cache import _ttl_seconds, expected_latest_trading_day

    # Refresh learned weight overrides locally per request to avoid concurrent global race
    if not is_intraday:
        active_weights, active_regime = _refresh_active_weights()
    else:
        active_weights, active_regime = dict(DEFAULT_WEIGHTS), None

    from backend.universe_store import get_symbol_provenance, resolve_universe_tickers

    prov = get_symbol_provenance(base_universes=UNIVERSES)
    stocks = resolve_universe_tickers(universe, base_universes=UNIVERSES, default_key="nifty100")
    prefetched_map: dict = {}
    if real_mc:
        # Batch-load SQLite frames or download missing/forced in one shot
        live_ttl = 55 if (live and market_open_now and not force_refresh) else None
        prefetched_map = prefetch_histories(
            stocks,
            period=hist_period,
            interval=iv,
            ttl_seconds=live_ttl,
            max_workers=8,
            force_refresh=force_refresh,
        ) or {}

    all_results = []
    analyzed_results = []
    failed_symbols: list[str] = []

    # Fetch FII/DII market bias once (used for all stocks)
    market_bias = None
    if apply_market_bias:
        try:
            from backend.fii_dii import get_market_bias
            market_bias = get_market_bias()
        except Exception as e:
            print(f"[Recommender] FII/DII fetch failed: {e}", flush=True)

    # Fetch market-wide events once (RBI, Fed, Budget, expiry)
    today_market_events = []
    if apply_event_filter:
        try:
            from backend.calendar_data import get_market_events_in_range
            from datetime import date, timedelta
            today = date.today()
            today_market_events = get_market_events_in_range(today, today + timedelta(days=2))
        except Exception as e:
            print(f"[Recommender] Calendar fetch failed: {e}", flush=True)

    # Fetch current concentration summary once (and sector allocation snapshot for O(1) per-ticker checks)
    concentration_summary = None
    concentration_alloc = None
    if apply_concentration_check:
        try:
            from backend.concentration import get_concentration_summary, get_sector_allocation
            concentration_summary = get_concentration_summary()
            concentration_alloc = get_sector_allocation(total_capital)
        except Exception as e:
            print(f"[Recommender] Concentration check failed: {e}", flush=True)

    # Preload lightweight monthly cyclical stats once (cached 12h; eliminates 9.1s 5Y DataFrame decoding)
    if real_mc and not is_intraday and not os.environ.get("PYTEST_CURRENT_TEST"):
        try:
            _load_cyclical_month_map(stocks, datetime.now(IST))
        except Exception:
            pass

    # Pre-check earnings event tickers once instead of querying SQLite per ticker
    earnings_tickers_set: set[str] | None = None
    if apply_event_filter:
        try:
            from backend.calendar_data import get_earnings_in_range, get_event_filter_for_ticker
            if getattr(get_event_filter_for_ticker, "__module__", "") == "backend.calendar_data":
                from datetime import date, timedelta
                t_day = date.today()
                earnings_tickers_set = {
                    str(e.get("ticker") or "").upper()
                    for e in get_earnings_in_range(t_day, t_day + timedelta(days=2))
                }
        except Exception:
            earnings_tickers_set = None

    final_by_ticker: dict[str, dict] = {}
    with ThreadPoolExecutor(max_workers=10) as executor:
        # Pass prefetched DataFrames directly when available so _analyze_stock never re-resamples or stalls on missing tickers
        def _prefetched_for(tkr: str):
            if not prefetched_map:
                return None
            return prefetched_map.get(normalize_yf_symbol(tkr))

        futures = {
            executor.submit(_analyze_stock, ticker, False, iv, include_forming, active_weights, _prefetched_for(ticker)): ticker
            for ticker in stocks
            if not (real_mc and prefetched_map and _prefetched_for(ticker) is None)
        }
        if real_mc and prefetched_map:
            for ticker in stocks:
                if _prefetched_for(ticker) is None:
                    failed_symbols.append(ticker)
        for f in as_completed(futures):
            sym_tkr = futures[f]
            result = f.result()
            if result is None:
                failed_symbols.append(sym_tkr)
                continue
            t_upper = str(result.get("ticker") or sym_tkr).upper()
            csv_membership = prov["custom_symbol_to_lists"].get(t_upper, [])
            result["in_nifty50"] = t_upper in (prov.get("nifty50_set") or set())
            result["in_nifty100"] = t_upper in prov["nifty100_set"]
            result["in_619_csv"] = t_upper in (prov.get("sector619_set") or set())
            result["sector"] = (prov.get("ticker_to_sector") or {}).get(t_upper)
            result["in_custom_csv"] = len(csv_membership) > 0
            result["csv_lists"] = csv_membership
            analyzed_results.append(result)
            final_by_ticker[t_upper] = result

    # Enrich with DhanHQ v2 Multi-Stream Intelligence (Market Movers, Sentiment News,
    # 24-Technicals Consensus + Pivot R1/S1 Targets, Company Info Quality, and Live CAS BTST)
    use_dhan_intel = real_mc if apply_dhan_intel is None else bool(apply_dhan_intel)
    dhan_intelligence_summary: dict = {"enabled": False, "enriched_count": 0}
    if use_dhan_intel and final_by_ticker:
        try:
            from backend.dhan_intelligence import enrich_universe_with_dhan_intelligence
            dhan_intelligence_summary = enrich_universe_with_dhan_intelligence(
                final_by_ticker,
                weights=active_weights,
                interval=iv,
                force_refresh=force_refresh,
            )
        except Exception as e:
            print(f"[Recommender] Dhan intelligence enrichment failed: {e}", flush=True)

    apply_p90_flow_strength(final_by_ticker.values())

    swing_predictor_summary: dict = {"enabled": False, "enriched_count": 0}
    if final_by_ticker:
        try:
            from backend.swing_predictor import enrich_universe_with_swing_predictions
            swing_predictor_summary = enrich_universe_with_swing_predictions(
                final_by_ticker,
                force_refresh=force_refresh,
            )
            if is_intraday:
                for item in final_by_ticker.values():
                    sf = item.get("swing_forecast")
                    if isinstance(sf, dict):
                        sf["horizon_note"] = "1d"
        except Exception as e:
            print(f"[Recommender] Swing predictor enrichment failed: {e}", flush=True)

    def _apply_three_layer_entry_gates(item: dict, sector_quad_map: dict[str, str] | None = None) -> dict:
        ext = item.get("extension") or {}
        turn = dict(item.get("turnaround") or {})
        knife = dict(item.get("breakdown_risk") or {})
        flags = item.pop("_entry_flags", None) or {}
        sf = item.get("swing_forecast") or {}

        # Refine Turnaround & Knife Risk using post-enrichment delivery, HMM, RS, SMC & event signals
        triggers = list(turn.get("triggers") or [])
        details = list(turn.get("trigger_details") or [])
        knife_score = float(knife.get("score") or 0.0)
        knife_reasons = list(knife.get("reasons") or [])

        d_z = sf.get("deliv_zscore")
        d_tag = str(sf.get("deliv_tag") or "").upper()
        hmm = str(sf.get("hmm_state") or "").upper()
        m_rs = sf.get("mansfield_rs_pct")
        sec_q = (sector_quad_map or {}).get(str(item.get("sector") or "").lower(), "")

        if d_tag == "DISTRIBUTION_WARNING" or (d_z is not None and float(d_z) >= 1.0 and float(flags.get("chg_pct") or 0.0) <= -0.5 and flags.get("cur_c_lt_o")):
            if not any("distribution" in r.lower() for r in knife_reasons):
                knife_score += 18.0
                knife_reasons.append(f"Delivery distribution ({float(d_z):+.1f}σ)" if d_z is not None else "Delivery distribution")
        elif d_z is not None and float(d_z) >= 1.0 and float(flags.get("chg_pct") or 0.0) >= -0.35 and "INST_ABSORPTION" not in triggers:
            triggers.append("INST_ABSORPTION")
            details.append(f"Delivery accumulation ({float(d_z):+.1f}σ)")

        if hmm == "MARKDOWN" and not any("MARKDOWN" in r for r in knife_reasons):
            knife_score += 8.0
            knife_reasons.append("HMM regime MARKDOWN")
        elif hmm in ("ACCUMULATION", "MARKUP") and "CONTEXT_TAILWIND" not in triggers:
            triggers.append("CONTEXT_TAILWIND")
            details.append(f"Regime {hmm}")

        if sec_q in ("LAGGING", "WEAKENING") and not any("Sector RRG" in r for r in knife_reasons):
            knife_score += 4.0
            knife_reasons.append(f"Sector RRG {sec_q}")
        elif sec_q in ("LEADING", "IMPROVING") and "CONTEXT_TAILWIND" not in triggers:
            triggers.append("CONTEXT_TAILWIND")
            details.append(f"Sector {sec_q}")

        if m_rs is not None and float(m_rs) <= -5.0 and not any("relative strength" in r.lower() for r in knife_reasons):
            knife_score += 4.0
            knife_reasons.append(f"Weak RS ({float(m_rs):+.1f}%)")

        if item.get("event_warning") and not any("Event" in r or "Earnings" in r for r in knife_reasons):
            knife_score += 5.0
            knife_reasons.append("Upcoming event gap risk")

        knife_score = round(max(0.0, min(100.0, knife_score)), 1)
        knife_grade = "FALLING_KNIFE" if knife_score >= 60.0 else ("WATCH" if knife_score >= 30.0 else "LOW")
        knife = {"score": knife_score, "grade": knife_grade, "reasons": knife_reasons[:6]}

        turn["triggers"] = triggers
        turn["trigger_details"] = details
        turn["confirm_count"] = len(triggers)
        turn["confirmed"] = len(triggers) >= 2
        is_bot = bool(flags.get("is_bottom_zone"))
        is_pb = bool(flags.get("is_pullback_zone"))
        if is_bot and turn["confirmed"] and knife_grade != "FALLING_KNIFE":
            turn["entry_setup"] = "BOTTOM_CONFIRMED"
        elif is_pb and turn["confirmed"] and knife_grade != "FALLING_KNIFE":
            turn["entry_setup"] = "PULLBACK_BUY"
        elif is_bot or is_pb:
            turn["entry_setup"] = "WATCH_FLOOR"
        else:
            turn["entry_setup"] = "NO_SETUP"

        item["turnaround"] = turn
        item["breakdown_risk"] = knife

        is_ext = bool(ext.get("is_extended"))
        if knife_grade == "FALLING_KNIFE":
            timing = "FALLING_KNIFE"
        elif is_ext:
            timing = "WAIT_PULLBACK"
        elif turn["entry_setup"] in ("BOTTOM_CONFIRMED", "PULLBACK_BUY"):
            timing = turn["entry_setup"]
        elif is_bot or is_pb:
            timing = "WATCH_FLOOR"
        else:
            timing = "NEUTRAL"
        item["entry_timing"] = timing

        # Enforce hard entry gates on BUY / STRONG BUY
        raw_dir = item.get("direction", "NEUTRAL")
        if raw_dir in ("STRONG BUY", "BUY"):
            if knife_grade == "FALLING_KNIFE":
                item["raw_direction"] = raw_dir
                item["direction"] = "AVOID_KNIFE"
                item["gate_reason"] = f"Falling-knife risk ({knife_score:.0f}/100): " + "; ".join(knife_reasons[:2])
                item["signals"] = list(item.get("signals") or []) + [{
                    "type": "Falling-Knife Risk Veto",
                    "direction": "BEARISH",
                    "value": f"Risk {knife_score:.0f}/100",
                    "weight": 0.0,
                    "evidence_only": True,
                }]
            elif is_ext:
                item["raw_direction"] = raw_dir
                item["direction"] = "WAIT_PULLBACK"
                lim = ext.get("pullback_limit")
                item["gate_reason"] = (
                    f"Extended ({ext.get('score', 0):.0f}/100): "
                    + "; ".join((ext.get("reasons") or [])[:2])
                    + (f" — wait near ₹{lim:,.2f}" if lim else "")
                )
                item["signals"] = list(item.get("signals") or []) + [{
                    "type": "Anti-Top Extension Gate",
                    "direction": "BEARISH",
                    "value": f"Wait ≤ ₹{lim:,.2f}" if lim else f"Heat {ext.get('score', 0):.0f}/100",
                    "weight": 0.0,
                    "evidence_only": True,
                }]
            elif turn["entry_setup"] in ("BOTTOM_CONFIRMED", "PULLBACK_BUY"):
                item["signals"] = list(item.get("signals") or []) + [{
                    "type": "Confirmed Bottom Turn" if turn["entry_setup"] == "BOTTOM_CONFIRMED" else "Quality Pullback Reclaim",
                    "direction": "BULLISH",
                    "value": f"{turn['confirm_count']}/5 triggers · Knife {knife_score:.0f}",
                    "weight": 0.0,
                    "evidence_only": True,
                }]
        return item

    sector_quad_map: dict[str, str] = {}
    if real_mc and not os.environ.get("PYTEST_CURRENT_TEST"):
        try:
            sr_ov = fast_get("sector_radar:v1") or fast_get("sector_radar:overview:v1")
            if isinstance(sr_ov, dict):
                for sec in sr_ov.get("sectors") or []:
                    sn = str(sec.get("name") or sec.get("sector") or "").strip().lower()
                    qq = str(sec.get("quadrant") or "").upper()
                    if sn and qq:
                        sector_quad_map[sn] = qq
        except Exception:
            sector_quad_map = {}

    for t_upper, result in list(final_by_ticker.items()):
        if result["bullish_signal_count"] >= min_signals or result["bearish_signal_count"] >= min_signals:
            # Apply market bias (scaled for intraday 2h/4h since cyclical monthly boost is daily-only)
            if market_bias:
                if is_intraday and market_bias.get("score_adjustment", 0) != 0:
                    effective_bias = {
                        **market_bias,
                        "score_adjustment": round(float(market_bias["score_adjustment"]) * 0.4, 2),
                    }
                    result = _apply_market_bias(result, effective_bias)
                else:
                    result = _apply_market_bias(result, market_bias)
            # Apply event filter (skip redundant SQLite lookups if neither market events nor earnings match)
            if apply_event_filter:
                need_event_check = (
                    earnings_tickers_set is None
                    or bool(today_market_events)
                    or str(result["ticker"]).upper() in earnings_tickers_set
                )
                if need_event_check:
                    try:
                        from backend.calendar_data import get_event_filter_for_ticker
                        event_filter = get_event_filter_for_ticker(result["ticker"], days_ahead=2)
                        if event_filter.get("has_event"):
                            result = _apply_event_filter(result, event_filter)
                    except Exception:
                        pass
            # Apply concentration check (per-ticker, only on bullish signals)
            if apply_concentration_check and result.get("direction") in ("STRONG BUY", "BUY"):
                try:
                    from backend.concentration import check_new_trade_concentration
                    if getattr(check_new_trade_concentration, "__module__", "") == "backend.concentration" and concentration_alloc is not None:
                        conc_check = check_new_trade_concentration(
                            result["ticker"],
                            proposed_position_value=total_capital * 0.1,
                            total_capital=total_capital,
                            allocation=concentration_alloc,
                        )
                    else:
                        conc_check = check_new_trade_concentration(
                            result["ticker"],
                            proposed_position_value=total_capital * 0.1,  # 10% per position assumed
                            total_capital=total_capital,
                        )
                    result = _apply_concentration_filter(result, conc_check)
                except Exception:
                    pass
            result = _apply_three_layer_entry_gates(result, sector_quad_map=sector_quad_map)
            if result.get("direction") != "NEUTRAL":
                all_results.append(result)
        else:
            result.pop("_entry_flags", None)

        _rebuild_trade_plan(result)
        if result.get("direction") == "WAIT_PULLBACK" and (result.get("extension") or {}).get("pullback_limit"):
            tp = result.get("trade_plan") or {}
            lim = float(result["extension"]["pullback_limit"])
            tp["pullback_limit"] = lim
            tp["entry_zone_low"] = round(lim * 0.992, 2)
            tp["entry_zone_high"] = round(lim * 1.005, 2)
            result["trade_plan"] = tp
        result["strategy_tags"] = extract_strategy_tags(result.get("signals") or [])
        result["plain_summary"] = build_plain_summary(
            result.get("direction", "NEUTRAL"),
            result.get("signals") or [],
        )
        final_by_ticker[t_upper] = result

    # Separate by direction (rank confirmed bottoms & pullback buys higher inside buy buckets)
    def _buy_rank(x: dict) -> tuple[int, int, float]:
        t = x.get("entry_timing")
        t_pri = 2 if t == "BOTTOM_CONFIRMED" else (2 if t == "PULLBACK_BUY" else (1 if t == "WATCH_FLOOR" else 0))
        k_low = 1 if (x.get("breakdown_risk") or {}).get("grade") == "LOW" else 0
        return (t_pri, k_low, float(x.get("score") or 0.0))

    strong_buys = sorted([r for r in all_results if r["direction"] == "STRONG BUY"], key=_buy_rank, reverse=True)
    buys = sorted([r for r in all_results if r["direction"] == "BUY"], key=_buy_rank, reverse=True)
    wait_pullback = sorted([r for r in all_results if r["direction"] == "WAIT_PULLBACK"], key=lambda x: -float(x.get("score") or 0.0))
    avoid_knife = sorted([r for r in all_results if r["direction"] == "AVOID_KNIFE"], key=lambda x: -float((x.get("breakdown_risk") or {}).get("score") or 0.0))
    sells = sorted([r for r in all_results if r["direction"] == "SELL"], key=lambda x: x["score"])
    strong_sells = sorted([r for r in all_results if r["direction"] == "STRONG SELL"], key=lambda x: x["score"])

    csv_stocks = sorted(
        [r for r in final_by_ticker.values() if r.get("in_custom_csv")],
        key=lambda x: (-abs(float(x.get("score") or 0)), str(x.get("ticker") or "")),
    )

    universe_breakdown = {
        "total_symbols": len(stocks),
        "nifty50_symbols": sum(1 for t in stocks if str(t).upper() in (prov.get("nifty50_set") or set())),
        "nifty100_symbols": sum(1 for t in stocks if str(t).upper() in prov["nifty100_set"]),
        "custom_csv_symbols": sum(1 for t in stocks if str(t).upper() in prov["custom_symbol_to_lists"]),
        "custom_lists_count": prov["custom_lists_count"],
    }

    short_term_buys = sorted(
        [
            r for r in all_results
            if r["direction"] in ("STRONG BUY", "BUY") and r.get("horizon") in ("SHORT_TERM", "BOTH")
        ],
        key=lambda x: (-x.get("short_term_score", 0), -x["score"]),
    )
    long_term_buys = sorted(
        [
            r for r in all_results
            if r["direction"] in ("STRONG BUY", "BUY") and r.get("horizon") in ("LONG_TERM", "BOTH")
        ],
        key=lambda x: (-x.get("long_term_score", 0), -x["score"]),
    )

    # Resolve which regime overrides are currently active (1d daily calibrated only)
    regime_weight_count = 0
    if not is_intraday:
        try:
            from backend.signal_performance import get_regime_weights
            if active_regime:
                regime_weight_count = len(get_regime_weights().get(active_regime, {}))
        except Exception:
            pass

    now_utc = datetime.now(timezone.utc)
    now_ist = now_utc.astimezone(IST)
    bar_dates = [
        (r["latest_bar_date"] if is_intraday else r["latest_bar_date"][:10])
        for r in analyzed_results
        if r.get("latest_bar_date")
    ]
    fetched_times = [r["data_fetched_at"] for r in analyzed_results if r.get("data_fetched_at")]
    stale_symbols = [r["ticker"] for r in analyzed_results if r.get("is_stale_bar")]
    sources_map: dict[str, int] = {}
    cache_hits = 0
    for r in analyzed_results:
        src = str(r.get("data_source") or "unknown")
        sources_map[src] = sources_map.get(src, 0) + 1
        if r.get("cache_hit"):
            cache_hits += 1

    newest_fetched_iso = max(fetched_times) if fetched_times else None
    newest_fetched_ist = None
    if newest_fetched_iso:
        try:
            dt_nf = datetime.fromisoformat(str(newest_fetched_iso).replace("Z", "+00:00"))
            if dt_nf.tzinfo is None:
                dt_nf = dt_nf.replace(tzinfo=timezone.utc)
            newest_fetched_ist = dt_nf.astimezone(IST).strftime("%Y-%m-%d %H:%M:%S IST")
        except Exception:
            pass

    data_freshness = {
        "refreshed_at": now_utc.isoformat(),
        "refreshed_at_ist": now_ist.strftime("%Y-%m-%d %H:%M:%S IST"),
        "expected_trading_date": expected_latest_trading_day().isoformat(),
        "market_open": market_open_now,
        "live_mode": bool(live),
        "force_refresh": bool(force_refresh),
        "interval": iv,
        "include_forming": bool(include_forming),
        "total_symbols": len(stocks),
        "analyzed_ok": len(analyzed_results),
        "failed_count": len(failed_symbols),
        "failed_symbols": failed_symbols[:30],
        "stale_count": len(stale_symbols),
        "stale_symbols": stale_symbols[:30],
        "live_fetches": len(analyzed_results) - cache_hits,
        "cache_hits": cache_hits,
        "oldest_bar_date": min(bar_dates) if bar_dates else None,
        "newest_bar_date": max(bar_dates) if bar_dates else None,
        "oldest_fetched_at": min(fetched_times) if fetched_times else None,
        "newest_fetched_at": newest_fetched_iso,
        "newest_fetched_at_ist": newest_fetched_ist,
        "sources": sources_map,
    }

    result = {
        "universe": universe,
        "interval": iv,
        "include_forming": bool(include_forming),
        "total_analyzed": len(stocks),
        "total_with_signals": len(all_results),
        "universe_breakdown": universe_breakdown,
        "market_bias": market_bias,
        "today_market_events": today_market_events,
        "concentration_summary": concentration_summary,
        "active_regime": active_regime,
        "regime_weight_overrides_active": regime_weight_count,
        "dhan_intelligence": dhan_intelligence_summary,
        "swing_predictor": swing_predictor_summary,
        "data_freshness": data_freshness,
        "strong_buys": strong_buys[:75],
        "buys": buys[:75],
        "wait_pullback": wait_pullback[:50],
        "avoid_knife": avoid_knife[:50],
        "sells": sells[:75],
        "strong_sells": strong_sells[:75],
        "short_term_buys": short_term_buys[:40],
        "long_term_buys": long_term_buys[:40],
        "csv_stocks": csv_stocks,
        "entry_gate_summary": {
            "passed_buys": len(strong_buys) + len(buys),
            "confirmed_bottoms": sum(1 for r in strong_buys + buys if r.get("entry_timing") == "BOTTOM_CONFIRMED"),
            "pullback_buys": sum(1 for r in strong_buys + buys if r.get("entry_timing") == "PULLBACK_BUY"),
            "blocked_extended": len(wait_pullback),
            "blocked_falling_knife": len(avoid_knife),
        },
    }

    clean_result = _sanitize_json_safe(result)

    if use_fast:
        try:
            fast_ttl = 55 if (live and market_open_now) else _ttl_seconds()
            fast_set(fast_key, clean_result, ttl_seconds=fast_ttl)
        except Exception:
            pass

    if iv == "1d":
        if os.environ.get("PYTEST_CURRENT_TEST"):
            try:
                from backend.shadow_trades import record_shadow_trades_from_recommendations
                record_shadow_trades_from_recommendations(clean_result)
            except Exception as e:
                print(f"[Recommender] shadow recording failed: {e}", flush=True)
        else:
            def _bg_shadow(payload: dict) -> None:
                try:
                    from backend.shadow_trades import record_shadow_trades_from_recommendations
                    record_shadow_trades_from_recommendations(payload)
                except Exception as exc:
                    print(f"[Recommender] shadow recording failed: {exc}", flush=True)

            threading.Thread(
                target=_bg_shadow,
                args=(clean_result,),
                name="shadow-recorder",
                daemon=True,
            ).start()

    return clean_result


def recommend_single(
    ticker: str,
    *,
    force_refresh: bool = False,
    interval: str = "1d",
    include_forming: bool = True,
    apply_market_bias: bool = True,
    apply_event_filter: bool = True,
    apply_concentration_check: bool = True,
    total_capital: float = 500000,
    apply_dhan_intel: bool | None = None,
) -> dict | None:
    """Analyze a single stock using the exact same tuned weights & overlays as `recommend()`."""
    iv = _normalize_interval(interval)
    is_intraday = iv in ("2h", "4h")
    if not is_intraday:
        active_weights, _ = _refresh_active_weights()
    else:
        active_weights = dict(DEFAULT_WEIGHTS)

    result = _analyze_stock(
        ticker,
        force_refresh=force_refresh,
        interval=iv,
        include_forming=include_forming,
        weights_override=active_weights,
    )
    if not result:
        return None

    t_upper = str(result.get("ticker") or ticker).upper()
    by_ticker = {t_upper: result}

    real_mc = getattr(get_history, "__module__", "") == "backend.market_cache"
    use_dhan_intel = real_mc if apply_dhan_intel is None else bool(apply_dhan_intel)
    if use_dhan_intel:
        try:
            from backend.dhan_intelligence import enrich_universe_with_dhan_intelligence
            enrich_universe_with_dhan_intelligence(
                by_ticker,
                weights=active_weights,
                interval=iv,
                force_refresh=force_refresh,
            )
        except Exception:
            pass

    try:
        from backend.swing_predictor import enrich_universe_with_swing_predictions
        enrich_universe_with_swing_predictions(by_ticker, force_refresh=force_refresh)
        if is_intraday and isinstance(result.get("swing_forecast"), dict):
            result["swing_forecast"]["horizon_note"] = "1d"
    except Exception:
        pass

    if apply_market_bias:
        try:
            from backend.fii_dii import get_market_bias
            market_bias = get_market_bias()
            if market_bias:
                if is_intraday and market_bias.get("score_adjustment", 0) != 0:
                    market_bias = {
                        **market_bias,
                        "score_adjustment": round(float(market_bias["score_adjustment"]) * 0.4, 2),
                    }
                result = _apply_market_bias(result, market_bias)
        except Exception:
            pass

    if apply_event_filter:
        try:
            from backend.calendar_data import get_event_filter_for_ticker
            event_filter = get_event_filter_for_ticker(result["ticker"], days_ahead=2)
            if event_filter.get("has_event"):
                result = _apply_event_filter(result, event_filter)
        except Exception:
            pass

    if apply_concentration_check and result.get("direction") in ("STRONG BUY", "BUY"):
        try:
            from backend.concentration import check_new_trade_concentration
            conc_check = check_new_trade_concentration(
                result["ticker"],
                proposed_position_value=total_capital * 0.1,
                total_capital=total_capital,
            )
            result = _apply_concentration_filter(result, conc_check)
        except Exception:
            pass

    _rebuild_trade_plan(result)
    result["strategy_tags"] = extract_strategy_tags(result.get("signals") or [])
    result["plain_summary"] = build_plain_summary(
        result.get("direction", "NEUTRAL"),
        result.get("signals") or [],
    )
    return _sanitize_json_safe(result)
