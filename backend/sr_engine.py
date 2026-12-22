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
    dates_idx = hist.index
    n = len(closes)
    current_price = float(closes[-1])
    atr14 = max(compute_atr14(highs, lows, closes, period=14), current_price * 0.005)
    cluster_tol = max(0.45 * atr14, current_price * 0.006)
    avg_vol = float(np.mean(volumes[volumes > 0])) if np.any(volumes > 0) else 0.0

    # Precompute 20-bar forward max once (O(N) in C instead of O(clusters * N) in Python)
    if n > 0:
        pad_h = np.concatenate([highs, np.full(20, -np.inf)])
        fwd_max_20 = np.lib.stride_tricks.sliding_window_view(pad_h, 21).max(axis=1)
    else:
        fwd_max_20 = highs

    # Collect multi-scale fractal swing highs/lows (structural w=5 + tactical recent w=2)
    raw_candidates: list[tuple[float, str]] = []
    if n >= 11:
        w_struct = min(5, max(2, n // 15))
        win = 2 * w_struct + 1
        if n >= win:
            center_h = highs[w_struct : n - w_struct]
            center_l = lows[w_struct : n - w_struct]
            max_w = np.lib.stride_tricks.sliding_window_view(highs, win).max(axis=1)
            min_w = np.lib.stride_tricks.sliding_window_view(lows, win).min(axis=1)
            for v in center_h[center_h >= max_w]:
                raw_candidates.append((float(v), "R_STRUCT"))
            for v in center_l[center_l <= min_w]:
                raw_candidates.append((float(v), "S_STRUCT"))

    # Tactical recent window up to n-2 so recent swings aren't excluded
    recent_start = max(2, n - 35)
    for i in range(recent_start, max(recent_start, n - 1)):
        lo_i = max(0, i - 2)
        hi_i = min(n, i + 3)
        if highs[i] >= float(np.max(highs[lo_i:hi_i])):
            raw_candidates.append((float(highs[i]), "R_TACTICAL"))
        if lows[i] <= float(np.min(lows[lo_i:hi_i])):
            raw_candidates.append((float(lows[i]), "S_TACTICAL"))

    # Include period extremes (from closed bars if possible, plus overall max/min)
    raw_candidates.append((float(np.max(highs)), "R_EXTREME"))
    raw_candidates.append((float(np.min(lows)), "S_EXTREME"))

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
    period_max = round(float(np.max(highs)), 2)
    period_min = round(float(np.min(lows)), 2)
    period_span = max(period_max - period_min, 1e-9)

    scored_zones: list[dict[str, Any]] = []
    for c in clusters:
        lvl = float(c["center"])
        pts = c["pts"]
        zone_low = round(min(min(pts), lvl - 0.25 * atr14), 2)
        zone_high = round(max(max(pts), lvl + 0.25 * atr14), 2)

        # Evaluate actual price touches across the history with volume & recency weighting (vectorized)
        pad = cluster_tol * 0.35
        hit_mask = (
            (lows <= zone_high + pad)
            & (highs >= zone_low - pad)
            & ((np.abs(highs - lvl) <= cluster_tol) | (np.abs(lows - lvl) <= cluster_tol))
        )
        hit_idxs = np.flatnonzero(hit_mask)
        if hit_idxs.size > 0:
            touches = int(hit_idxs.size)
            last_touch_idx = int(hit_idxs[-1])
            ages = (n - 1) - hit_idxs
            recency_w = np.exp(-ages / 65.0)
            if avg_vol > 0:
                h_vols = volumes[hit_idxs]
                vr = h_vols / avg_vol
                vol_confirmed_touches = int(np.sum((h_vols > 0) & (vr >= 1.4)))
                vol_w = np.where(h_vols > 0, 1.0 + 0.45 * np.minimum(3.0, vr), 1.0)
            else:
                vol_confirmed_touches = 0
                vol_w = np.ones_like(recency_w)
            weighted_score = float(np.sum(recency_w * vol_w))
            max_bounce_pct = max(0.0, float((np.max(fwd_max_20[hit_idxs]) - lvl) / lvl * 100.0)) if lvl > 0 else 0.0
            prior_res_touches = int(np.sum((closes[hit_idxs] < lvl) & (highs[hit_idxs] >= lvl - cluster_tol)))
            prior_sup_touches = int(np.sum((closes[hit_idxs] > lvl) & (lows[hit_idxs] <= lvl + cluster_tol)))
        else:
            touches = len(pts)
            weighted_score = float(len(pts)) * 0.5
            vol_confirmed_touches = 0
            last_touch_idx = -1
            prior_res_touches = 0
            prior_sup_touches = 0
            max_bounce_pct = 0.0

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
        range_position_pct = round(max(0.0, min(100.0, (lvl - period_min) / period_span * 100.0)), 1)
        has_structural_swing = bool(
            ("S_STRUCT" in c["kinds"]) or ("S_EXTREME" in c["kinds"]) or ("OB" in c["kinds"])
        )
        min_bounce_req = max(3.0, (2.0 * atr14 / lvl * 100.0) if lvl > 0 else 3.0)
        is_sideways_noise = (not has_structural_swing) or (max_bounce_pct < min_bounce_req)
        is_bottom_floor = bool(
            (not is_resistance)
            and (range_position_pct <= 30.0)
            and (not is_sideways_noise)
            and (touches >= 1)
        )

        scored_zones.append({
            "level": round(lvl, 2),
            "zone_low": zone_low,
            "zone_high": zone_high,
            "strength": touches,
            "score": total_score,
            "distance_pct": dist_pct,
            "last_touch_date": _fmt_date(dates_idx[last_touch_idx]) if last_touch_idx >= 0 else None,
            "volume_confirmed": vol_confirmed_touches > 0,
            "role_flipped": role_flipped,
            "confluence": list(dict.fromkeys(confluences)),
            "side": "resistance" if is_resistance else "support",
            "range_position_pct": range_position_pct,
            "max_bounce_pct": round(max_bounce_pct, 2),
            "is_sideways_noise": is_sideways_noise,
            "is_bottom_floor": is_bottom_floor,
        })

    # Filter trivial single-touch noise unless backed by confluence or period extreme, then pick NEAREST first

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
    bottom_candidates = [z for z in scored_zones if z["is_bottom_floor"]]
    bottom_candidates.sort(key=lambda x: -x["level"])
    bottom_supports = _select_spaced(bottom_candidates, n_levels)

    return {
        "current_price": round(current_price, 2),
        "atr_14": round(atr14, 2),
        "zone_width": round(cluster_tol, 2),
        "period_low": period_min,
        "period_high": period_max,
        "resistances": resistances,
        "supports": supports,
        "bottom_supports": bottom_supports,
    }


def evaluate_bottom_support_setup(
    hist_full: Any,
    *,
    sr_full: Optional[dict[str, Any]] = None,
    price: float,
    atr14: float,
    rsi14: Optional[float] = None,
    rr_ratio: float = 0.0,
    vol_ratio: float = 1.0,
    best_bull_ob: Optional[dict[str, Any]] = None,
    pivots: Optional[dict[str, float]] = None,
    order_blocks: Optional[list[dict[str, Any]]] = None,
    vp_metrics: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Identify true multi-month bottom support floors, rejecting mid-range shelves & sideways noise."""
    highs_f = np.asarray(hist_full["High"], dtype=float)
    lows_f = np.asarray(hist_full["Low"], dtype=float)
    low_1y = float(np.min(lows_f))
    high_1y = float(np.max(highs_f))
    span_1y = max(high_1y - low_1y, 1e-9)
    total_span_pct = round((high_1y - low_1y) / low_1y * 100.0, 2) if low_1y > 0 else 0.0
    range_pos_1y_pct = round(max(0.0, min(100.0, (price - low_1y) / span_1y * 100.0)), 1)
    dist_1y_low_pct = round((price - low_1y) / price * 100.0, 2) if price > 0 else 0.0
    drawdown_1y_high_pct = round((high_1y - price) / high_1y * 100.0, 2) if high_1y > 0 else 0.0

    full_sr = sr_full or compute_support_resistance_zones(
        hist_full,
        n_levels=3,
        pivots=pivots,
        order_blocks=order_blocks,
        vp_metrics=vp_metrics,
    )
    bottom_candidates = list(full_sr.get("bottom_supports") or [])
    # Fallback to bottom-quartile support zone if strict spacing pruned one
    if not bottom_candidates:
        bottom_candidates = [
            z for z in (full_sr.get("supports") or [])
            if z.get("is_bottom_floor") or (float(z.get("range_position_pct", 100.0)) <= 30.0 and not z.get("is_sideways_noise"))
        ]

    # Pick the highest-scoring / nearest structural floor strictly in the bottom 30% of 1Y range
    bottom_floor = bottom_candidates[0] if bottom_candidates else None
    floor_lvl = float(bottom_floor["level"]) if bottom_floor else None
    dist_bottom_pct = round((price - floor_lvl) / price * 100.0, 2) if (floor_lvl and price > 0) else None
    floor_range_pos_pct = float(bottom_floor["range_position_pct"]) if bottom_floor else None

    is_sideways_flat = total_span_pct < 10.0 or drawdown_1y_high_pct < 8.0
    in_bottom_zone = range_pos_1y_pct <= 35.0
    floor_held = dist_bottom_pct is not None and dist_bottom_pct >= -0.5

    is_bottom_support = bool(
        (not is_sideways_flat)
        and in_bottom_zone
        and bottom_floor is not None
        and floor_held
        and dist_bottom_pct is not None
        and dist_bottom_pct <= 3.5
        and (floor_range_pos_pct is not None and floor_range_pos_pct <= 30.0)
    )

    exclusion_reason: Optional[str] = None
    if is_bottom_support:
        bottom_grade = "TRUE_BOTTOM"
    elif is_sideways_flat:
        bottom_grade = "SIDEWAYS"
        exclusion_reason = f"Sideways / narrow range ({total_span_pct:.1f}% 1Y band, {drawdown_1y_high_pct:.1f}% off high)"
    elif not in_bottom_zone:
        bottom_grade = "MID_RANGE"
        exclusion_reason = f"Mid/upper range ({range_pos_1y_pct:.0f}% of 1Y range) — not at the bottom"
    elif bottom_floor is None:
        bottom_grade = "SIDEWAYS"
        exclusion_reason = "No structural bottom support with real bounce history (sideways noise)"
    elif not floor_held:
        bottom_grade = "BROKEN_SUPPORT"
        exclusion_reason = f"Below bottom support ₹{floor_lvl:,.2f} — wait for reclaim"
    elif dist_bottom_pct is not None and dist_bottom_pct <= 6.0:
        bottom_grade = "NEAR_BOTTOM"
        exclusion_reason = f"{dist_bottom_pct:.1f}% above bottom floor ₹{floor_lvl:,.2f} — approaching buy zone"
    else:
        bottom_grade = "MID_RANGE"
        exclusion_reason = f"{dist_bottom_pct:.1f}% above bottom floor ₹{floor_lvl:,.2f} — extended"

    # Dedicated Bottom-Buy Score (0-100): rewards tight floor proximity + bottom-quartile location + strong bounce history
    b_score = 0.0
    if not is_sideways_flat and bottom_floor is not None and dist_bottom_pct is not None and floor_held:
        if dist_bottom_pct <= 1.2:
            b_score += 35.0
        elif dist_bottom_pct <= 2.5:
            b_score += 29.0
        elif dist_bottom_pct <= 3.5:
            b_score += 22.0
        elif dist_bottom_pct <= 6.0:
            b_score += 12.0

        # Location in 1Y range (0% = exact 1Y bottom gets full 20 pts)
        if range_pos_1y_pct <= 12.0:
            b_score += 20.0
        elif range_pos_1y_pct <= 22.0:
            b_score += 15.0
        elif range_pos_1y_pct <= 35.0:
            b_score += 9.0

        # Floor quality (touches, prior bounce strength, Bull OB, volume)
        touches = int(bottom_floor.get("strength") or 1)
        b_score += min(10.0, touches * 2.5)
        bounce_hist = float(bottom_floor.get("max_bounce_pct") or 0.0)
        if bounce_hist >= 8.0:
            b_score += 7.0
        elif bounce_hist >= 4.0:
            b_score += 4.0
        if best_bull_ob and not best_bull_ob.get("invalidated") and float(best_bull_ob.get("dist_pct") or 99.0) <= 3.0:
            b_score += 5.0
        if vol_ratio >= 1.25:
            b_score += 3.0

        # RSI bounce zone + R:R
        if rsi14 is not None:
            if 24.0 <= rsi14 <= 42.0:
                b_score += 10.0
            elif 42.0 < rsi14 <= 52.0:
                b_score += 5.0
            elif rsi14 < 24.0:
                b_score += 6.0
        if rr_ratio >= 2.0:
            b_score += 10.0
        elif rr_ratio >= 1.4:
            b_score += 6.0

    bottom_score = round(max(0.0, min(100.0, b_score)), 1)

    return {
        "is_bottom_support": is_bottom_support,
        "bottom_grade": bottom_grade,
        "bottom_score": bottom_score,
        "bottom_support": round(floor_lvl, 2) if floor_lvl is not None else None,
        "bottom_zone": bottom_floor,
        "dist_bottom_pct": dist_bottom_pct,
        "range_pos_1y_pct": range_pos_1y_pct,
        "dist_1y_low_pct": dist_1y_low_pct,
        "drawdown_1y_high_pct": drawdown_1y_high_pct,
        "low_1y": round(low_1y, 2),
        "high_1y": round(high_1y, 2),
        "is_sideways_or_midrange": bottom_grade in ("SIDEWAYS", "MID_RANGE"),
        "bottom_exclusion_reason": exclusion_reason,
    }
