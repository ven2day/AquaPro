"""Universe-wide Support & Resistance Buy Opportunity Scanner.

Evaluates every stock in the selected universe strictly for long/purchase setups
near Support with clear Risk:Reward to Resistance, plain-English explanations
("what should I buy and what is causing it"), and share count affordability.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import math
import os
import threading
import time
from typing import Any, Optional

import numpy as np

from backend.concentration import get_sector_for_ticker
from backend.market_cache import get_history, is_nse_open, normalize_yf_symbol, prefetch_cached_histories, prefetch_histories
from backend.orderblocks import compute_volume_profile_metrics, locate_actionable_order_block
from backend.scanner import UNIVERSES
from backend.signal_primitives import compute_atr14, wilder_rsi
from backend.sr_engine import (
    canonical_daily_pivots,
    compute_support_resistance_zones,
    evaluate_bottom_support_setup,
)
from backend.stock_list import NSE_STOCKS
from backend.universe_store import canonicalize_universe_slug, resolve_universe_tickers
from tradingagents.utils.market_calendar import IST

_PERIOD_BARS = {
    "1mo": 22,
    "3mo": 65,
    "6mo": 130,
    "1y": 252,
    "2y": 504,
}

_SR_SCAN_LOCKS_GUARD = threading.Lock()
_SR_SCAN_LOCKS: dict[str, threading.Lock] = {}
_SR_SCAN_MEM_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_SR_SCAN_MEM_LOCK = threading.Lock()


def _mem_get_sr_scan(cache_key: str) -> Optional[dict[str, Any]]:
    now_m = time.monotonic()
    with _SR_SCAN_MEM_LOCK:
        hit = _SR_SCAN_MEM_CACHE.get(cache_key)
        if hit and now_m < hit[0]:
            return hit[1]
        if hit:
            _SR_SCAN_MEM_CACHE.pop(cache_key, None)
    return None


def _mem_set_sr_scan(cache_key: str, payload: dict[str, Any], ttl_seconds: float) -> None:
    exp = time.monotonic() + ttl_seconds
    with _SR_SCAN_MEM_LOCK:
        _SR_SCAN_MEM_CACHE[cache_key] = (exp, payload)
        if len(_SR_SCAN_MEM_CACHE) > 48:
            oldest_key = min(_SR_SCAN_MEM_CACHE, key=lambda k: _SR_SCAN_MEM_CACHE[k][0])
            _SR_SCAN_MEM_CACHE.pop(oldest_key, None)


def _get_sr_scan_lock(key: str) -> threading.Lock:
    with _SR_SCAN_LOCKS_GUARD:
        lock = _SR_SCAN_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _SR_SCAN_LOCKS[key] = lock
        return lock


def _clean_ticker(raw: str) -> str:
    s = str(raw or "").strip().upper()
    for suf in (".NS", ".BO"):
        if s.endswith(suf):
            s = s[: -len(suf)]
    return s


def _explain_confluence(tags: list[str]) -> str:
    label_map = {
        "50 SMA": "50-day avg",
        "200 SMA": "200-day avg",
        "Bull OB": "Bullish Order Block",
        "Bear OB": "Bearish Order Block",
        "PP": "Daily Pivot",
        "POC": "High-Volume POC",
        "VAH": "Value Area High",
        "VAL": "Value Area Low",
        "Role Flip": "Prior Resistance turned Support",
    }
    return ", ".join(label_map.get(t, t) for t in tags[:3])


def _analyze_sr_buy_symbol(
    ticker: str,
    period: str,
    prefetched_map: Optional[dict[str, Any]] = None,
    delivery_map: Optional[dict[str, dict[str, Any]]] = None,
    sector_quad_map: Optional[dict[str, str]] = None,
) -> Optional[dict[str, Any]]:
    clean = _clean_ticker(ticker)
    if not clean:
        return None
    symbol = f"{clean}.NS"
    real_mc = getattr(get_history, "__module__", "") == "backend.market_cache"

    if prefetched_map:
        hist_full = prefetched_map.get(symbol)
        if hist_full is None:
            hist_full = prefetched_map.get(normalize_yf_symbol(symbol))
        if hist_full is None:
            hist_full = prefetched_map.get(clean)
    else:
        fetch_period = "2y" if period == "2y" else "1y"
        try:
            hist_full = get_history(symbol, period=fetch_period if real_mc else period)
        except Exception:
            return None

    if hist_full is None or hist_full.empty or len(hist_full) < 15:
        return None

    # Keep 1Y slice for SMA200/50 trend context, and period slice for S/R zone detection
    bars_n = _PERIOD_BARS.get(period, 65)
    hist = hist_full.iloc[-bars_n:] if len(hist_full) > bars_n else hist_full
    if len(hist) < 12:
        hist = hist_full

    try:
        opens_f = hist_full["Open"].astype(float).to_numpy()
        highs_f = hist_full["High"].astype(float).to_numpy()
        lows_f = hist_full["Low"].astype(float).to_numpy()
        closes_f = hist_full["Close"].astype(float).to_numpy()
        vols_f = (
            hist_full["Volume"].fillna(0).astype(float).to_numpy()
            if "Volume" in hist_full.columns
            else np.zeros(len(closes_f), dtype=float)
        )
    except Exception:
        return None

    price = float(closes_f[-1])
    prev_close = float(closes_f[-2]) if len(closes_f) >= 2 else price
    if not (math.isfinite(price) and price > 0 and math.isfinite(prev_close) and prev_close > 0):
        return None

    chg_pct = round((price - prev_close) / prev_close * 100.0, 2)
    atr14 = max(compute_atr14(highs_f, lows_f, closes_f, period=14), price * 0.008)
    rsi14 = wilder_rsi(closes_f, period=14)
    sma20 = float(np.mean(closes_f[-20:])) if len(closes_f) >= 20 else None
    sma50 = float(np.mean(closes_f[-50:])) if len(closes_f) >= 50 else None
    sma200 = float(np.mean(closes_f[-200:])) if len(closes_f) >= 200 else None

    avg_vol = float(np.mean(vols_f[-21:-1])) if len(vols_f) >= 21 else float(np.mean(vols_f))
    vol_ratio = round(float(vols_f[-1]) / avg_vol, 2) if avg_vol > 0 else 1.0

    # Volume profile & Bullish Order Block on period slice
    sl_n = min(len(hist), len(closes_f))
    o_p = opens_f[-sl_n:]
    h_p = highs_f[-sl_n:]
    l_p = lows_f[-sl_n:]
    c_p = closes_f[-sl_n:]
    v_p = vols_f[-sl_n:]

    vp_metrics = compute_volume_profile_metrics(
        opens=o_p,
        highs=h_p,
        lows=l_p,
        closes=c_p,
        volumes=v_p,
        lookback_bars=min(30, len(c_p)),
    )
    ob_info = locate_actionable_order_block(
        opens=o_p,
        highs=h_p,
        lows=l_p,
        closes=c_p,
        volumes=v_p,
        direction=1,
        timestamps=list(hist.index),
        atr14=atr14,
        vwap=vp_metrics.get("vwap"),
        is_intraday=False,
    )
    ob_zones = ob_info.get("zones") or []
    best_bull_ob = ob_info.get("best_bull")

    pivots, _, _ = canonical_daily_pivots(symbol, daily_hist=hist)
    sr = compute_support_resistance_zones(
        hist,
        n_levels=3,
        pivots=pivots,
        order_blocks=ob_zones,
        vp_metrics=vp_metrics,
    )
    sr_full = (
        sr
        if len(hist_full) == len(hist)
        else compute_support_resistance_zones(
            hist_full,
            n_levels=3,
            pivots=pivots,
            order_blocks=ob_zones,
            vp_metrics=vp_metrics,
        )
    )
    supports = sr.get("supports") or []
    resistances = sr.get("resistances") or []
    s1 = supports[0] if supports else None
    r1 = resistances[0] if resistances else None
    r2 = resistances[1] if len(resistances) > 1 else None

    s1_level = float(s1["level"]) if s1 else None
    r1_level = float(r1["level"]) if r1 else None
    dist_s1_pct = round((price - s1_level) / price * 100.0, 2) if s1_level else None
    upside_r1_pct = round((r1_level - price) / price * 100.0, 2) if r1_level else None

    bounce_sl = (
        round(max(0.05, float(s1.get("zone_low") or s1_level) - 0.5 * atr14), 2)
        if s1 and s1_level
        else round(max(0.05, price - 1.5 * atr14), 2)
    )
    risk = max(price - bounce_sl, atr14 * 0.5)
    risk_pct = round(risk / price * 100.0, 2)
    target_1 = round(r1_level, 2) if (r1_level and r1_level > price) else round(price + 1.8 * risk, 2)
    target_2 = (
        round(float(r2["level"]), 2)
        if (r2 and float(r2["level"]) > target_1)
        else round(price + 2.8 * risk, 2)
    )
    rr_ratio = round(max(0.0, (target_1 - price) / risk), 2) if risk > 0 else 0.0
    sector_name = get_sector_for_ticker(clean)
    deliv_info = (delivery_map or {}).get(clean) or {}
    deliv_z = deliv_info.get("deliv_qty_zscore")
    deliv_tag = deliv_info.get("tag") or deliv_info.get("signal")
    sector_quad = (sector_quad_map or {}).get(str(sector_name or "").lower())
    bottom_info = evaluate_bottom_support_setup(
        hist_full,
        sr_full=sr_full,
        price=price,
        atr14=atr14,
        rsi14=rsi14,
        rr_ratio=rr_ratio,
        vol_ratio=vol_ratio,
        best_bull_ob=best_bull_ob,
        deliv_zscore=float(deliv_z) if deliv_z is not None else None,
        deliv_tag=str(deliv_tag) if deliv_tag else None,
        sector_quadrant=sector_quad,
    )
    ext_info = bottom_info.get("extension") or {}
    turnaround_info = bottom_info.get("turnaround") or {}
    knife_info = bottom_info.get("breakdown_risk") or {}
    entry_timing = str(bottom_info.get("entry_timing") or "NEUTRAL")

    # --- Buy Suitability Score (0-100, strictly for purchasing near Support) ---
    prox_pts = 0.0
    if dist_s1_pct is not None:
        if dist_s1_pct <= 1.2:
            prox_pts = 35.0
        elif dist_s1_pct <= 2.5:
            prox_pts = 28.0
        elif dist_s1_pct <= 4.0:
            prox_pts = 18.0
        elif dist_s1_pct <= 6.5:
            prox_pts = 9.0
        else:
            prox_pts = 2.0

    sup_pts = 0.0
    if s1:
        touches = int(s1.get("strength") or 1)
        confl = s1.get("confluence") or []
        sup_pts += min(12.0, touches * 3.0)
        sup_pts += min(10.0, len(confl) * 3.5)
        if s1.get("volume_confirmed"):
            sup_pts += 3.0

    rr_pts = 0.0
    if rr_ratio >= 2.5:
        rr_pts += 15.0
    elif rr_ratio >= 1.8:
        rr_pts += 12.0
    elif rr_ratio >= 1.3:
        rr_pts += 8.0
    elif rr_ratio >= 1.0:
        rr_pts += 4.0

    if upside_r1_pct is not None:
        if upside_r1_pct >= 5.0:
            rr_pts += 10.0
        elif upside_r1_pct >= 2.5:
            rr_pts += 6.0
        elif upside_r1_pct >= 1.2:
            rr_pts += 2.0

    health_pts = 0.0
    if sma50 is not None and price > sma50:
        health_pts += 5.0
    if sma50 is not None and sma200 is not None and sma50 > sma200:
        health_pts += 3.0
    if rsi14 is not None:
        if 30.0 <= rsi14 <= 55.0:
            health_pts += 7.0
        elif 20.0 <= rsi14 < 30.0:
            health_pts += 5.0
        elif 55.0 < rsi14 <= 66.0:
            health_pts += 3.5
        elif rsi14 > 72.0:
            health_pts -= 5.0

    buy_score = round(max(0.0, min(100.0, prox_pts + sup_pts + rr_pts + health_pts)), 1)

    if knife_info.get("grade") == "FALLING_KNIFE":
        buy_score = round(max(0.0, buy_score - 30.0), 1)
    elif ext_info.get("is_extended"):
        buy_score = round(max(0.0, buy_score - 20.0), 1)
    elif turnaround_info.get("confirmed"):
        buy_score = round(min(100.0, buy_score + 8.0), 1)

    if knife_info.get("grade") == "FALLING_KNIFE":
        verdict = "WAIT_PULLBACK"
        verdict_label = "Avoid Falling Knife"
    elif ext_info.get("is_extended"):
        verdict = "WAIT_PULLBACK"
        verdict_label = "Wait for Pullback (Extended)"
    elif (
        buy_score >= 62.0
        and dist_s1_pct is not None
        and dist_s1_pct <= 3.5
        and rr_ratio >= 1.3
        and (upside_r1_pct is None or upside_r1_pct >= 2.0)
        and (turnaround_info.get("confirmed") or bottom_info.get("is_confirmed_bottom"))
    ):
        verdict = "BUY_NOW"
        verdict_label = "Buy Confirmed Support"
    elif buy_score >= 45.0 and dist_s1_pct is not None and dist_s1_pct <= 5.5:
        verdict = "NEAR_SUPPORT"
        verdict_label = "Watch Floor Reversal"
    else:
        verdict = "WAIT_PULLBACK"
        verdict_label = "Wait for Pullback"

    # --- Plain-English "What is causing this & should I buy?" ---
    causes: list[str] = []
    caution_notes: list[str] = []

    if s1 and dist_s1_pct is not None:
        touches = int(s1.get("strength") or 1)
        confl = s1.get("confluence") or []
        confl_txt = f", backed by {_explain_confluence(confl)}" if confl else ""
        if dist_s1_pct <= 2.5:
            causes.append(
                f"Trading close to strong Support at ₹{s1_level:,.2f} ({dist_s1_pct:.1f}% above floor; buyers defended this zone {touches} time{'s' if touches != 1 else ''}{confl_txt})."
            )
        else:
            causes.append(
                f"Nearest Support floor is ₹{s1_level:,.2f} ({dist_s1_pct:.1f}% below current price, tested {touches} time{'s' if touches != 1 else ''}{confl_txt})."
            )
    else:
        caution_notes.append("No clear Support floor found in this lookback window.")

    if r1 and upside_r1_pct is not None:
        if upside_r1_pct >= 3.0:
            causes.append(
                f"Room to rise +{upside_r1_pct:.1f}% before hitting the next Resistance ceiling at ₹{r1_level:,.2f}."
            )
        else:
            caution_notes.append(
                f"Only +{upside_r1_pct:.1f}% away from Resistance ceiling at ₹{r1_level:,.2f} — upside could stall there."
            )

    if best_bull_ob and not best_bull_ob.get("invalidated"):
        ob_dist = best_bull_ob.get("dist_pct")
        if ob_dist is not None and float(ob_dist) <= 3.0:
            causes.append(
                f"Aligned with a Bullish Order Block (institutional buy zone ₹{best_bull_ob['bot']:,.2f}–₹{best_bull_ob['top']:,.2f}, quality {best_bull_ob.get('quality', 0)}/100)."
            )

    if rsi14 is not None:
        if rsi14 < 32:
            causes.append(f"RSI is {rsi14:.0f} (oversold) — selling looks stretched, favorable for a bounce.")
        elif rsi14 <= 56:
            causes.append(f"RSI is {rsi14:.0f} (healthy zone) — plenty of room to move up before getting overheated.")
        elif rsi14 > 70:
            caution_notes.append(f"RSI is {rsi14:.0f} (overbought) — stock has already rallied fast.")

    if sma50 is not None and sma200 is not None:
        if price > sma50 > sma200:
            causes.append("Long-term uptrend intact (price is above both 50-day and 200-day averages).")
        elif price < sma200:
            caution_notes.append("Price is below its 200-day average (longer-term downtrend) — wait for a clear bounce candle.")

    if vol_ratio >= 1.3:
        causes.append(f"Trading volume is {vol_ratio:.1f}× higher than usual, showing active buyer/seller participation.")

    if rr_ratio >= 1.5:
        causes.append(f"Favorable Risk-to-Reward of 1:{rr_ratio:.1f} (risking {risk_pct:.1f}% below Support for +{upside_r1_pct or 0:.1f}% to Resistance).")
    elif rr_ratio < 1.0:
        caution_notes.append(f"Low Risk-to-Reward (1:{rr_ratio:.1f}) at current price — waiting for a dip closer to Support improves safety.")

    if bottom_info["is_confirmed_bottom"] and bottom_info["bottom_support"] is not None:
        causes.insert(
            0,
            f"Confirmed Bottom Reversal at ₹{bottom_info['bottom_support']:,.2f} ({turnaround_info.get('confirm_count', 0)}/5 confirmations; Knife Risk {knife_info.get('score', 0):.0f}/100).",
        )
    elif bottom_info["is_bottom_support"] and bottom_info["bottom_support"] is not None:
        causes.insert(
            0,
            f"True Bottom Floor at ₹{bottom_info['bottom_support']:,.2f} ({bottom_info['range_pos_1y_pct']:.0f}% of 1Y range, -{bottom_info['drawdown_1y_high_pct']:.0f}% off 1Y high) — wait for 2nd turnaround trigger.",
        )
    elif bottom_info["is_pullback_buy"]:
        causes.insert(
            0,
            f"Quality Uptrend Pullback ({turnaround_info.get('confirm_count', 0)}/5 confirmations; holding 200-day trend).",
        )
    elif bottom_info["bottom_exclusion_reason"]:
        caution_notes.append(f"Bottom Filter: {bottom_info['bottom_exclusion_reason']}.")

    if turnaround_info.get("trigger_details"):
        causes.append("Turnaround proofs: " + " · ".join(turnaround_info["trigger_details"][:3]) + ".")
    if knife_info.get("grade") == "FALLING_KNIFE":
        caution_notes.insert(0, f"FALLING KNIFE RISK ({knife_info.get('score', 0):.0f}/100): " + "; ".join((knife_info.get("reasons") or [])[:3]) + ".")
    elif knife_info.get("grade") == "WATCH" and knife_info.get("reasons"):
        caution_notes.append(f"Breakdown Watch ({knife_info.get('score', 0):.0f}/100): " + "; ".join(knife_info["reasons"][:2]) + ".")
    if ext_info.get("is_extended") and ext_info.get("reasons"):
        caution_notes.insert(0, f"OVEREXTENDED ({ext_info.get('score', 0):.0f}/100): " + "; ".join(ext_info["reasons"][:2]) + (f". Limit near ₹{ext_info['pullback_limit']:,.2f}." if ext_info.get("pullback_limit") else "."))

    if knife_info.get("grade") == "FALLING_KNIFE":
        headline = f"Avoid Falling Knife ({knife_info.get('score', 0):.0f}/100 risk) — likely lower lows until selling stops and floor reclaims."
    elif ext_info.get("is_extended"):
        lim_txt = f"₹{ext_info['pullback_limit']:,.2f}" if ext_info.get("pullback_limit") else "20-EMA"
        headline = f"Extended Near Top — do not chase; wait for pullback toward {lim_txt}."
    elif verdict == "BUY_NOW":
        headline = f"Confirmed Buy — {dist_s1_pct:.1f}% above Support ₹{s1_level:,.2f} with +{upside_r1_pct or 0:.1f}% upside to Resistance ₹{target_1:,.2f}."
    elif verdict == "NEAR_SUPPORT":
        headline = f"Watch for Bounce — approaching Support ₹{s1_level:,.2f} ({dist_s1_pct:.1f}% above); confirm upward turn before buying."
    else:
        if s1_level:
            headline = f"Wait for Pullback — currently {dist_s1_pct:.1f}% above Support ₹{s1_level:,.2f}; better entry closer to ₹{s1_level:,.2f}."
        else:
            headline = "Wait — no nearby Support floor for a safe low-risk purchase."

    trend_label = (
        "Uptrend"
        if (sma50 and sma200 and price > sma50 > sma200)
        else ("Downtrend" if (sma200 and price < sma200) else "Sideways")
    )

    return {
        "ticker": clean,
        "symbol": symbol,
        "name": NSE_STOCKS.get(clean, clean),
        "sector": sector_name,
        "price": round(price, 2),
        "prev_close": round(prev_close, 2),
        "chg_pct": chg_pct,
        "buy_score": buy_score,
        "bottom_score": bottom_info["bottom_score"],
        "is_bottom_support": bottom_info["is_bottom_support"],
        "is_confirmed_bottom": bottom_info.get("is_confirmed_bottom", False),
        "is_pullback_buy": bottom_info.get("is_pullback_buy", False),
        "entry_timing": entry_timing,
        "bottom_grade": bottom_info["bottom_grade"],
        "turnaround": turnaround_info,
        "breakdown_risk": knife_info,
        "extension": ext_info,
        "sector_quadrant": sector_quad,
        "deliv_zscore": round(float(deliv_z), 2) if deliv_z is not None else None,
        "deliv_tag": deliv_tag,
        "bottom_support": bottom_info["bottom_support"],
        "dist_bottom_pct": bottom_info["dist_bottom_pct"],
        "range_pos_1y_pct": bottom_info["range_pos_1y_pct"],
        "dist_1y_low_pct": bottom_info["dist_1y_low_pct"],
        "drawdown_1y_high_pct": bottom_info["drawdown_1y_high_pct"],
        "low_1y": bottom_info["low_1y"],
        "high_1y": bottom_info["high_1y"],
        "is_sideways_or_midrange": bottom_info["is_sideways_or_midrange"],
        "bottom_exclusion_reason": bottom_info["bottom_exclusion_reason"],
        "verdict": verdict,
        "verdict_label": verdict_label,
        "support_s1": s1_level,
        "dist_s1_pct": dist_s1_pct,
        "support_strength": int(s1.get("strength") or 0) if s1 else 0,
        "support_confluence": s1.get("confluence") or [] if s1 else [],
        "resistance_r1": r1_level,
        "upside_r1_pct": upside_r1_pct,
        "resistance_strength": int(r1.get("strength") or 0) if r1 else 0,
        "supports": supports,
        "resistances": resistances,
        "pivot_points": pivots,
        "volume_profile": {
            "poc": vp_metrics.get("poc"),
            "vwap": vp_metrics.get("vwap"),
        },
        "order_blocks": ob_zones[:3],
        "best_bull_ob": best_bull_ob,
        "trade_plan": {
            "entry": round(price, 2),
            "ideal_entry": round(float(s1.get("zone_high") or s1_level), 2) if s1 and s1_level else round(price, 2),
            "stop_loss": bounce_sl,
            "target_1": target_1,
            "target_2": target_2,
            "risk_pct": risk_pct,
            "rr_ratio": rr_ratio,
        },
        "metrics": {
            "rsi14": round(rsi14, 1) if rsi14 is not None else None,
            "sma20": round(sma20, 2) if sma20 is not None else None,
            "sma50": round(sma50, 2) if sma50 is not None else None,
            "sma200": round(sma200, 2) if sma200 is not None else None,
            "atr14": round(atr14, 2),
            "volume_ratio": vol_ratio,
            "trend": trend_label,
            "period_high": round(float(np.max(h_p)), 2),
            "period_low": round(float(np.min(l_p)), 2),
        },
        "report": {
            "headline": headline,
            "causes": causes,
            "caution_notes": caution_notes,
        },
    }


def _sort_items(items: list[dict[str, Any]], sort_by: str, order: str) -> list[dict[str, Any]]:
    sb = (sort_by or "buy_score").strip().lower()
    desc = (order or "desc").strip().lower() != "asc"

    def _num(val: Any, fallback: float) -> float:
        if val is None:
            return fallback
        try:
            f = float(val)
            return f if math.isfinite(f) else fallback
        except Exception:
            return fallback

    if sb in ("ticker", "sector"):
        return sorted(items, key=lambda x: (str(x.get(sb) or ""), str(x.get("ticker") or "")), reverse=desc)

    missing_val = float("-inf") if desc else float("inf")

    def _key(x: dict[str, Any]):
        if sb == "bottom_score":
            return (1 if x.get("is_bottom_support") else 0, _num(x.get("bottom_score"), missing_val), -_num(x.get("dist_bottom_pct"), 999.0))
        if sb == "dist_bottom":
            return (_num(x.get("dist_bottom_pct"), missing_val), -_num(x.get("bottom_score"), 0.0))
        if sb == "dist_1y_low":
            return (_num(x.get("dist_1y_low_pct"), missing_val), -_num(x.get("bottom_score"), 0.0))
        if sb == "dist_support":
            return (_num(x.get("dist_s1_pct"), missing_val), -_num(x.get("buy_score"), 0.0))
        if sb == "upside_r1":
            return (_num(x.get("upside_r1_pct"), missing_val), _num(x.get("buy_score"), 0.0))
        if sb == "rr_ratio":
            return (_num((x.get("trade_plan") or {}).get("rr_ratio"), missing_val), _num(x.get("buy_score"), 0.0))
        if sb == "support_strength":
            return (_num(x.get("support_strength"), missing_val), _num(x.get("buy_score"), 0.0))
        if sb == "shares_affordable":
            return (_num(x.get("purchasable_shares"), missing_val), _num(x.get("buy_score"), 0.0))
        if sb == "price":
            return (_num(x.get("price"), missing_val), _num(x.get("buy_score"), 0.0))
        if sb == "change_pct":
            return (_num(x.get("chg_pct"), missing_val), _num(x.get("buy_score"), 0.0))
        # Default buy_score
        return (_num(x.get("buy_score"), missing_val), -_num(x.get("dist_s1_pct"), 999.0))

    return sorted(items, key=_key, reverse=desc)


def scan_universe_support_resistance(
    universe: str = "nifty100_plus_csv",
    period: str = "2y",
    budget: float = 50000.0,
    max_price: Optional[float] = None,
    max_dist_pct: Optional[float] = None,
    bottom_only: bool = False,
    sort_by: str = "buy_score",
    order: str = "desc",
    verdict_filter: str = "ALL",
    sector: str = "ALL",
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Scan a universe for Support & Resistance buy setups with full sorting & plain-English reports."""
    p = (period or "2y").strip().lower()
    if p not in _PERIOD_BARS:
        p = "2y"
    fetch_period = "2y" if p == "2y" else "1y"

    universe = canonicalize_universe_slug(universe, base_universes=UNIVERSES, default_key="nifty100")
    real_mc = getattr(get_history, "__module__", "") == "backend.market_cache"
    use_cache = real_mc and not os.environ.get("PYTEST_CURRENT_TEST")
    cache_key = f"sr_scan:v3:{universe}:{p}"

    raw_items: list[dict[str, Any]] = []
    cached = _mem_get_sr_scan(cache_key) if (use_cache and not force_refresh) else None
    if not isinstance(cached, dict) and use_cache and not force_refresh:
        from backend.fast_store import fast_get

        cached = fast_get(cache_key)
        if isinstance(cached, dict) and isinstance(cached.get("items"), list):
            _mem_set_sr_scan(cache_key, cached, ttl_seconds=(180.0 if is_nse_open() else 1800.0))

    if not (isinstance(cached, dict) and isinstance(cached.get("items"), list)):
        with _get_sr_scan_lock(cache_key):
            if use_cache and not force_refresh:
                cached = _mem_get_sr_scan(cache_key)
                if not isinstance(cached, dict):
                    from backend.fast_store import fast_get

                    cached = fast_get(cache_key)
                    if isinstance(cached, dict) and isinstance(cached.get("items"), list):
                        _mem_set_sr_scan(cache_key, cached, ttl_seconds=(180.0 if is_nse_open() else 1800.0))

            if not (isinstance(cached, dict) and isinstance(cached.get("items"), list)):
                tickers = resolve_universe_tickers(universe, base_universes=UNIVERSES, default_key="nifty100")
                prefetched_map: Optional[dict[str, Any]] = None
                if real_mc:
                    try:
                        if force_refresh:
                            prefetched_map = prefetch_histories(
                                tickers,
                                period=fetch_period,
                                interval="1d",
                                max_workers=8,
                                force_refresh=True,
                            )
                        else:
                            # Fast cache-first batch load; only fetch genuinely uncached tickers over network
                            prefetched_map = prefetch_cached_histories(
                                tickers,
                                period=fetch_period,
                                interval="1d",
                            )
                            missing_tickers = [
                                t
                                for t in tickers
                                if normalize_yf_symbol(f"{_clean_ticker(t)}.NS") not in prefetched_map
                                and f"{_clean_ticker(t)}.NS" not in prefetched_map
                            ]
                            if missing_tickers:
                                fetched_missing = prefetch_histories(
                                    missing_tickers,
                                    period=fetch_period,
                                    interval="1d",
                                    max_workers=8,
                                    force_refresh=False,
                                )
                                prefetched_map.update(fetched_missing)
                    except Exception:
                        prefetched_map = None

                delivery_map: dict[str, dict[str, Any]] = {}
                sector_quad_map: dict[str, str] = {}
                if real_mc and not os.environ.get("PYTEST_CURRENT_TEST"):
                    try:
                        from backend.nse_delivery import get_delivery_metrics_batch
                        delivery_map = get_delivery_metrics_batch(tickers) or {}
                    except Exception:
                        delivery_map = {}
                    try:
                        from backend.fast_store import fast_get
                        sr_ov = fast_get("sector_radar:v1") or fast_get("sector_radar:overview:v1")
                        if isinstance(sr_ov, dict):
                            for sec in sr_ov.get("sectors") or []:
                                sname = str(sec.get("name") or sec.get("sector") or "").strip().lower()
                                q = str(sec.get("quadrant") or "").upper()
                                if sname and q:
                                    sector_quad_map[sname] = q
                    except Exception:
                        sector_quad_map = {}

                workers = min(8, max(2, len(tickers)))
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    futs = {
                        pool.submit(_analyze_sr_buy_symbol, t, p, prefetched_map, delivery_map, sector_quad_map): t
                        for t in tickers
                    }
                    for fut in as_completed(futs):
                        try:
                            res = fut.result()
                            if res:
                                raw_items.append(res)
                        except Exception:
                            continue

                if use_cache and raw_items:
                    ttl_s = 180 if is_nse_open() else 1800
                    payload_cached = {"items": raw_items}
                    _mem_set_sr_scan(cache_key, payload_cached, ttl_seconds=float(ttl_s))
                    try:
                        from backend.fast_store import fast_set

                        fast_set(cache_key, payload_cached, ttl_seconds=ttl_s)
                    except Exception:
                        pass
            else:
                raw_items = cached["items"]
    else:
        raw_items = cached["items"]

    budget_val = max(0.0, float(budget or 0.0))
    sector_f = (sector or "ALL").strip()
    verdict_f = (verdict_filter or "ALL").strip().upper()

    sectors_set = sorted({str(it.get("sector") or "Other") for it in raw_items})
    counts = {
        "total": len(raw_items),
        "true_bottom": sum(1 for it in raw_items if it.get("is_bottom_support")),
        "confirmed_bottom": sum(1 for it in raw_items if it.get("is_confirmed_bottom")),
        "pullback_buy": sum(1 for it in raw_items if it.get("is_pullback_buy")),
        "watch_floor": sum(1 for it in raw_items if it.get("entry_timing") == "WATCH_FLOOR"),
        "falling_knife": sum(1 for it in raw_items if (it.get("breakdown_risk") or {}).get("grade") == "FALLING_KNIFE"),
        "extended": sum(1 for it in raw_items if (it.get("extension") or {}).get("is_extended")),
        "buy_now": sum(1 for it in raw_items if it.get("verdict") == "BUY_NOW"),
        "near_support": sum(1 for it in raw_items if it.get("verdict") == "NEAR_SUPPORT"),
        "wait_pullback": sum(1 for it in raw_items if it.get("verdict") == "WAIT_PULLBACK"),
    }

    enriched_rows: list[dict[str, Any]] = []
    for it in raw_items:
        price = float(it.get("price") or 0.0)
        if max_price is not None and max_price > 0 and price > max_price:
            continue
        if sector_f.upper() != "ALL" and str(it.get("sector") or "").lower() != sector_f.lower():
            continue
        if (bottom_only or verdict_f == "BOTTOM_BUY") and not it.get("is_bottom_support"):
            continue
        if verdict_f == "CONFIRMED_BOTTOM" and not it.get("is_confirmed_bottom"):
            continue
        if verdict_f == "PULLBACK_BUY" and not it.get("is_pullback_buy"):
            continue
        if verdict_f == "WATCH_FLOOR" and it.get("entry_timing") != "WATCH_FLOOR":
            continue
        if verdict_f == "FALLING_KNIFE" and (it.get("breakdown_risk") or {}).get("grade") != "FALLING_KNIFE":
            continue
        if verdict_f not in ("ALL", "BOTTOM_BUY", "CONFIRMED_BOTTOM", "PULLBACK_BUY", "WATCH_FLOOR", "FALLING_KNIFE") and str(it.get("verdict") or "") != verdict_f:
            continue
        if max_dist_pct is not None and max_dist_pct > 0:
            dist_check = it.get("dist_bottom_pct") if (bottom_only or verdict_f == "BOTTOM_BUY") else it.get("dist_s1_pct")
            if dist_check is None or float(dist_check) > max_dist_pct or float(dist_check) < -0.5:
                continue

        shares = int(budget_val // price) if (budget_val > 0 and price > 0) else 0
        tp = it.get("trade_plan") or {}
        sl = float(tp.get("stop_loss") or price)
        t1 = float(tp.get("target_1") or price)
        row = {
            **it,
            "purchasable_shares": shares,
            "capital_used": round(shares * price, 2),
            "est_risk_inr": round(shares * max(0.0, price - sl), 2),
            "est_profit_r1_inr": round(shares * max(0.0, t1 - price), 2),
        }
        enriched_rows.append(row)

    sorted_rows = _sort_items(enriched_rows, sort_by=sort_by, order=order)

    return {
        "universe": universe,
        "period": p,
        "budget": budget_val,
        "sort_by": sort_by,
        "order": order,
        "verdict_filter": verdict_f,
        "sector": sector_f,
        "sectors": sectors_set,
        "counts": counts,
        "filtered_count": len(sorted_rows),
        "generated_at_ist": datetime.now(timezone.utc).astimezone(IST).strftime("%Y-%m-%d %H:%M:%S IST"),
        "items": sorted_rows,
    }
