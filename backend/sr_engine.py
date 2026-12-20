"""Institutional Support & Resistance + Canonical Session Pivot Engine.

Combines:
- Multi-scale fractal swing detection (structural + recent tactical window so recent
  price action is never blind-spotted).
- ATR-adaptive centroid zone clustering (no chained drift, volatility-normalized).
- Volume-weighted, recency-decayed touch scoring + Role Reversal (polarity flips).
- Confluence tagging with Classic Floor Pivots, SMA50/SMA200, Volume Profile (POC/VAH/VAL),
  and Order Block zones.
- Session-aware Classic Floor Pivots (uses `[-2]` ONLY while today's IST bar is actively
  forming; uses `[-1]` post-close, on weekends/holidays, or when latest bar is already D-1).
"""

from __future__ import annotations

from datetime import datetime, time as dtime
import math
from typing import Any, Callable, Optional

import numpy as np

from backend.signal_primitives import compute_atr14
from tradingagents.utils.market_calendar import IST, is_trading_day


def calculate_pivot_points(high: float, low: float, close: float) -> dict[str, float]:
    """Calculate classic floor pivot points: PP, S1-S3, R1-R3."""
    pp = (high + low + close) / 3.0
    r1 = 2.0 * pp - low
    s1 = 2.0 * pp - high
    r2 = pp + (high - low)
    s2 = pp - (high - low)
    r3 = high + 2.0 * (pp - low)
    s3 = low - 2.0 * (high - pp)
    return {
        "pivot": round(pp, 2),
        "r1": round(r1, 2),
        "r2": round(r2, 2),
        "r3": round(r3, 2),
        "s1": round(s1, 2),
        "s2": round(s2, 2),
        "s3": round(s3, 2),
    }


def _bar_is_active_incomplete_session(bar_ts: Any, now_ist: Optional[datetime] = None) -> bool:
    """Return True only when `bar_ts` represents today's still-open NSE daily session."""
    if bar_ts is None:
        return False
    dt_now = now_ist or datetime.now(IST)
    if dt_now.tzinfo is None:
        dt_now = IST.localize(dt_now)
    try:
        bar_date = bar_ts.date() if hasattr(bar_ts, "date") else datetime.fromisoformat(str(bar_ts)[:10]).date()
    except Exception:
        return False
    if bar_date != dt_now.date():
        return False
    if not is_trading_day(dt_now.date()):
        return False
    return dt_now.time() < dtime(15, 35)


def canonical_daily_pivots(
    symbol: str,
    daily_hist: Any = None,
    fetcher: Optional[Callable[[str, str], Any]] = None,
) -> tuple[Optional[dict[str, float]], Optional[dict[str, Any]], Optional[float]]:
    """Return `(pivots, based_on, current_close)` using the latest completed daily session."""
    hist = daily_hist
    if hist is None or getattr(hist, "empty", True):
        if fetcher is None:
            from backend.market_cache import get_history

            fetcher = lambda s, p: get_history(s, period=p)
        hist = fetcher(symbol, "5d")
    if hist is None or hist.empty:
        return None, None, None

    current_close = round(float(hist.iloc[-1]["Close"]), 2)
    idx = -2 if (len(hist) >= 2 and _bar_is_active_incomplete_session(hist.index[-1])) else -1
    prev = hist.iloc[idx]
    pivots = calculate_pivot_points(float(prev["High"]), float(prev["Low"]), float(prev["Close"]))
    dt = hist.index[idx]
    date_str = dt.strftime("%Y-%m-%d") if hasattr(dt, "strftime") else str(dt)[:10]
    based_on = {
        "date": date_str,
        "high": round(float(prev["High"]), 2),
        "low": round(float(prev["Low"]), 2),
        "close": round(float(prev["Close"]), 2),
    }
    return pivots, based_on, current_close


def _fmt_date(idx_val: Any) -> str:
    if hasattr(idx_val, "strftime"):
        return idx_val.strftime("%Y-%m-%d")
    return str(idx_val)[:10]


def compute_support_resistance_zones(
    hist: Any,
    *,
    n_levels: int = 3,
    pivots: Optional[dict[str, float]] = None,
    order_blocks: Optional[list[dict[str, Any]]] = None,
    vp_metrics: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Compute ATR-clustered, volume/recency/confluence-scored Support & Resistance zones."""
    highs = np.asarray(hist["High"], dtype=float)
    lows = np.asarray(hist["Low"], dtype=float)
    closes = np.asarray(hist["Close"], dtype=float)
    volumes = (
        np.asarray(hist["Volume"].fillna(0.0), dtype=float)
        if "Volume" in hist.columns
        else np.zeros_like(closes)
    )
    dates = [_fmt_date(idx) for idx in hist.index]
    n = len(closes)
    current_price = float(closes[-1])
    atr14 = max(compute_atr14(highs, lows, closes, period=14), current_price * 0.005)
    cluster_tol = max(0.45 * atr14, current_price * 0.006)
    avg_vol = float(np.mean(volumes[volumes > 0])) if np.any(volumes > 0) else 0.0

    # Collect multi-scale fractal swing highs/lows (structural w=5 + tactical recent w=2)
    raw_candidates: list[tuple[float, str]] = []
    if n >= 11:
        w_struct = min(5, max(2, n // 15))
        for i in range(w_struct, n - w_struct):
            if highs[i] >= float(np.max(highs[i - w_struct : i + w_struct + 1])):
                raw_candidates.append((float(highs[i]), "R"))
            if lows[i] <= float(np.min(lows[i - w_struct : i + w_struct + 1])):
                raw_candidates.append((float(lows[i]), "S"))

    # Tactical recent window up to n-2 so recent swings aren't excluded
    recent_start = max(2, n - 35)
    for i in range(recent_start, max(recent_start, n - 1)):
        lo_i = max(0, i - 2)
        hi_i = min(n, i + 3)
        if highs[i] >= float(np.max(highs[lo_i:hi_i])):
            raw_candidates.append((float(highs[i]), "R"))
        if lows[i] <= float(np.min(lows[lo_i:hi_i])):
            raw_candidates.append((float(lows[i]), "S"))

    # Include period extremes (from closed bars if possible, plus overall max/min)
    raw_candidates.append((float(np.max(highs)), "R"))
    raw_candidates.append((float(np.min(lows)), "S"))

    # Add Volume Profile HVN/POC/VAH/VAL & OB zones as structural candidates
    if vp_metrics:
        for k in ("poc", "vah", "val"):
            v = vp_metrics.get(k)
            if v and math.isfinite(float(v)) and float(v) > 0:
                raw_candidates.append((float(v), "VP"))
    if order_blocks:
        for ob in order_blocks[:4]:
            if not isinstance(ob, dict) or ob.get("invalidated"):
                continue
            mid = ob.get("mid")
            if mid and math.isfinite(float(mid)) and float(mid) > 0:
                raw_candidates.append((float(mid), "OB"))

    # Centroid-based clustering (avoids chained drift)
    sorted_pts = sorted((p, kind) for p, kind in raw_candidates if math.isfinite(p) and p > 0)
    clusters: list[dict[str, Any]] = []
    for p, kind in sorted_pts:
        best_c = None
        best_dist = cluster_tol
        for c in clusters:
            d = abs(p - c["center"])
            if d <= best_dist:
                best_dist = d
                best_c = c
        if best_c is not None:
            best_c["pts"].append(p)
            best_c["kinds"].add(kind)
            best_c["center"] = float(np.mean(best_c["pts"]))
        else:
            clusters.append({"pts": [p], "kinds": {kind}, "center": p})

    # Confluence anchors
    sma50 = float(np.mean(closes[-50:])) if n >= 50 else None
    sma200 = float(np.mean(closes[-200:])) if n >= 200 else None
    confl_tol = max(cluster_tol * 0.9, current_price * 0.008)

    scored_zones: list[dict[str, Any]] = []
    for c in clusters:
        lvl = float(c["center"])
        pts = c["pts"]
        zone_low = round(min(min(pts), lvl - 0.25 * atr14), 2)
        zone_high = round(max(max(pts), lvl + 0.25 * atr14), 2)

        # Evaluate actual price touches across the history with volume & recency weighting
        touches = 0
        weighted_score = 0.0
        vol_confirmed_touches = 0
        last_touch_idx = -1
        prior_res_touches = 0
        prior_sup_touches = 0

        for idx in range(n):
            bh = highs[idx]
            bl = lows[idx]
            bc = closes[idx]
            # Bar interacted with the zone [zone_low - tol*0.3, zone_high + tol*0.3]
            pad = cluster_tol * 0.35
            if bl <= zone_high + pad and bh >= zone_low - pad:
                # Require rejection or test near the zone, not a clean pass-through body
                near_hi = abs(bh - lvl) <= cluster_tol
                near_lo = abs(bl - lvl) <= cluster_tol
                if near_hi or near_lo:
                    touches += 1
                    last_touch_idx = idx
                    age = (n - 1) - idx
                    recency_w = math.exp(-age / 65.0)
                    vol_w = 1.0
                    if avg_vol > 0 and volumes[idx] > 0:
                        vr = volumes[idx] / avg_vol
                        if vr >= 1.4:
                            vol_confirmed_touches += 1
                        vol_w = 1.0 + 0.45 * min(3.0, vr)
                    weighted_score += recency_w * vol_w
                    if bc < lvl and bh >= lvl - cluster_tol:
                        prior_res_touches += 1
                    elif bc > lvl and bl <= lvl + cluster_tol:
                        prior_sup_touches += 1

        if touches == 0:
            touches = len(pts)
            weighted_score = float(len(pts)) * 0.5

        confluences: list[str] = []
        if pivots:
            for pk, pv in pivots.items():
                if pv and abs(lvl - float(pv)) <= confl_tol:
                    confluences.append("PP" if pk == "pivot" else pk.upper())
        if sma50 and abs(lvl - sma50) <= confl_tol:
            confluences.append("50 SMA")
        if sma200 and abs(lvl - sma200) <= confl_tol:
            confluences.append("200 SMA")
        if vp_metrics:
            for vk, vlabel in (("poc", "POC"), ("vah", "VAH"), ("val", "VAL")):
                vv = vp_metrics.get(vk)
                if vv and abs(lvl - float(vv)) <= confl_tol:
                    confluences.append(vlabel)
        if order_blocks:
            for ob in order_blocks:
                if not isinstance(ob, dict) or ob.get("invalidated"):
                    continue
                if float(ob.get("bot") or 0) - confl_tol <= lvl <= float(ob.get("top") or 0) + confl_tol:
                    confluences.append("Bull OB" if ob.get("bull") else "Bear OB")
                    break

        is_resistance = lvl > current_price
        role_flipped = bool(
            (not is_resistance and prior_res_touches >= 1 and current_price > zone_high)
            or (is_resistance and prior_sup_touches >= 1 and current_price < zone_low)
        )
        if role_flipped:
            confluences.append("Role Flip")

        total_score = round(weighted_score + len(confluences) * 0.9 + (0.6 if role_flipped else 0.0), 2)
        dist_pct = round(abs(lvl - current_price) / current_price * 100.0, 2) if current_price > 0 else 0.0

        scored_zones.append({
            "level": round(lvl, 2),
            "zone_low": zone_low,
            "zone_high": zone_high,
            "strength": touches,
            "score": total_score,
            "distance_pct": dist_pct,
            "last_touch_date": dates[last_touch_idx] if last_touch_idx >= 0 else None,
            "volume_confirmed": vol_confirmed_touches > 0,
            "role_flipped": role_flipped,
            "confluence": list(dict.fromkeys(confluences)),
            "side": "resistance" if is_resistance else "support",
        })

    # Filter trivial single-touch noise unless backed by confluence or period extreme, then pick NEAREST first
    period_max = round(float(np.max(highs)), 2)
    period_min = round(float(np.min(lows)), 2)

    def _keep_zone(z: dict[str, Any]) -> bool:
        if z["strength"] >= 2 or z["confluence"] or z["volume_confirmed"]:
            return True
        return abs(z["level"] - period_max) <= cluster_tol or abs(z["level"] - period_min) <= cluster_tol

    res_candidates = [z for z in scored_zones if z["level"] > current_price and _keep_zone(z)]
    sup_candidates = [z for z in scored_zones if z["level"] < current_price and _keep_zone(z)]

    # Fallback if strict filter left fewer than n_levels
    if len(res_candidates) < n_levels:
        res_candidates = [z for z in scored_zones if z["level"] > current_price]
    if len(sup_candidates) < n_levels:
        sup_candidates = [z for z in scored_zones if z["level"] < current_price]

    # Sort nearest-to-CMP first, enforce minimum spacing >= 0.6 * cluster_tol so R1/R2 don't crowd
    res_candidates.sort(key=lambda x: x["level"])
    sup_candidates.sort(key=lambda x: -x["level"])

    def _select_spaced(cands: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
        chosen: list[dict[str, Any]] = []
        min_gap = max(cluster_tol * 0.75, current_price * 0.006)
        for cand in cands:
            if any(abs(cand["level"] - ex["level"]) < min_gap for ex in chosen):
                continue
            chosen.append(cand)
            if len(chosen) >= limit:
                break
        return chosen

    resistances = _select_spaced(res_candidates, n_levels)
    supports = _select_spaced(sup_candidates, n_levels)

    return {
        "current_price": round(current_price, 2),
        "atr_14": round(atr14, 2),
        "zone_width": round(cluster_tol, 2),
        "resistances": resistances,
        "supports": supports,
    }
