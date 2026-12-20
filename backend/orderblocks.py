"""Order Block Zone Detector, OB Quality Scorer, and Flow Confluence Engine.

Pure Python/NumPy port of `tredye-noti`'s closed-candle Order Block rules (`OB_RULES`),
OB-anchored stop-loss calibration (far edge ± 0.5 × ATR), Volume-at-Price Point of Control (POC),
VWAP, and 5-Check Order-Flow Confluence (`VWAP`, `POC`, `Buy%`, `CVD`, `Book Imbalance`)
with P90 universe normalization — adapted for AquaPro's 1D / 4H / 2H swings and DhanHQ v2 feeds.
"""

from __future__ import annotations

import math
from typing import Any, Iterable, Optional, Sequence

import numpy as np

OB_RULES: dict[str, Any] = {
    "impulse_mult": 1.8,
    "atr_lookback": 14,
    "max_dist_pct_intraday": 2.5,
    "max_dist_pct_daily": 5.5,
    "max_zone_atr": 2.5,
    "ideal_zone_atr": (0.5, 1.5),
    "aging_bars": 30,
    "stale_bars": 60,
    "strong_impulse": 5.0,
    "extreme_impulse": 8.0,
    "stop_atr": 0.5,
    "late_minute_ist": 14 * 60 + 30,
}

NEUTRAL_BANDS: dict[str, float] = {
    "price_pct": 0.03,
    "buy_pct": 1.0,
    "imb_pct": 2.0,
    "cvd_vol_frac": 0.001,
}


def _ist_minute_from_ts(ts: Any) -> Optional[int]:
    if ts is None:
        return None
    try:
        if hasattr(ts, "tzinfo") and getattr(ts, "tzinfo", None) is not None and hasattr(ts, "astimezone"):
            from tradingagents.utils.market_calendar import IST
            ts_ist = ts.astimezone(IST)
            return int(ts_ist.hour) * 60 + int(ts_ist.minute)
        if hasattr(ts, "hour") and hasattr(ts, "minute"):
            return int(ts.hour) * 60 + int(ts.minute)
        s = str(ts)
        if " " in s and ":" in s:
            hhmm = s.split(" ")[1][:5]
            hh, mm = hhmm.split(":")
            return int(hh) * 60 + int(mm)
        if "T" in s and ":" in s:
            hhmm = s.split("T")[1][:5]
            hh, mm = hhmm.split(":")
            return int(hh) * 60 + int(mm)
    except Exception:
        return None
    return None


def _fmt_ts(ts: Any) -> Optional[str]:
    if ts is None:
        return None
    try:
        if hasattr(ts, "strftime"):
            return ts.strftime("%Y-%m-%d %H:%M") if (ts.hour or ts.minute) else ts.strftime("%Y-%m-%d")
        return str(ts)[:16]
    except Exception:
        return str(ts)


def detect_order_blocks(
    opens: Sequence[float] | np.ndarray,
    highs: Sequence[float] | np.ndarray,
    lows: Sequence[float] | np.ndarray,
    closes: Sequence[float] | np.ndarray,
    volumes: Sequence[float] | np.ndarray | None = None,
    timestamps: Sequence[Any] | None = None,
    max_blocks: int = 6,
    atr_lookback: int = 14,
) -> list[dict[str, Any]]:
    """Detect closed-candle Bullish/Bearish Order Blocks without look-ahead bias."""
    o_arr = np.asarray(opens, dtype=float)
    h_arr = np.asarray(highs, dtype=float)
    l_arr = np.asarray(lows, dtype=float)
    c_arr = np.asarray(closes, dtype=float)
    n = len(c_arr)
    if n < 8 or len(o_arr) != n or len(h_arr) != n or len(l_arr) != n:
        return []
    v_arr = np.asarray(volumes, dtype=float) if volumes is not None and len(volumes) == n else np.zeros(n, dtype=float)

    ranges = np.maximum(0.0, h_arr - l_arr)
    ranges = np.where(np.isfinite(ranges), ranges, 0.0)
    prefix = np.concatenate(([0.0], np.cumsum(ranges)))
    v_finite = np.where(np.isfinite(v_arr), v_arr, 0.0)
    vol_prefix = np.concatenate(([0.0], np.cumsum(v_finite)))

    # O(1) suffix extrema for exact vectorized mitigation & invalidation checks
    l_clean = np.where(np.isfinite(l_arr), l_arr, np.inf)
    h_clean = np.where(np.isfinite(h_arr), h_arr, -np.inf)
    c_clean_lo = np.where(np.isfinite(c_arr), c_arr, np.inf)
    c_clean_hi = np.where(np.isfinite(c_arr), c_arr, -np.inf)
    suf_min_l = np.minimum.accumulate(l_clean[::-1])[::-1]
    suf_max_h = np.maximum.accumulate(h_clean[::-1])[::-1]
    suf_min_c = np.minimum.accumulate(c_clean_lo[::-1])[::-1]
    suf_max_c = np.maximum.accumulate(c_clean_hi[::-1])[::-1]

    o_list = o_arr.tolist()
    h_list = h_arr.tolist()
    l_list = l_arr.tolist()
    c_list = c_arr.tolist()
    pref_list = prefix.tolist()
    vpref_list = vol_prefix.tolist()
    s_min_l = suf_min_l.tolist()
    s_max_h = suf_max_h.tolist()
    s_min_c = suf_min_c.tolist()
    s_max_c = suf_max_c.tolist()

    impulse_mult = float(OB_RULES["impulse_mult"])
    candidates: list[dict[str, Any]] = []
    lb = max(1, atr_lookback)

    for l_idx in range(3, n - 1):
        ro, rh, rl, rc = o_list[l_idx], h_list[l_idx], l_list[l_idx], c_list[l_idx]
        if not (math.isfinite(ro) and math.isfinite(rh) and math.isfinite(rl) and math.isfinite(rc)):
            continue
        start_atr = max(0, l_idx - lb)
        cnt_atr = l_idx - start_atr
        avg_range = (pref_list[l_idx] - pref_list[start_atr]) / cnt_atr if cnt_atr > 0 else 0.0
        if not (avg_range > 0 and math.isfinite(avg_range)):
            avg_range = max(1e-6, abs(rc) * 0.0005)

        prev_start = max(0, l_idx - 6)
        prev_hi = max((x for x in h_list[prev_start : l_idx + 1] if math.isfinite(x)), default=rh)
        prev_lo = min((x for x in l_list[prev_start : l_idx + 1] if math.isfinite(x)), default=rl)
        next_end = min(n, l_idx + 4)
        if next_end <= l_idx + 1:
            continue

        next_slice = c_list[l_idx + 1 : next_end]
        if not any(math.isfinite(x) for x in next_slice):
            continue

        if rc < ro:
            # Bullish OB candidate (down candle followed by upward break of structure)
            bull = True
            extreme_close = max(x for x in next_slice if math.isfinite(x))
            broke_structure = extreme_close > prev_hi
            move = extreme_close - rl
        elif rc > ro:
            # Bearish OB candidate (up candle followed by downward break of structure)
            bull = False
            extreme_close = min(x for x in next_slice if math.isfinite(x))
            broke_structure = extreme_close < prev_lo
            move = rh - extreme_close
        else:
            continue

        if not broke_structure or move < impulse_mult * avg_range:
            continue

        rel_idx = 0
        for r_i, val in enumerate(next_slice):
            if val == extreme_close:
                rel_idx = r_i
                break
        break_idx = l_idx + 1 + rel_idx
        top = rh
        bot = rl

        post_start = break_idx + 1
        if post_start < n:
            if bull:
                mit = s_min_l[post_start] <= top
                invalidated = s_min_c[post_start] < bot
            else:
                mit = s_max_h[post_start] >= bot
                invalidated = s_max_c[post_start] > top
        else:
            mit = False
            invalidated = False

        vol = vpref_list[break_idx + 1] - vpref_list[l_idx]
        candidates.append(
            {
                "bull": bull,
                "side": "BULL" if bull else "BEAR",
                "action": "BUY" if bull else "SELL",
                "ob_idx": l_idx,
                "break_idx": break_idx,
                "date_str": None,
                "top": round(top, 2),
                "bot": round(bot, 2),
                "mid": round((top + bot) / 2.0, 2),
                "vol": round(vol, 0),
                "str": round(move / avg_range, 2),
                "mit": mit,
                "invalidated": invalidated,
            }
        )

    # Sort: valid (non-invalidated) and unmitigated first, then highest impulse strength
    candidates.sort(key=lambda x: (1 if x["invalidated"] else 0, 1 if x["mit"] else 0, -x["str"]))

    selected: list[dict[str, Any]] = []
    ts_len = len(timestamps) if timestamps is not None else 0
    for ob in candidates:
        overlaps = any(
            ex["bull"] == ob["bull"] and ob["bot"] <= ex["top"] and ob["top"] >= ex["bot"]
            for ex in selected
        )
        if not overlaps:
            if timestamps is not None and ob["ob_idx"] < ts_len:
                ob["date_str"] = _fmt_ts(timestamps[ob["ob_idx"]])
            selected.append(ob)
            if len(selected) >= max_blocks:
                break
    return selected


def compute_ob_distance_pct(ltp: float, ob: dict[str, Any]) -> Optional[float]:
    if not ltp or ltp <= 0 or not ob:
        return None
    bot = float(ob["bot"])
    top = float(ob["top"])
    if bot <= ltp <= top:
        return 0.0
    if ltp > top:
        return round((ltp - top) / ltp * 100.0, 3)
    return round((bot - ltp) / ltp * 100.0, 3)


def score_ob_quality(
    ob: dict[str, Any],
    atr: float,
    age_bars: int,
    ltp: float,
    vwap: Optional[float] = None,
    bar_minute_ist: Optional[int] = None,
    is_intraday: bool = False,
) -> tuple[int, list[str], Optional[float]]:
    """Score Order Block quality (0-100) using empirical backtest rules (`OB_RULES`)."""
    q = 100
    notes: list[str] = []
    zone_atr = ((float(ob["top"]) - float(ob["bot"])) / atr) if atr and atr > 0 else None
    ideal_lo, ideal_hi = OB_RULES["ideal_zone_atr"]

    if zone_atr is not None:
        if zone_atr < ideal_lo:
            q -= 10
            notes.append("thin zone")
        elif zone_atr >= ideal_hi:
            q -= 10
            notes.append("wide zone")

    if age_bars >= OB_RULES["stale_bars"]:
        q -= 25
        notes.append("stale")
    elif age_bars >= OB_RULES["aging_bars"]:
        q -= 10
        notes.append("aging")

    ob_str = float(ob.get("str") or 0.0)
    if ob_str >= OB_RULES["extreme_impulse"]:
        q -= 35
        notes.append("extreme impulse")
    elif ob_str >= OB_RULES["strong_impulse"]:
        q -= 20
        notes.append("strong impulse")

    if vwap is not None and vwap > 0 and ltp > 0:
        with_vwap = ltp > vwap if ob["bull"] else ltp < vwap
        if not with_vwap:
            q -= 15
            notes.append("against VWAP")

    if is_intraday and bar_minute_ist is not None and bar_minute_ist >= OB_RULES["late_minute_ist"]:
        q -= 15
        notes.append("after 14:30")

    return max(0, q), notes, (round(zone_atr, 2) if zone_atr is not None else None)


def locate_actionable_order_block(
    opens: Sequence[float] | np.ndarray,
    highs: Sequence[float] | np.ndarray,
    lows: Sequence[float] | np.ndarray,
    closes: Sequence[float] | np.ndarray,
    volumes: Sequence[float] | np.ndarray | None = None,
    direction: Optional[int] = None,
    timestamps: Sequence[Any] | None = None,
    atr14: Optional[float] = None,
    vwap: Optional[float] = None,
    max_dist_pct: Optional[float] = None,
    is_intraday: bool = False,
) -> dict[str, Any]:
    """Identify the best actionable Bull/Bear Order Block and OB-anchored SL (far edge ± 0.5×ATR)."""
    c_arr = np.asarray(closes, dtype=float)
    h_arr = np.asarray(highs, dtype=float)
    l_arr = np.asarray(lows, dtype=float)
    n = len(c_arr)
    if n < 8:
        return {"primary": None, "best_bull": None, "best_bear": None, "zones": []}

    ltp = float(c_arr[-1])
    if not math.isfinite(ltp) or ltp <= 0:
        return {"primary": None, "best_bull": None, "best_bear": None, "zones": []}

    lookback = int(OB_RULES["atr_lookback"])
    if atr14 is None or not math.isfinite(atr14) or atr14 <= 0:
        tail_r = np.maximum(0.0, h_arr[-lookback:] - l_arr[-lookback:])
        atr_val = float(np.nanmean(tail_r)) if len(tail_r) else ltp * 0.015
        if not math.isfinite(atr_val) or atr_val <= 0:
            atr_val = ltp * 0.015
    else:
        atr_val = float(atr14)

    eff_max_dist = (
        float(max_dist_pct)
        if max_dist_pct is not None
        else float(OB_RULES["max_dist_pct_intraday"] if is_intraday else OB_RULES["max_dist_pct_daily"])
    )
    bar_min_ist = _ist_minute_from_ts(timestamps[-1]) if timestamps is not None and len(timestamps) > 0 else None

    raw_obs = detect_order_blocks(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        timestamps=timestamps,
        max_blocks=8,
        atr_lookback=lookback,
    )

    enriched: list[dict[str, Any]] = []
    for ob in raw_obs:
        dist_pct = compute_ob_distance_pct(ltp, ob)
        in_zone = float(ob["bot"]) <= ltp <= float(ob["top"])
        on_valid_side = (ltp >= float(ob["bot"])) if ob["bull"] else (ltp <= float(ob["top"]))

        if in_zone and not ob["invalidated"]:
            status = "IN_ZONE"
        elif not ob["mit"]:
            status = "UNTESTED"
        elif ob["mit"] and not ob["invalidated"] and on_valid_side:
            status = "RETESTED_HELD"
        else:
            status = "MITIGATED"

        age_bars = max(0, (n - 1) - int(ob["break_idx"]))
        quality, q_notes, zone_atr = score_ob_quality(
            ob,
            atr=atr_val,
            age_bars=age_bars,
            ltp=ltp,
            vwap=vwap,
            bar_minute_ist=bar_min_ist,
            is_intraday=is_intraday,
        )
        zone_width = max(float(ob["top"]) - float(ob["bot"]), ltp * 0.0015)
        pad = atr_val * float(OB_RULES["stop_atr"]) if atr_val > 0 else zone_width * 0.25
        ob_sl = round((float(ob["bot"]) - pad) if ob["bull"] else (float(ob["top"]) + pad), 2)

        enriched.append(
            {
                **ob,
                "dist_pct": dist_pct,
                "in_zone": in_zone,
                "on_valid_side": on_valid_side,
                "status": status,
                "age_bars": age_bars,
                "zone_atr": zone_atr,
                "quality": quality,
                "quality_notes": q_notes,
                "ob_sl": ob_sl,
            }
        )

    status_rank = {"IN_ZONE": 0, "UNTESTED": 1, "RETESTED_HELD": 2, "MITIGATED": 3}

    def _pick_best(is_bull: bool) -> Optional[dict[str, Any]]:
        valid = [
            ob
            for ob in enriched
            if ob["bull"] == is_bull
            and ob["on_valid_side"]
            and not ob["invalidated"]
            and ob["status"] != "MITIGATED"
            and (ob["dist_pct"] is None or ob["dist_pct"] <= eff_max_dist)
            and (ob["zone_atr"] is None or ob["zone_atr"] < OB_RULES["max_zone_atr"])
        ]
        if not valid:
            return None
        valid.sort(
            key=lambda ob: (
                status_rank.get(ob["status"], 3),
                -int(ob["quality"]),
                ob["dist_pct"] if ob["dist_pct"] is not None else 999.0,
            )
        )
        return valid[0]

    best_bull = _pick_best(True)
    best_bear = _pick_best(False)

    if direction == 1:
        primary = best_bull
    elif direction == -1:
        primary = best_bear
    else:
        cands = [x for x in (best_bull, best_bear) if x is not None]
        if cands:
            cands.sort(
                key=lambda ob: (
                    status_rank.get(ob["status"], 3),
                    -int(ob["quality"]),
                    ob["dist_pct"] if ob["dist_pct"] is not None else 999.0,
                )
            )
            primary = cands[0]
        else:
            active_any = [
                ob for ob in enriched
                if not ob["invalidated"] and ob["status"] != "MITIGATED" and ob["on_valid_side"]
            ]
            primary = active_any[0] if active_any else None

    zones_for_chart = [
        {
            "side": z["side"],
            "bull": z["bull"],
            "bot": z["bot"],
            "top": z["top"],
            "mid": z["mid"],
            "status": z["status"],
            "quality": z["quality"],
            "quality_notes": z["quality_notes"],
            "dist_pct": z["dist_pct"],
            "age_bars": z["age_bars"],
            "ob_sl": z["ob_sl"],
            "date_str": z["date_str"],
            "str": z["str"],
        }
        for z in sorted(
            [ob for ob in enriched if not ob["invalidated"] and ob["status"] != "MITIGATED"],
            key=lambda ob: (status_rank.get(ob["status"], 3), -int(ob["quality"])),
        )[:4]
    ]

    return {
        "primary": (
            {
                "side": primary["side"],
                "bull": primary["bull"],
                "bot": primary["bot"],
                "top": primary["top"],
                "mid": primary["mid"],
                "status": primary["status"],
                "quality": primary["quality"],
                "quality_notes": primary["quality_notes"],
                "dist_pct": primary["dist_pct"],
                "age_bars": primary["age_bars"],
                "ob_sl": primary["ob_sl"],
                "date_str": primary["date_str"],
                "str": primary["str"],
            }
            if primary
            else None
        ),
        "best_bull": best_bull,
        "best_bear": best_bear,
        "zones": zones_for_chart,
    }


# ---------------------------------------------------------------------------
# Volume Profile (POC + VWAP) & 5-Check Flow Confluence Engine
# ---------------------------------------------------------------------------

def compute_volume_profile_metrics(
    opens: Sequence[float] | np.ndarray,
    highs: Sequence[float] | np.ndarray,
    lows: Sequence[float] | np.ndarray,
    closes: Sequence[float] | np.ndarray,
    volumes: Sequence[float] | np.ndarray,
    lookback_bars: int = 24,
    num_bins: int = 24,
) -> dict[str, Optional[float]]:
    """Compute VWAP, Point of Control (POC), Buy%, and signed-volume CVD proxy from OHLCV bars."""
    n = len(closes)
    if n == 0:
        return {"vwap": None, "poc": None, "buy_pct": None, "cvd": None, "volume": None}

    sl = slice(max(0, n - max(1, lookback_bars)), n)
    o = np.asarray(opens[sl], dtype=float)
    h = np.asarray(highs[sl], dtype=float)
    l = np.asarray(lows[sl], dtype=float)
    c = np.asarray(closes[sl], dtype=float)
    v = np.asarray(volumes[sl], dtype=float)

    valid = np.isfinite(c) & (c > 0) & np.isfinite(v) & (v >= 0)
    if not np.any(valid):
        return {"vwap": None, "poc": None, "buy_pct": None, "cvd": None, "volume": None}

    o, h, l, c, v = o[valid], h[valid], l[valid], c[valid], v[valid]
    total_vol = float(np.sum(v))
    if total_vol <= 0:
        return {"vwap": round(float(c[-1]), 2), "poc": round(float(c[-1]), 2), "buy_pct": 50.0, "cvd": 0.0, "volume": 0.0}

    typical = np.where(np.isfinite(h) & np.isfinite(l), (h + l + c) / 3.0, c)
    vwap = float(np.sum(typical * v) / total_vol)

    # Volume-at-price histogram -> Point of Control (POC)
    lo_min = float(np.nanmin(np.where(np.isfinite(l), l, c)))
    hi_max = float(np.nanmax(np.where(np.isfinite(h), h, c)))
    if hi_max <= lo_min:
        poc = float(c[-1])
    else:
        bins = max(8, min(num_bins, 40))
        edges = np.linspace(lo_min, hi_max, bins + 1)
        hist_vol = np.zeros(bins, dtype=float)
        for bh, bl, bc, bv in zip(h, l, c, v):
            if bv <= 0:
                continue
            b_lo = bl if math.isfinite(bl) else bc
            b_hi = bh if math.isfinite(bh) else bc
            # Spread bar volume evenly across buckets touched by [b_lo, b_hi]
            idx_start = max(0, min(bins - 1, int((b_lo - lo_min) / (hi_max - lo_min) * bins)))
            idx_end = max(idx_start, min(bins - 1, int((b_hi - lo_min) / (hi_max - lo_min) * bins)))
            share = bv / (idx_end - idx_start + 1)
            hist_vol[idx_start : idx_end + 1] += share
        poc_idx = int(np.argmax(hist_vol))
        poc = float((edges[poc_idx] + edges[poc_idx + 1]) / 2.0)

    # Estimate aggressive buy vs sell volume from bar close location within [low, high] + close vs open
    buy_vol = 0.0
    sell_vol = 0.0
    for bo, bh, bl, bc, bv in zip(o, h, l, c, v):
        if bv <= 0:
            continue
        rng = bh - bl
        if math.isfinite(rng) and rng > 1e-6:
            buy_frac = max(0.0, min(1.0, (bc - bl) / rng))
        else:
            buy_frac = 0.75 if bc > bo else (0.25 if bc < bo else 0.5)
        buy_vol += bv * buy_frac
        sell_vol += bv * (1.0 - buy_frac)

    buy_pct = round(buy_vol / total_vol * 100.0, 1)
    cvd = round(buy_vol - sell_vol, 0)
    return {
        "vwap": round(vwap, 2),
        "poc": round(poc, 2),
        "buy_pct": buy_pct,
        "cvd": cvd,
        "volume": round(total_vol, 0),
    }


def _classify_signed(value: Optional[float], band: float = 0.0) -> Optional[int]:
    if value is None or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        return None
    val = float(value)
    if abs(val) <= band:
        return 0
    return 1 if val > 0 else -1


def evaluate_flow_confluence(
    ltp: Optional[float],
    vwap: Optional[float] = None,
    poc: Optional[float] = None,
    buy_pct: Optional[float] = None,
    cvd: Optional[float] = None,
    volume: Optional[float] = None,
    book_imbalance_pct: Optional[float] = None,
) -> dict[str, Any]:
    """Evaluate Tredye's 5-check Order-Flow Confluence with neutral bands."""
    checks: list[dict[str, Any]] = []

    def _pct_from(level: Optional[float]) -> Optional[float]:
        if ltp is None or level is None or ltp <= 0 or level <= 0:
            return None
        return (float(ltp) - float(level)) / float(level) * 100.0

    vwap_dir = _classify_signed(_pct_from(vwap), NEUTRAL_BANDS["price_pct"])
    if vwap_dir is not None:
        checks.append({"key": "vwap", "label": "LTP > VWAP", "dir": vwap_dir})

    poc_dir = _classify_signed(_pct_from(poc), NEUTRAL_BANDS["price_pct"])
    if poc_dir is not None:
        checks.append({"key": "poc", "label": "LTP > POC", "dir": poc_dir})

    buy_edge = (float(buy_pct) - 50.0) if (buy_pct is not None and math.isfinite(float(buy_pct))) else None
    buy_dir = _classify_signed(buy_edge, NEUTRAL_BANDS["buy_pct"])
    if buy_dir is not None:
        checks.append({"key": "buy_pct", "label": "Buy% > 50", "dir": buy_dir})

    cvd_band = (float(volume) * NEUTRAL_BANDS["cvd_vol_frac"]) if (volume is not None and float(volume) > 0) else 0.0
    cvd_dir = _classify_signed(cvd, cvd_band)
    if cvd_dir is not None:
        checks.append({"key": "cvd", "label": "CVD > 0", "dir": cvd_dir})

    imb_dir = _classify_signed(book_imbalance_pct, NEUTRAL_BANDS["imb_pct"])
    if imb_dir is not None:
        checks.append({"key": "imb", "label": "Book Imb > 0", "dir": imb_dir})

    bull = sum(1 for c in checks if c["dir"] > 0)
    bear = sum(1 for c in checks if c["dir"] < 0)
    neutral = len(checks) - bull - bear
    n_checks = len(checks)
    score = bull - bear
    side = "BULL" if score > 0 else ("BEAR" if score < 0 else "FLAT")
    agree = bull if side == "BULL" else (bear if side == "BEAR" else max(bull, bear))

    rupee_flow_cr = round((float(cvd) * float(ltp)) / 1e7, 2) if (cvd is not None and ltp is not None) else 0.0
    label = f"{agree}/{n_checks} {side}" if n_checks > 0 else "NO FLOW"

    return {
        "side": side,
        "agree": agree,
        "total_checks": n_checks,
        "bull": bull,
        "bear": bear,
        "neutral": neutral,
        "score": score,
        "label": label,
        "vwap": round(float(vwap), 2) if vwap is not None and math.isfinite(float(vwap)) else None,
        "poc": round(float(poc), 2) if poc is not None and math.isfinite(float(poc)) else None,
        "buy_pct": round(float(buy_pct), 1) if buy_pct is not None and math.isfinite(float(buy_pct)) else None,
        "cvd": round(float(cvd), 0) if cvd is not None and math.isfinite(float(cvd)) else None,
        "book_imbalance_pct": round(float(book_imbalance_pct), 1)
        if book_imbalance_pct is not None and math.isfinite(float(book_imbalance_pct))
        else None,
        "rupee_flow_cr": rupee_flow_cr,
        "checks": checks,
    }


def apply_p90_flow_strength(items: Iterable[dict[str, Any]]) -> None:
    """Populate 0-100 P90-normalized `strength_score` in-place on `item['flow_confluence']`."""
    flows = [it.get("flow_confluence") for it in items if isinstance(it.get("flow_confluence"), dict)]
    if not flows:
        return

    def _p90(vals: list[Optional[float]], floor: float) -> float:
        clean = sorted(abs(float(v)) for v in vals if v is not None and math.isfinite(float(v)) and abs(float(v)) > 0)
        if not clean:
            return floor
        idx = min(len(clean) - 1, int(len(clean) * 0.9))
        return max(floor, clean[idx])

    p90_buy = _p90([((f["buy_pct"] - 50.0) if f.get("buy_pct") is not None else None) for f in flows], 5.0)  # type: ignore[index, union-attr]  # TODO: fix pre-existing mypy error
    p90_cvd = _p90([f.get("rupee_flow_cr") for f in flows], 1e-6)  # type: ignore[union-attr]  # TODO: fix pre-existing mypy error
    p90_imb = _p90([f.get("book_imbalance_pct") for f in flows], 10.0)  # type: ignore[union-attr]  # TODO: fix pre-existing mypy error

    vwap_dists: list[Optional[float]] = []
    for it in items:
        fc = it.get("flow_confluence")
        p = it.get("price")
        if isinstance(fc, dict) and p and fc.get("vwap"):
            vwap_dists.append((float(p) - float(fc["vwap"])) / float(fc["vwap"]) * 100.0)
        else:
            vwap_dists.append(None)
    p90_vwap = _p90(vwap_dists, 0.25)

    def _clamp01(v: float) -> float:
        return max(0.0, min(1.0, v))

    for it, vd in zip(items, vwap_dists):
        fc = it.get("flow_confluence")
        if not isinstance(fc, dict):
            continue
        d = 1.0 if fc.get("side") == "BULL" else (-1.0 if fc.get("side") == "BEAR" else 0.0)
        n_chk = int(fc.get("total_checks") or 0)
        conf_pts = (int(fc.get("agree") or 0) / n_chk * 40.0) if n_chk > 0 else 0.0
        buy_pts = _clamp01((((fc.get("buy_pct") or 50.0) - 50.0) * d) / p90_buy) * 20.0
        cvd_pts = _clamp01(((fc.get("rupee_flow_cr") or 0.0) * d) / p90_cvd) * 20.0
        imb_pts = _clamp01(((fc.get("book_imbalance_pct") or 0.0) * d) / p90_imb) * 10.0
        vwap_pts = _clamp01(((vd or 0.0) * d) / p90_vwap) * 10.0
        fc["strength_score"] = int(round(conf_pts + buy_pts + cvd_pts + imb_pts + vwap_pts))


def compute_volume_profile_ladder(
    opens: Sequence[float] | np.ndarray,
    highs: Sequence[float] | np.ndarray,
    lows: Sequence[float] | np.ndarray,
    closes: Sequence[float] | np.ndarray,
    volumes: Sequence[float] | np.ndarray,
    lookback_bars: int = 30,
    num_bins: int = 18,
    value_area_pct: float = 0.70,
    ob: Optional[dict[str, Any]] = None,
    ltp: Optional[float] = None,
    vwap: Optional[float] = None,
    tick_buy_pct: Optional[float] = None,
) -> dict[str, Any]:
    """Build a uniform-density Volume-at-Price (VAP) ladder from trailing OHLCV bars.

    Bins are returned ordered highest-price-first (index 0 = top of ladder) so UI tiles
    render directly top-to-bottom with 70% Value Area (`val`..`vah`), `poc`, `vwap`, `ltp`,
    and Order Block zone (`in_ob_zone`) markers on a shared 4x-average-bin scale.
    """
    n = len(closes)
    if n == 0:
        return {"bins": [], "poc": None, "vah": None, "val": None, "avg_bin_vol": 0.0, "total_vol": 0.0}

    sl = slice(max(0, n - max(1, lookback_bars)), n)
    o = np.asarray(opens[sl], dtype=float)
    h = np.asarray(highs[sl], dtype=float)
    l = np.asarray(lows[sl], dtype=float)
    c = np.asarray(closes[sl], dtype=float)
    v = np.asarray(volumes[sl], dtype=float)

    valid = np.isfinite(c) & (c > 0) & np.isfinite(v) & (v >= 0)
    if not np.any(valid):
        return {"bins": [], "poc": None, "vah": None, "val": None, "avg_bin_vol": 0.0, "total_vol": 0.0}

    o, h, l, c, v = o[valid], h[valid], l[valid], c[valid], v[valid]
    cur_ltp = float(ltp) if (ltp is not None and math.isfinite(float(ltp)) and float(ltp) > 0) else float(c[-1])

    lows_clean = np.where(np.isfinite(l), l, c)
    highs_clean = np.where(np.isfinite(h), h, c)
    lo_min = float(np.nanmin(lows_clean))
    hi_max = float(np.nanmax(highs_clean))
    if ob and ob.get("bot") is not None and ob.get("top") is not None:
        # Ensure OB band fits smoothly when near price action (within 4% band)
        ob_bot = float(ob["bot"])
        ob_top = float(ob["top"])
        if lo_min > 0 and abs(ob_bot - cur_ltp) / cur_ltp <= 0.04:
            lo_min = min(lo_min, ob_bot)
        if hi_max > 0 and abs(ob_top - cur_ltp) / cur_ltp <= 0.04:
            hi_max = max(hi_max, ob_top)
    lo_min = min(lo_min, cur_ltp)
    hi_max = max(hi_max, cur_ltp)

    if hi_max <= lo_min:
        pad = max(0.05, cur_ltp * 0.005)
        lo_min = cur_ltp - pad
        hi_max = cur_ltp + pad

    nb = max(8, min(int(num_bins), 30))
    edges = np.linspace(lo_min, hi_max, nb + 1)
    bin_total = np.zeros(nb, dtype=float)
    bin_buy = np.zeros(nb, dtype=float)
    bin_sell = np.zeros(nb, dtype=float)
    span = hi_max - lo_min

    for bo, bh, bl, bc, bv in zip(o, highs_clean, lows_clean, c, v):
        if bv <= 0:
            continue
        rng = bh - bl
        if math.isfinite(rng) and rng > 1e-6:
            buy_frac = max(0.0, min(1.0, (bc - bl) / rng))
        else:
            buy_frac = 0.75 if bc > bo else (0.25 if bc < bo else 0.5)
        if tick_buy_pct is not None and math.isfinite(float(tick_buy_pct)):
            # Blend bar close-location estimate with live tick buy% when available
            t_frac = max(0.0, min(1.0, float(tick_buy_pct) / 100.0))
            buy_frac = 0.65 * buy_frac + 0.35 * t_frac

        idx_start = max(0, min(nb - 1, int((bl - lo_min) / span * nb)))
        idx_end = max(idx_start, min(nb - 1, int((bh - lo_min) / span * nb)))
        count = idx_end - idx_start + 1
        share = bv / count
        bin_total[idx_start : idx_end + 1] += share
        bin_buy[idx_start : idx_end + 1] += share * buy_frac
        bin_sell[idx_start : idx_end + 1] += share * (1.0 - buy_frac)

    total_vol = float(np.sum(bin_total))
    if total_vol <= 0:
        return {"bins": [], "poc": round(cur_ltp, 2), "vah": round(cur_ltp, 2), "val": round(cur_ltp, 2), "avg_bin_vol": 0.0, "total_vol": 0.0}

    poc_idx = int(np.argmax(bin_total))
    poc_price = round(float((edges[poc_idx] + edges[poc_idx + 1]) / 2.0), 2)

    # Greedy outward expansion from POC for Value Area (default 70% of volume)
    target_va = total_vol * max(0.1, min(0.95, float(value_area_pct)))
    va_lo_idx = poc_idx
    va_hi_idx = poc_idx
    cum_va = float(bin_total[poc_idx])
    while cum_va < target_va and (va_lo_idx > 0 or va_hi_idx < nb - 1):
        up_v = float(bin_total[va_hi_idx + 1]) if va_hi_idx + 1 < nb else -1.0
        dn_v = float(bin_total[va_lo_idx - 1]) if va_lo_idx - 1 >= 0 else -1.0
        if up_v >= dn_v and va_hi_idx + 1 < nb:
            va_hi_idx += 1
            cum_va += up_v
        elif va_lo_idx - 1 >= 0:
            va_lo_idx -= 1
            cum_va += dn_v
        else:
            break

    val_price = round(float(edges[va_lo_idx]), 2)
    vah_price = round(float(edges[va_hi_idx + 1]), 2)
    avg_bin_vol = total_vol / nb

    def _bin_for_price(px: Optional[float]) -> int:
        if px is None or not math.isfinite(float(px)) or float(px) <= 0:
            return -1
        f = float(px)
        if f < lo_min or f > hi_max:
            return -1
        return max(0, min(nb - 1, int((f - lo_min) / span * nb)))

    ltp_idx = _bin_for_price(cur_ltp)
    vwap_idx = _bin_for_price(vwap)
    ob_bot_val = float(ob["bot"]) if (ob and ob.get("bot") is not None) else None
    ob_top_val = float(ob["top"]) if (ob and ob.get("top") is not None) else None

    bins_out: list[dict[str, Any]] = []
    # Return highest price first (nb - 1 down to 0)
    for i in range(nb - 1, -1, -1):
        p_lo = round(float(edges[i]), 2)
        p_hi = round(float(edges[i + 1]), 2)
        p_mid = round((p_lo + p_hi) / 2.0, 2)
        tv = float(bin_total[i])
        bv = float(bin_buy[i])
        sv = float(bin_sell[i])
        density = (tv / avg_bin_vol) if avg_bin_vol > 0 else 0.0
        norm_w = min(100.0, round(density / 4.0 * 100.0, 1))
        buy_w = round(norm_w * (bv / tv), 1) if tv > 0 else 0.0
        sell_w = round(max(0.0, norm_w - buy_w), 1) if tv > 0 else 0.0
        in_ob = bool(
            ob_bot_val is not None
            and ob_top_val is not None
            and p_lo <= ob_top_val
            and p_hi >= ob_bot_val
        )
        bins_out.append(
            {
                "price_low": p_lo,
                "price_high": p_hi,
                "price_mid": p_mid,
                "total_vol": round(tv, 0),
                "buy_vol": round(bv, 0),
                "sell_vol": round(sv, 0),
                "density": round(density, 2),
                "norm_width_pct": norm_w,
                "buy_width_pct": buy_w,
                "sell_width_pct": sell_w,
                "capped": density > 4.0,
                "is_poc": i == poc_idx,
                "in_value_area": va_lo_idx <= i <= va_hi_idx,
                "in_ob_zone": in_ob,
                "has_ltp": i == ltp_idx,
                "has_vwap": i == vwap_idx,
            }
        )

    return {
        "bins": bins_out,
        "poc": poc_price,
        "vah": vah_price,
        "val": val_price,
        "lo": round(lo_min, 2),
        "hi": round(hi_max, 2),
        "avg_bin_vol": round(avg_bin_vol, 0),
        "total_vol": round(total_vol, 0),
    }


def compute_setup_score(
    strength_score: float,
    chg_pct: float,
    ob: Optional[dict[str, Any]],
) -> float:
    """Compute Tredye-style 0-100 Setup Score: 60% Flow + 20% Momentum + 20% OB Proximity."""
    flow_pts = max(0.0, min(100.0, float(strength_score or 0.0))) * 0.6
    mom_pts = min(1.0, abs(float(chg_pct or 0.0)) / 5.0) * 20.0

    ob_pts = 0.0
    if ob and not ob.get("invalidated") and ob.get("status") != "MITIGATED":
        status = ob.get("status")
        dist = ob.get("dist_pct")
        if status == "IN_ZONE" or dist == 0 or dist == 0.0:
            ob_pts = 20.0
        elif status == "RETESTED_HELD":
            if dist is not None and float(dist) <= 0.5:
                ob_pts = 17.0
            elif dist is not None and float(dist) <= 1.5:
                ob_pts = 9.0
            else:
                ob_pts = 4.0
        elif dist is not None and float(dist) <= 0.5:
            ob_pts = 15.0
        elif dist is not None and float(dist) <= 1.5:
            ob_pts = 10.0
        else:
            ob_pts = 5.0

        quality = ob.get("quality")
        if quality is not None and math.isfinite(float(quality)):
            ob_pts *= max(0.0, min(100.0, float(quality))) / 100.0

    return round(flow_pts + mom_pts + ob_pts, 1)


def analyze_smc_structure(
    opens: Sequence[float],
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
    timestamps: Optional[Sequence[Any]] = None,
    lookback_bars: int = 90,
) -> dict[str, Any]:
    """Detect Smart Money Concepts: unfilled FVGs, BOS/CHoCH structure shifts, and Liquidity Sweeps."""
    n = len(closes)
    if n < 15:
        return {
            "smc_bias": "NEUTRAL",
            "latest_bos_choch": None,
            "structure_level": None,
            "structure_age_bars": None,
            "structure_date": None,
            "liquidity_sweep": None,
            "bull_fvg": None,
            "bear_fvg": None,
            "bull_fvg_count": 0,
            "bear_fvg_count": 0,
        }

    start = max(0, n - max(30, int(lookback_bars)))
    h = np.asarray(highs[start:], dtype=np.float64)
    l = np.asarray(lows[start:], dtype=np.float64)
    c = np.asarray(closes[start:], dtype=np.float64)
    ts_slice = list(timestamps[start:]) if timestamps is not None and len(timestamps) >= n else None
    m = len(c)
    cur_price = float(c[-1])
    if not math.isfinite(cur_price) or cur_price <= 0:
        cur_price = 1.0

    # 1) Unfilled Fair Value Gaps (FVG)
    bull_fvgs: list[dict[str, Any]] = []
    bear_fvgs: list[dict[str, Any]] = []
    for i in range(2, m):
        # Bullish FVG: bar i-2 high < bar i low
        hi_prev2 = float(h[i - 2])
        lo_cur = float(l[i])
        if hi_prev2 > 0 and lo_cur > hi_prev2:
            gap_pct = (lo_cur - hi_prev2) / hi_prev2 * 100.0
            if gap_pct >= 0.15:
                # Check subsequent bars for mitigation / fill
                sub_lows = l[i + 1 :] if i + 1 < m else np.empty(0)
                min_sub = float(np.min(sub_lows)) if len(sub_lows) > 0 else lo_cur
                if min_sub > hi_prev2:  # not completely filled
                    filled_pct = 0.0
                    if min_sub < lo_cur:
                        filled_pct = min(99.0, round((lo_cur - min_sub) / max(lo_cur - hi_prev2, 1e-6) * 100.0, 1))
                    mid = (hi_prev2 + lo_cur) / 2.0
                    dist_pct = abs(cur_price - mid) / cur_price * 100.0
                    bull_fvgs.append({
                        "side": "BULL",
                        "bot": round(hi_prev2, 2),
                        "top": round(lo_cur, 2),
                        "mid": round(mid, 2),
                        "gap_pct": round(gap_pct, 2),
                        "filled_pct": filled_pct,
                        "dist_pct": round(dist_pct, 2),
                        "age_bars": int(m - 1 - i),
                        "date_str": _fmt_ts(ts_slice[i]) if ts_slice else None,
                    })

        # Bearish FVG: bar i-2 low > bar i high
        lo_prev2 = float(l[i - 2])
        hi_cur = float(h[i])
        if hi_cur > 0 and lo_prev2 > hi_cur:
            gap_pct = (lo_prev2 - hi_cur) / hi_cur * 100.0
            if gap_pct >= 0.15:
                sub_highs = h[i + 1 :] if i + 1 < m else np.empty(0)
                max_sub = float(np.max(sub_highs)) if len(sub_highs) > 0 else hi_cur
                if max_sub < lo_prev2:  # not completely filled
                    filled_pct = 0.0
                    if max_sub > hi_cur:
                        filled_pct = min(99.0, round((max_sub - hi_cur) / max(lo_prev2 - hi_cur, 1e-6) * 100.0, 1))
                    mid = (hi_cur + lo_prev2) / 2.0
                    dist_pct = abs(cur_price - mid) / cur_price * 100.0
                    bear_fvgs.append({
                        "side": "BEAR",
                        "bot": round(hi_cur, 2),
                        "top": round(lo_prev2, 2),
                        "mid": round(mid, 2),
                        "gap_pct": round(gap_pct, 2),
                        "filled_pct": filled_pct,
                        "dist_pct": round(dist_pct, 2),
                        "age_bars": int(m - 1 - i),
                        "date_str": _fmt_ts(ts_slice[i]) if ts_slice else None,
                    })

    # Prefer recent / nearby unfilled FVGs
    bull_fvgs.sort(key=lambda z: (z["dist_pct"], z["age_bars"]))
    bear_fvgs.sort(key=lambda z: (z["dist_pct"], z["age_bars"]))
    nearest_bull_fvg = bull_fvgs[0] if bull_fvgs else None
    nearest_bear_fvg = bear_fvgs[0] if bear_fvgs else None

    # 2) Confirmed Swing Highs & Lows (left=3, right=2) for BOS / CHoCH & Sweeps
    swing_highs: list[tuple[int, float]] = []
    swing_lows: list[tuple[int, float]] = []
    left, right = 3, 2
    for i in range(left, m - right):
        win_h = h[i - left : i + right + 1]
        win_l = l[i - left : i + right + 1]
        if float(h[i]) >= float(np.max(win_h)):
            swing_highs.append((i, float(h[i])))
        if float(l[i]) <= float(np.min(win_l)):
            swing_lows.append((i, float(l[i])))

    latest_event: Optional[str] = None
    structure_level: Optional[float] = None
    structure_idx: Optional[int] = None
    regime_dir = 0  # +1 bull structure, -1 bear structure

    last_sh_broken = -1
    last_sl_broken = -1
    for i in range(left + right + 1, m):
        prev_shs = [sh for sh in swing_highs if sh[0] <= i - right]
        prev_sls = [sl for sl in swing_lows if sl[0] <= i - right]
        if prev_shs:
            sh_idx, sh_val = prev_shs[-1]
            if sh_idx > last_sh_broken and float(c[i]) > sh_val:
                latest_event = "BULL_CHOCH" if regime_dir == -1 else "BULL_BOS"
                regime_dir = 1
                last_sh_broken = sh_idx
                structure_level = round(sh_val, 2)
                structure_idx = i
        if prev_sls:
            sl_idx, sl_val = prev_sls[-1]
            if sl_idx > last_sl_broken and float(c[i]) < sl_val:
                latest_event = "BEAR_CHOCH" if regime_dir == 1 else "BEAR_BOS"
                regime_dir = -1
                last_sl_broken = sl_idx
                structure_level = round(sl_val, 2)
                structure_idx = i

    # 3) Liquidity Sweeps / Stop Hunts within last 10 bars
    sweep_info: Optional[dict[str, Any]] = None
    scan_start = max(left + right + 1, m - 10)
    for i in range(m - 1, scan_start - 1, -1):
        prior_sls = [sl for sl in swing_lows if sl[0] < i - 1]
        prior_shs = [sh for sh in swing_highs if sh[0] < i - 1]
        bull_swept = False
        bear_swept = False
        for _, sl_val in reversed(prior_sls[-3:]):
            if float(l[i]) < sl_val * 0.999 and float(c[i]) > sl_val:
                bull_swept = True
                sweep_info = {
                    "type": "BULL_SWEEP",
                    "level": round(sl_val, 2),
                    "age_bars": int(m - 1 - i),
                    "date_str": _fmt_ts(ts_slice[i]) if ts_slice else None,
                }
                break
        if bull_swept:
            break
        for _, sh_val in reversed(prior_shs[-3:]):
            if float(h[i]) > sh_val * 1.001 and float(c[i]) < sh_val:
                bear_swept = True
                sweep_info = {
                    "type": "BEAR_SWEEP",
                    "level": round(sh_val, 2),
                    "age_bars": int(m - 1 - i),
                    "date_str": _fmt_ts(ts_slice[i]) if ts_slice else None,
                }
                break
        if bear_swept:
            break

    # Composite SMC bias
    smc_pts = 0
    if latest_event in ("BULL_CHOCH", "BULL_BOS"):
        smc_pts += 2 if latest_event == "BULL_CHOCH" else 1
    elif latest_event in ("BEAR_CHOCH", "BEAR_BOS"):
        smc_pts -= 2 if latest_event == "BEAR_CHOCH" else 1
    if sweep_info:
        smc_pts += 2 if sweep_info["type"] == "BULL_SWEEP" else -2
    if nearest_bull_fvg and nearest_bull_fvg["dist_pct"] <= 3.5:
        smc_pts += 1
    if nearest_bear_fvg and nearest_bear_fvg["dist_pct"] <= 3.5:
        smc_pts -= 1

    smc_bias = "BULLISH" if smc_pts >= 2 else ("BEARISH" if smc_pts <= -2 else "NEUTRAL")

    return {
        "smc_bias": smc_bias,
        "latest_bos_choch": latest_event,
        "structure_level": structure_level,
        "structure_age_bars": int(m - 1 - structure_idx) if structure_idx is not None else None,
        "structure_date": _fmt_ts(ts_slice[structure_idx]) if (ts_slice and structure_idx is not None) else None,
        "liquidity_sweep": sweep_info,
        "bull_fvg": nearest_bull_fvg,
        "bear_fvg": nearest_bear_fvg,
        "bull_fvg_count": len(bull_fvgs),
        "bear_fvg_count": len(bear_fvgs),
    }


