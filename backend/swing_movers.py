"""High-Frequency Swing & Volatility Screener across NSE Cash Universes."""

from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from typing import Any, Optional

import numpy as np
import orjson
import pandas as pd

from backend.db import ensure_db, get_db
from backend.fast_store import fast_db_scope, fast_get, fast_set, get_redis_client
from backend.sector_catalog import ALL_CSV_SECTORS_SLUG, NSE_CSV_SECTORS
from tradingagents.utils.ticker import normalize_ticker


def _build_sector_lookup() -> dict[str, str]:
    lookup: dict[str, str] = {}
    for meta in NSE_CSV_SECTORS.values():
        short_name = str(meta.get("short_name") or meta.get("name") or "")
        for sym in meta.get("symbols") or []:
            lookup[str(sym).strip().upper()] = short_name
    return lookup


def _df_to_ohlcv_rows(df) -> list[list]:
    if df is None or df.empty or "Close" not in df.columns:
        return []
    sub = df.dropna(subset=["Close"])
    if sub.empty:
        return []
    opens = sub["Open"].tolist() if "Open" in sub.columns else sub["Close"].tolist()
    highs = sub["High"].tolist() if "High" in sub.columns else sub["Close"].tolist()
    lows = sub["Low"].tolist() if "Low" in sub.columns else sub["Close"].tolist()
    closes = sub["Close"].tolist()
    vols = sub["Volume"].tolist() if "Volume" in sub.columns else [0.0] * len(sub)
    return [
        [str(idx)[:10], float(o or c), float(h or c), float(l or c), float(c), float(v or 0.0)]
        for idx, o, h, l, c, v in zip(sub.index, opens, highs, lows, closes, vols)
    ]


def _load_screener_rows_batch(tickers: list[str]) -> dict[str, list]:
    """Load 5y (fallback 1y) daily OHLCV rows from Redis L2 -> chunked SQLite -> 1y prefetch fallback."""
    ensure_db()
    norm_map = {t: normalize_ticker(t) for t in tickers if t}
    req_syms = list(dict.fromkeys(norm_map.values()))
    if not req_syms:
        return {}

    rows_by_sym: dict[str, list] = {}
    remaining = list(req_syms)

    try:
        r = get_redis_client()
        if r is not None:
            scope = fast_db_scope()
            for period in ("5y", "1y"):
                if not remaining:
                    break
                for i in range(0, len(remaining), 400):
                    chunk = remaining[i : i + 400]
                    rkeys = [f"aquapro:ohlcv:{scope}:{s}|{period}|1d" for s in chunk]
                    raws = r.mget(rkeys)
                    for sym, raw in zip(chunk, raws):
                        if raw and sym not in rows_by_sym:
                            try:
                                parsed = orjson.loads(raw)
                                if parsed and len(parsed) >= 60:
                                    rows_by_sym[sym] = parsed
                            except Exception:
                                continue
                remaining = [s for s in remaining if s not in rows_by_sym]
    except Exception:
        pass

    if remaining:
        with get_db() as conn:
            for period in ("5y", "1y"):
                if not remaining:
                    break
                for i in range(0, len(remaining), 400):
                    chunk = remaining[i : i + 400]
                    ph = ",".join("?" for _ in chunk)
                    db_rows = conn.execute(
                        f"""SELECT symbol, ohlcv_json FROM market_ohlcv_cache
                            WHERE period = ? AND interval = '1d' AND symbol IN ({ph})""",
                        [period, *chunk],
                    ).fetchall()
                    for row in db_rows:
                        sym = str(row["symbol"])
                        if sym not in rows_by_sym and row["ohlcv_json"]:
                            try:
                                parsed = orjson.loads(row["ohlcv_json"])
                                if parsed and len(parsed) >= 60:
                                    rows_by_sym[sym] = parsed
                            except Exception:
                                continue
                remaining = [s for s in remaining if s not in rows_by_sym]

    if remaining:
        try:
            from backend.market_cache import prefetch_histories

            fetched = prefetch_histories(remaining, period="1y", interval="1d", max_workers=8, force_refresh=False)
            for sym, df in fetched.items():
                rows = _df_to_ohlcv_rows(df)
                if rows:
                    rows_by_sym[sym] = rows
        except Exception:
            pass

    return rows_by_sym


def _fast_5y_causal_accuracy(h: np.ndarray, l: np.ndarray, c: np.ndarray) -> tuple[float, int]:
    """Fast vectorized zero-lookahead 20D directional + swing-zone hit rate over full history (~0.3ms/stock)."""
    n = len(c)
    if n < 100:
        return 0.0, 0

    prev_c = np.maximum(c[:-1], 1e-6)
    tr = np.maximum(h[1:] - l[1:], np.maximum(np.abs(h[1:] - prev_c), np.abs(l[1:] - prev_c)))
    atr14 = np.convolve(np.concatenate([[tr[0]], tr]), np.ones(14) / 14.0, mode="same")
    sma20 = np.convolve(c, np.ones(20) / 20.0, mode="valid")
    sma50 = np.convolve(c, np.ones(50) / 50.0, mode="valid")

    deltas = np.diff(c)
    gains = np.where(deltas > 0, deltas, 0.0)
    losses = np.where(deltas < 0, -deltas, 0.0)
    rsi = np.full(n, 50.0, dtype=float)
    ag = float(np.mean(gains[:14])) if len(gains) >= 14 else 0.0
    al = float(np.mean(losses[:14])) if len(losses) >= 14 else 1e-6
    for i in range(14, len(deltas)):
        ag = (ag * 13.0 + gains[i]) / 14.0
        al = (al * 13.0 + losses[i]) / 14.0
        rsi[i + 1] = 100.0 if al <= 1e-12 and ag > 0 else (50.0 if al <= 1e-12 else 100.0 - 100.0 / (1.0 + ag / al))

    hits = 0
    total = 0
    step = 15 if n > 300 else 10
    for t in range(60, n - 21, step):
        px = float(c[t])
        atr = max(float(atr14[t]), px * 0.008)
        s20 = float(sma20[t - 19])
        s50 = float(sma50[t - 49])
        r_t = float(rsi[t])
        roll_hi = float(np.max(h[t - 59 : t + 1]))
        roll_lo = float(np.min(l[t - 59 : t + 1]))
        p_top = roll_hi if roll_hi > px * 1.015 else px + 2.2 * atr
        p_bot = roll_lo if 0 < roll_lo < px * 0.985 else px - 2.0 * atr
        top_zone = px + max(0.012 * px, (p_top - px) * 0.72)
        bot_zone = px - max(0.012 * px, (px - p_bot) * 0.72)

        near_s1 = (px - roll_lo) / px <= 0.05
        near_r1 = (roll_hi - px) / px <= 0.03
        if r_t <= 43 and near_s1:
            bias = "BOUNCE_ZONE"
        elif r_t >= 68 or (near_r1 and (px - s20) > 1.5 * atr):
            bias = "PULLBACK_RISK"
        elif px > s20 > s50 and r_t < 68:
            bias = "BULLISH_UP_SWING"
        elif px < s20 < s50 and not near_s1:
            bias = "BEARISH_PULLBACK"
        else:
            bias = "RANGE_BOUND"

        f_hi = h[t + 1 : t + 21]
        f_lo = l[t + 1 : t + 21]
        f_cl = float(c[t + 20])
        act_hi = float(np.max(f_hi))
        act_lo = float(np.min(f_lo))
        first_hit = "NEITHER"
        for k in range(20):
            ht = float(f_hi[k]) >= p_top
            hb = float(f_lo[k]) <= p_bot
            if ht and hb:
                first_hit = "TOP_FIRST" if float(c[t + 1 + k]) >= px else "BOTTOM_FIRST"
                break
            if ht:
                first_hit = "TOP_FIRST"
                break
            if hb:
                first_hit = "BOTTOM_FIRST"
                break

        ok = _eval_bias_match(
            bias,
            first_hit,
            act_hi >= top_zone,
            act_lo <= bot_zone,
            f_cl,
            px,
        )
        total += 1
        if ok:
            hits += 1

    return (round(hits / total * 100.0, 1) if total > 0 else 0.0), total


def _compute_symbol_swing_metrics(
    symbol: str,
    rows: list,
    sector: str = "",
) -> dict[str, Any] | None:
    if not rows or len(rows) < 60:
        return None
    clean = [
        r
        for r in rows
        if len(r) >= 5
        and r[1] is not None
        and r[2] is not None
        and r[3] is not None
        and r[4] is not None
        and float(r[4]) > 0
        and float(r[2]) >= float(r[3]) > 0
    ]
    if len(clean) < 60:
        return None

    h_all = np.array([float(r[2]) for r in clean], dtype=float)
    l_all = np.array([float(r[3]) for r in clean], dtype=float)
    c_all = np.array([float(r[4]) for r in clean], dtype=float)
    v_all = np.array([float(r[5] or 0.0) if len(r) > 5 else 0.0 for r in clean], dtype=float)

    # Trailing 1Y slice (~252 trading bars) keeps short-term swing metrics sharp
    recent_len = min(len(c_all), 252)
    h = h_all[-recent_len:]
    l = l_all[-recent_len:]
    c = c_all[-recent_len:]
    v = v_all[-recent_len:]

    prev_c = c[:-1]
    tr = np.maximum(h[1:] - l[1:], np.maximum(np.abs(h[1:] - prev_c), np.abs(l[1:] - prev_c)))
    atr14_pct = float(np.mean(tr[-14:]) / c[-1] * 100.0)
    daily_range_pct = (h[1:] - l[1:]) / np.maximum(prev_c, 1e-6) * 100.0
    med_range_pct = float(np.median(daily_range_pct))

    daily_abs_ret_pct = np.abs((c[1:] / np.maximum(prev_c, 1e-6) - 1.0) * 100.0)
    pct_days_2pct = float(np.mean(daily_abs_ret_pct >= 2.0) * 100.0)
    pct_days_3pct = float(np.mean(daily_abs_ret_pct >= 3.0) * 100.0)
    pct_days_5pct = float(np.mean(daily_abs_ret_pct >= 5.0) * 100.0)

    w5_hi = np.lib.stride_tricks.sliding_window_view(h, 5)
    w5_lo = np.lib.stride_tricks.sliding_window_view(l, 5)
    w5_swing = (w5_hi.max(axis=1) - w5_lo.min(axis=1)) / np.maximum(w5_lo.min(axis=1), 1e-6) * 100.0
    med_5d_swing_pct = float(np.median(w5_swing))

    # Multi-year (up to 5Y) non-overlapping 5-day weekly swing repeatability + 5Y median
    n_all = len(c_all)
    hist_years = round(n_all / 252.0, 1)
    n_weeks_hist = n_all // 5
    if n_weeks_hist >= 8:
        trim = n_weeks_hist * 5
        hw = h_all[-trim:].reshape(n_weeks_hist, 5)
        lw = l_all[-trim:].reshape(n_weeks_hist, 5)
        wk_swings = (hw.max(axis=1) - lw.min(axis=1)) / np.maximum(lw.min(axis=1), 1e-6) * 100.0
        hist_5y_med_5d_pct = round(float(np.median(wk_swings)), 2)
        pace_target_pct = max(5.0, round(med_5d_swing_pct * 0.75, 2))
        hist_repeat_pct = round(float(np.mean(wk_swings >= pace_target_pct) * 100.0), 1)
        hist_hit_5pct = round(float(np.mean(wk_swings >= 5.0) * 100.0), 1)
    else:
        hist_5y_med_5d_pct = round(med_5d_swing_pct, 2)
        pace_target_pct = max(5.0, round(med_5d_swing_pct * 0.75, 2))
        hist_repeat_pct = round(float(np.mean(w5_swing >= pace_target_pct) * 100.0), 1)
        hist_hit_5pct = round(float(np.mean(w5_swing >= 5.0) * 100.0), 1)

    hist_pred_acc_pct, hist_pred_tests = _fast_5y_causal_accuracy(h_all, l_all, c_all)

    signed_ret = (c[1:] / np.maximum(prev_c, 1e-6) - 1.0) * 100.0
    significant = signed_ret[np.abs(signed_ret) >= 1.0]
    flip_rate_pct = (
        float(np.mean(np.sign(significant[1:]) != np.sign(significant[:-1])) * 100.0)
        if len(significant) > 10
        else 0.0
    )

    turnover_cr = float(np.mean(c[-20:] * v[-20:]) / 1e7)

    swing_score = (
        0.30 * med_range_pct * 4.5
        + 0.25 * atr14_pct * 4.0
        + 0.25 * pct_days_3pct * 1.2
        + 0.20 * med_5d_swing_pct * 1.6
    )

    tags: list[str] = []
    if swing_score >= 22.0 or med_5d_swing_pct >= 9.5:
        tags.append("HIGH_SWING")
    if flip_rate_pct >= 52.0 and pct_days_2pct >= 35.0:
        tags.append("WHIPSAW")
    if turnover_cr >= 50.0 and (swing_score >= 20.0 or pct_days_2pct >= 40.0):
        tags.append("LIQUID_SWINGER")
    if not tags:
        tags.append("MODERATE")

    return {
        "symbol": symbol,
        "sector": sector,
        "price": round(float(c[-1]), 2),
        "atr14_pct": round(atr14_pct, 2),
        "med_range_pct": round(med_range_pct, 2),
        "med_5d_swing_pct": round(med_5d_swing_pct, 2),
        "pct_days_2pct": round(pct_days_2pct, 1),
        "pct_days_3pct": round(pct_days_3pct, 1),
        "pct_days_5pct": round(pct_days_5pct, 1),
        "flip_rate_pct": round(flip_rate_pct, 1),
        "turnover_cr": round(turnover_cr, 1),
        "swing_score": round(swing_score, 2),
        "bars": int(len(c)),
        "hist_years": hist_years,
        "hist_weeks": int(n_weeks_hist),
        "hist_5y_med_5d_pct": hist_5y_med_5d_pct,
        "hist_pace_target_pct": pace_target_pct,
        "hist_repeat_pct": hist_repeat_pct,
        "hist_hit_5pct": hist_hit_5pct,
        "hist_pred_acc_pct": hist_pred_acc_pct,
        "hist_pred_tests": hist_pred_tests,
        "tags": tags,
    }


def _compute_all_metrics(universe_key: str, force_refresh: bool = False) -> list[dict[str, Any]]:
    cache_key = f"swing_movers:v2:{universe_key}"
    if not force_refresh:
        cached = fast_get(cache_key)
        if isinstance(cached, list) and cached:
            return cached

    from backend.scanner import UNIVERSES
    from backend.universe_store import resolve_universe_tickers

    tickers = resolve_universe_tickers(universe_key, base_universes=UNIVERSES, default_key=ALL_CSV_SECTORS_SLUG)
    rows_by_sym = _load_screener_rows_batch(tickers)
    sector_lookup = _build_sector_lookup()

    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw_t in tickers:
        clean = str(raw_t or "").strip().upper().replace(".NS", "").replace(".BO", "")
        if not clean or clean in seen:
            continue
        seen.add(clean)
        ns_sym = normalize_ticker(clean)
        rows = rows_by_sym.get(ns_sym) or rows_by_sym.get(clean)
        if not rows:
            continue
        m = _compute_symbol_swing_metrics(clean, rows, sector=sector_lookup.get(clean, ""))
        if m:
            items.append(m)

    if items:
        fast_set(cache_key, items, ttl_seconds=600)
    return items


def analyze_swing_frequency(
    universe: str = ALL_CSV_SECTORS_SLUG,
    sort_by: str = "swing_score",
    min_turnover_cr: float = 0.0,
    min_days_2pct: float = 0.0,
    min_atr_pct: float = 0.0,
    min_flip_rate: float = 0.0,
    preset: str = "all",
    limit: int = 150,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Rank stocks in a universe by swing amplitude, daily move frequency, and whipsaw flips."""
    from backend.scanner import UNIVERSES
    from backend.universe_store import canonicalize_universe_slug

    universe_key = canonicalize_universe_slug(
        universe or ALL_CSV_SECTORS_SLUG,
        base_universes=UNIVERSES,
        default_key=ALL_CSV_SECTORS_SLUG,
    )
    all_items = _compute_all_metrics(universe_key, force_refresh=force_refresh)

    eff_min_turnover = float(min_turnover_cr or 0.0)
    eff_min_2pct = float(min_days_2pct or 0.0)
    eff_min_atr = float(min_atr_pct or 0.0)
    eff_min_flip = float(min_flip_rate or 0.0)
    preset_key = (preset or "all").strip().lower()

    if preset_key == "liquid":
        eff_min_turnover = max(eff_min_turnover, 50.0)
    elif preset_key == "whipsaw":
        eff_min_2pct = max(eff_min_2pct, 35.0)
        eff_min_flip = max(eff_min_flip, 52.0)

    filtered = [
        item
        for item in all_items
        if item["turnover_cr"] >= eff_min_turnover
        and item["pct_days_2pct"] >= eff_min_2pct
        and item["atr14_pct"] >= eff_min_atr
        and item["flip_rate_pct"] >= eff_min_flip
    ]

    valid_sorts = {
        "swing_score",
        "atr14_pct",
        "med_range_pct",
        "med_5d_swing_pct",
        "pct_days_2pct",
        "pct_days_3pct",
        "pct_days_5pct",
        "flip_rate_pct",
        "turnover_cr",
        "hist_repeat_pct",
        "hist_pred_acc_pct",
    }
    sort_key = sort_by if sort_by in valid_sorts else ("flip_rate_pct" if preset_key == "whipsaw" else "swing_score")
    filtered.sort(key=lambda x: float(x.get(sort_key) or 0.0), reverse=True)

    capped_limit = max(1, min(700, int(limit or 150)))
    out_items = filtered[:capped_limit]

    high_swing_all = [x for x in all_items if "HIGH_SWING" in x["tags"]]
    liquid_all = sorted(
        [x for x in all_items if x["turnover_cr"] >= 50.0],
        key=lambda x: x["swing_score"],
        reverse=True,
    )
    whipsaw_all = sorted(
        [x for x in all_items if "WHIPSAW" in x["tags"]],
        key=lambda x: x["flip_rate_pct"],
        reverse=True,
    )

    top_by_score = sorted(all_items, key=lambda x: x["swing_score"], reverse=True)

    return {
        "universe": universe_key,
        "preset": preset_key,
        "sort_by": sort_key,
        "total_universe_analyzed": len(all_items),
        "matched_count": len(filtered),
        "returned_count": len(out_items),
        "summary": {
            "high_swing_count": len(high_swing_all),
            "liquid_swinger_count": len([x for x in all_items if "LIQUID_SWINGER" in x["tags"]]),
            "whipsaw_count": len(whipsaw_all),
        },
        "csv_presets": {
            "top_50_csv": ",".join(x["symbol"] for x in top_by_score[:50]),
            "liquid_30_csv": ",".join(x["symbol"] for x in liquid_all[:30]),
            "whipsaw_30_csv": ",".join(x["symbol"] for x in whipsaw_all[:30]),
            "filtered_csv": ",".join(x["symbol"] for x in out_items),
        },
        "items": out_items,
    }


def _compute_zigzag_series(
    date_strs: list[str],
    highs: np.ndarray,
    lows: np.ndarray,
    thresh_pct: float,
) -> dict[str, Any]:
    n_bars = len(date_strs)
    if n_bars < 5:
        return {"threshold_pct": float(thresh_pct), "pivots": [], "summary": {}}
    thr = float(thresh_pct)
    raw_pivots: list[dict[str, Any]] = []
    hi_val, hi_idx = float(highs[0]), 0
    lo_val, lo_idx = float(lows[0]), 0
    direction = 0

    for i in range(1, n_bars):
        hi = float(highs[i])
        lo = float(lows[i])
        if direction == 0:
            if hi > hi_val:
                hi_val, hi_idx = hi, i
            if lo < lo_val:
                lo_val, lo_idx = lo, i
            up_from_lo = ((hi - lo_val) / lo_val * 100.0) if lo_val > 0 else 0.0
            dn_from_hi = ((hi_val - lo) / hi_val * 100.0) if hi_val > 0 else 0.0
            if up_from_lo >= thr and (dn_from_hi < thr or lo_idx <= hi_idx):
                raw_pivots.append({"idx": lo_idx, "type": "LOW", "price": round(lo_val, 2)})
                direction = 1
                hi_val, hi_idx = hi, i
            elif dn_from_hi >= thr:
                raw_pivots.append({"idx": hi_idx, "type": "HIGH", "price": round(hi_val, 2)})
                direction = -1
                lo_val, lo_idx = lo, i
        elif direction == 1:
            if hi >= hi_val:
                hi_val, hi_idx = hi, i
            elif hi_val > 0 and ((hi_val - lo) / hi_val * 100.0) >= thr:
                raw_pivots.append({"idx": hi_idx, "type": "HIGH", "price": round(hi_val, 2)})
                direction = -1
                lo_val, lo_idx = lo, i
        else:
            if lo <= lo_val:
                lo_val, lo_idx = lo, i
            elif lo_val > 0 and ((hi - lo_val) / lo_val * 100.0) >= thr:
                raw_pivots.append({"idx": lo_idx, "type": "LOW", "price": round(lo_val, 2)})
                direction = 1
                hi_val, hi_idx = hi, i

    if direction == 1 and (not raw_pivots or hi_idx > raw_pivots[-1]["idx"]):
        raw_pivots.append({"idx": hi_idx, "type": "HIGH", "price": round(hi_val, 2), "forming": True})
    elif direction == -1 and (not raw_pivots or lo_idx > raw_pivots[-1]["idx"]):
        raw_pivots.append({"idx": lo_idx, "type": "LOW", "price": round(lo_val, 2), "forming": True})

    enriched_pivots: list[dict[str, Any]] = []
    up_legs: list[tuple[float, int]] = []
    dn_legs: list[tuple[float, int]] = []
    for k, pv in enumerate(raw_pivots):
        idx_i = int(pv["idx"])
        leg_pct = None
        leg_inr = None
        days_held = None
        if k > 0:
            prev_p = float(raw_pivots[k - 1]["price"])
            cur_p = float(pv["price"])
            leg_pct = round(((cur_p - prev_p) / prev_p * 100.0) if prev_p > 0 else 0.0, 2)
            leg_inr = round(cur_p - prev_p, 2)
            days_held = idx_i - int(raw_pivots[k - 1]["idx"])
            if leg_pct >= 0:
                up_legs.append((leg_pct, days_held))
            else:
                dn_legs.append((leg_pct, days_held))
        enriched_pivots.append(
            {
                "date": date_strs[idx_i],
                "x": round(idx_i / max(1, n_bars - 1), 5),
                "type": pv["type"],
                "price": pv["price"],
                "leg_pct": leg_pct,
                "leg_inr": leg_inr,
                "days": days_held,
                "forming": bool(pv.get("forming", False)),
            }
        )

    return {
        "threshold_pct": thr,
        "pivots": enriched_pivots,
        "summary": {
            "swings_count": max(0, len(enriched_pivots) - 1),
            "up_swings": len(up_legs),
            "avg_up_pct": round(float(np.mean([x[0] for x in up_legs])), 1) if up_legs else 0.0,
            "med_up_pct": round(float(np.median([x[0] for x in up_legs])), 1) if up_legs else 0.0,
            "avg_up_days": round(float(np.mean([x[1] for x in up_legs])), 1) if up_legs else 0.0,
            "down_swings": len(dn_legs),
            "avg_down_pct": round(float(np.mean([x[0] for x in dn_legs])), 1) if dn_legs else 0.0,
            "med_down_pct": round(float(np.median([x[0] for x in dn_legs])), 1) if dn_legs else 0.0,
            "avg_down_days": round(float(np.mean([x[1] for x in dn_legs])), 1) if dn_legs else 0.0,
        },
    }


def _build_horizon_swing_stats(
    sub_df: pd.DataFrame,
    current_price: float,
    benchmark_5d_pct: float,
) -> dict[str, Any]:
    dates = [pd.Timestamp(d).tz_localize(None) for d in sub_df.index]
    date_strs = [d.strftime("%Y-%m-%d") for d in dates]
    opens = sub_df["Open"].to_numpy(dtype=float) if "Open" in sub_df.columns else sub_df["Close"].to_numpy(dtype=float)
    highs = sub_df["High"].to_numpy(dtype=float)
    lows = sub_df["Low"].to_numpy(dtype=float)
    closes = sub_df["Close"].to_numpy(dtype=float)

    low_idx = int(np.argmin(lows))
    high_idx = int(np.argmax(highs))
    low_price = round(float(lows[low_idx]), 2)
    high_price = round(float(highs[high_idx]), 2)
    low_date = date_strs[low_idx]
    high_date = date_strs[high_idx]

    pct_above_low = round(((current_price - low_price) / low_price * 100.0) if low_price > 0 else 0.0, 2)
    inr_above_low = round(current_price - low_price, 2)
    pct_below_high = round(((current_price - high_price) / high_price * 100.0) if high_price > 0 else 0.0, 2)
    inr_below_high = round(current_price - high_price, 2)
    span = high_price - low_price
    pos_in_range = round(((current_price - low_price) / span * 100.0) if span > 0 else 50.0, 1)
    pos_in_range = max(0.0, min(100.0, pos_in_range))

    # Group bars by ISO calendar trading week (YYYY-Www) so weeks never overlap
    weeks_map: dict[tuple[int, int], list[int]] = defaultdict(list)
    for i, ts in enumerate(dates):
        iso = ts.isocalendar()
        weeks_map[(int(iso.year), int(iso.week))].append(i)

    weekly_rows: list[dict[str, Any]] = []
    for (_, _), idxs in sorted(weeks_map.items()):
        if len(idxs) < 2:
            continue
        w_low_arr = lows[idxs]
        w_high_arr = highs[idxs]
        li = idxs[int(np.argmin(w_low_arr))]
        hi = idxs[int(np.argmax(w_high_arr))]
        wl = float(lows[li])
        wh = float(highs[hi])
        sw_pct = ((wh - wl) / wl * 100.0) if wl > 0 else 0.0
        first_idx = idxs[0]
        last_idx = idxs[-1]
        base_c = float(closes[first_idx - 1]) if first_idx > 0 else float(opens[first_idx])
        ret_pct = ((float(closes[last_idx]) - base_c) / base_c * 100.0) if base_c > 0 else 0.0
        weekly_rows.append(
            {
                "year": dates[first_idx].year,
                "week_start": date_strs[first_idx],
                "week_end": date_strs[last_idx],
                "week_low": round(wl, 2),
                "low_date": date_strs[li],
                "week_high": round(wh, 2),
                "high_date": date_strs[hi],
                "swing_pct": round(sw_pct, 2),
                "swing_inr": round(current_price * sw_pct / 100.0, 2),
                "close_return_pct": round(ret_pct, 2),
            }
        )

    swings = np.array([w["swing_pct"] for w in weekly_rows], dtype=float) if weekly_rows else np.array([], dtype=float)
    n_weeks = int(len(swings))

    def _hit_entry(threshold_pct: float, label: str) -> dict[str, Any]:
        if n_weeks == 0:
            return {"label": label, "threshold_pct": threshold_pct, "hits": 0, "total": 0, "rate_pct": 0.0}
        hits = int(np.sum(swings >= threshold_pct))
        return {
            "label": label,
            "threshold_pct": round(float(threshold_pct), 2),
            "threshold_inr": round(current_price * float(threshold_pct) / 100.0, 1),
            "hits": hits,
            "total": n_weeks,
            "rate_pct": round(hits / n_weeks * 100.0, 1),
        }

    hit_rates = [
        _hit_entry(5.0, "≥ 5% Week"),
        _hit_entry(7.0, "≥ 7% Week"),
        _hit_entry(benchmark_5d_pct, f"≥ 1Y Med ({benchmark_5d_pct:.2f}%)"),
        _hit_entry(10.0, "≥ 10% Week"),
        _hit_entry(15.0, "≥ 15% Week"),
    ]

    # Year-by-year summary
    by_year_bars: dict[int, list[int]] = defaultdict(list)
    for i, ts in enumerate(dates):
        by_year_bars[ts.year].append(i)
    by_year_weeks: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for w in weekly_rows:
        by_year_weeks[int(w["year"])].append(w)

    yearly_breakdown: list[dict[str, Any]] = []
    for yr in sorted(by_year_bars.keys(), reverse=True):
        y_idxs = by_year_bars[yr]
        y_li = y_idxs[int(np.argmin(lows[y_idxs]))]
        y_hi = y_idxs[int(np.argmax(highs[y_idxs]))]
        y_low = float(lows[y_li])
        y_high = float(highs[y_hi])
        y_start_c = float(closes[y_idxs[0]])
        y_end_c = float(closes[y_idxs[-1]])
        y_ret = ((y_end_c - y_start_c) / y_start_c * 100.0) if y_start_c > 0 else 0.0
        yw = by_year_weeks.get(yr, [])
        ysw = np.array([x["swing_pct"] for x in yw], dtype=float) if yw else np.array([], dtype=float)
        yr_med = round(float(np.median(ysw)), 2) if len(ysw) else 0.0
        yearly_breakdown.append(
            {
                "year": yr,
                "trading_days": len(y_idxs),
                "weeks_count": len(yw),
                "year_low": round(y_low, 2),
                "low_date": date_strs[y_li],
                "year_high": round(y_high, 2),
                "high_date": date_strs[y_hi],
                "year_return_pct": round(y_ret, 2),
                "med_week_swing_pct": yr_med,
                "med_week_swing_inr": round(current_price * yr_med / 100.0, 2),
                "hit_7pct_rate": round(float(np.mean(ysw >= 7.0) * 100.0), 1) if len(ysw) else 0.0,
                "hit_10pct_rate": round(float(np.mean(ysw >= 10.0) * 100.0), 1) if len(ysw) else 0.0,
                "hit_bench_rate": round(float(np.mean(ysw >= benchmark_5d_pct) * 100.0), 1) if len(ysw) else 0.0,
            }
        )

    def _pct_val(q: float) -> float:
        return round(float(np.percentile(swings, q)), 2) if n_weeks else 0.0

    p25 = _pct_val(25)
    med = _pct_val(50)
    avg = round(float(np.mean(swings)), 2) if n_weeks else 0.0
    p75 = _pct_val(75)

    n_bars = len(dates)
    step = max(1, n_bars // 220)
    sampled_idxs = list(range(0, n_bars, step))
    if sampled_idxs[-1] != n_bars - 1:
        sampled_idxs.append(n_bars - 1)
    price_series = [
        {"d": date_strs[i], "c": round(float(closes[i]), 2), "x": round(i / max(1, n_bars - 1), 5)}
        for i in sampled_idxs
    ]

    zigzag = {str(t): _compute_zigzag_series(date_strs, highs, lows, t) for t in (5, 7, 10, 15)}

    return {
        "start_date": date_strs[0],
        "end_date": date_strs[-1],
        "bars": len(dates),
        "weeks_count": n_weeks,
        "period_extremes": {
            "low_price": low_price,
            "low_date": low_date,
            "pct_above_low": pct_above_low,
            "inr_above_low": inr_above_low,
            "high_price": high_price,
            "high_date": high_date,
            "pct_below_high": pct_below_high,
            "inr_below_high": inr_below_high,
            "position_in_range_pct": pos_in_range,
        },
        "weekly_accuracy": {
            "min_pct": round(float(np.min(swings)), 2) if n_weeks else 0.0,
            "p25_pct": p25,
            "p25_inr": round(current_price * p25 / 100.0, 2),
            "median_pct": med,
            "median_inr": round(current_price * med / 100.0, 2),
            "avg_pct": avg,
            "avg_inr": round(current_price * avg / 100.0, 2),
            "p75_pct": p75,
            "p75_inr": round(current_price * p75 / 100.0, 2),
            "max_pct": round(float(np.max(swings)), 2) if n_weeks else 0.0,
            "hit_rates": hit_rates,
        },
        "price_series": price_series,
        "zigzag": zigzag,
        "yearly_breakdown": yearly_breakdown,
        "recent_weeks": list(reversed(weekly_rows[-24:])),
    }


def _compute_causal_regime_and_confluence(
    past_df: pd.DataFrame,
    nifty_slice: Optional[pd.DataFrame],
    sr_data: dict[str, Any],
) -> dict[str, Any]:
    """Compute zero-lookahead Nifty regime, ATR-adaptive ZigZag scale, Mansfield RS & volume flow."""
    closes = past_df["Close"].to_numpy(dtype=float)
    highs = past_df["High"].to_numpy(dtype=float)
    lows = past_df["Low"].to_numpy(dtype=float)
    vols = past_df["Volume"].to_numpy(dtype=float) if "Volume" in past_df.columns else np.zeros(len(closes), dtype=float)
    n = len(closes)
    px = float(closes[-1]) if n > 0 else 1.0

    # ATR14 %
    atr14_pct = 2.5
    if n >= 15:
        tr = np.maximum(
            highs[1:] - lows[1:],
            np.maximum(np.abs(highs[1:] - closes[:-1]), np.abs(lows[1:] - closes[:-1])),
        )
        atr14_pct = round(float(np.mean(tr[-14:]) / max(px, 1e-6) * 100.0), 2)

    if atr14_pct < 2.6:
        zz_scale = "5"
    elif atr14_pct < 4.0:
        zz_scale = "7"
    elif atr14_pct < 5.6:
        zz_scale = "10"
    else:
        zz_scale = "15"

    # Nifty 50 causal regime
    regime = "SIDEWAYS"
    rs_20_pct = 0.0
    rs_60_pct = 0.0
    stk_ret20 = ((closes[-1] / closes[-21]) - 1.0) * 100.0 if n > 21 and closes[-21] > 0 else 0.0
    stk_ret60 = ((closes[-1] / closes[-61]) - 1.0) * 100.0 if n > 61 and closes[-61] > 0 else 0.0
    if nifty_slice is not None and len(nifty_slice) >= 65:
        nc = nifty_slice["Close"].to_numpy(dtype=float)
        nc = nc[np.isfinite(nc) & (nc > 0)]
        if len(nc) >= 65:
            n_px = float(nc[-1])
            sma50 = float(np.mean(nc[-50:]))
            sma200 = float(np.mean(nc[-200:])) if len(nc) >= 200 else sma50
            rets20 = np.diff(nc[-21:]) / nc[-21:-1]
            vol20 = float(np.std(rets20))
            base_rets = np.diff(nc[-121:]) / nc[-121:-1] if len(nc) >= 121 else rets20
            vol_base = float(np.std(base_rets)) or vol20
            if vol20 > vol_base * 1.45:
                regime = "HIGH_VOL"
            elif n_px > sma50 > sma200:
                regime = "BULL"
            elif n_px < sma50 < sma200:
                regime = "BEAR"
            mkt_r20 = ((nc[-1] / nc[-21]) - 1.0) * 100.0
            mkt_r60 = ((nc[-1] / nc[-61]) - 1.0) * 100.0
            rs_20_pct = round(stk_ret20 - mkt_r20, 2)
            rs_60_pct = round(stk_ret60 - mkt_r60, 2)

    # Chaikin Money Flow (20d) & OBV slope (10d)
    cmf_20 = 0.0
    obv_up = False
    if n >= 25 and float(np.sum(vols[-20:])) > 0:
        span = np.maximum(highs[-20:] - lows[-20:], 1e-9)
        mfm = ((closes[-20:] - lows[-20:]) - (highs[-20:] - closes[-20:])) / span
        cmf_20 = round(float(np.sum(mfm * vols[-20:]) / np.sum(vols[-20:])), 3)
        obv_step = np.where(np.diff(closes[-11:]) >= 0, vols[-10:], -vols[-10:])
        obv_up = float(np.sum(obv_step)) > 0

    # Bollinger squeeze & SMA20 ATR extension
    sma20 = float(np.mean(closes[-20:])) if n >= 20 else px
    atr_abs = px * atr14_pct / 100.0
    ext_atr = round((px - sma20) / max(atr_abs, 1e-6), 2)
    bb_squeeze = False
    if n >= 60:
        stds = [float(np.std(closes[k - 19 : k + 1])) for k in range(n - 40, n)]
        cur_std = float(np.std(closes[-20:]))
        if stds and cur_std < float(np.mean(stds)) * 0.85:
            bb_squeeze = True

    vp = sr_data.get("volume_profile") or {}
    return {
        "atr14_pct": atr14_pct,
        "zz_scale": zz_scale,
        "regime": regime,
        "rs_20_pct": rs_20_pct,
        "rs_60_pct": rs_60_pct,
        "cmf_20": cmf_20,
        "obv_up": obv_up,
        "ext_atr": ext_atr,
        "bb_squeeze": bb_squeeze,
        "vp_poc": float(vp.get("poc") or 0.0),
        "vp_vah": float(vp.get("vah") or 0.0),
        "vp_val": float(vp.get("val") or 0.0),
    }


def _compute_legacy_swing_projection(
    zz_7: dict[str, Any],
    tech: dict[str, Any],
    sr_data: dict[str, Any],
    pivots_daily: dict[str, Any],
    current_price: float,
    bars_total: int,
) -> dict[str, Any]:
    """Original rule-based v1 heuristic (retained solely for Before-vs-After walk-forward benchmarking)."""
    zz_pivots = zz_7.get("pivots") or []
    zz_sum = zz_7.get("summary") or {}
    avg_up_pct = max(3.5, float(zz_sum.get("avg_up_pct") or 8.0))
    avg_down_pct = min(-3.5, float(zz_sum.get("avg_down_pct") or -7.0))

    leg_state = "NEUTRAL"
    anchor_type = "LOW"
    anchor_price = current_price
    if len(zz_pivots) >= 2:
        pv_use = zz_pivots[-2] if zz_pivots[-1].get("forming") else zz_pivots[-1]
        anchor_type = str(pv_use.get("type") or "LOW")
        anchor_price = float(pv_use.get("price") or current_price)
        leg_state = "UP_FROM_LOW" if anchor_type == "LOW" else "PULLBACK_FROM_HIGH"
    cur_move_pct = ((current_price - anchor_price) / anchor_price * 100.0) if anchor_price > 0 else 0.0

    supports = sr_data.get("supports") or []
    resistances = sr_data.get("resistances") or []
    s1 = supports[0] if supports else None
    r1 = resistances[0] if resistances else None
    tp = tech.get("trade_plan") or {}
    atr_sl = float(tp.get("sl_2atr") or (current_price * 0.94))
    atr_t1 = float(tp.get("target_1") or (current_price * 1.07))

    zz_top = anchor_price * (1.0 + avg_up_pct / 100.0) if anchor_type == "LOW" else current_price * (1.0 + avg_up_pct / 100.0)
    if zz_top <= current_price * 1.015:
        zz_top = current_price * (1.0 + min(15.0, avg_up_pct * 0.65) / 100.0)
    r1_lvl = float(r1["level"]) if r1 and float(r1.get("level") or 0) > current_price * 1.005 else 0.0
    piv_r1 = float(pivots_daily.get("r1") or 0.0)
    top_c = [v for v in (zz_top, r1_lvl, atr_t1, piv_r1 if piv_r1 > current_price * 1.005 else 0.0) if v > current_price] or [current_price * (1.0 + avg_up_pct / 100.0)]

    zz_bot = anchor_price * (1.0 + avg_down_pct / 100.0) if anchor_type == "HIGH" else current_price * (1.0 + avg_down_pct / 100.0)
    if zz_bot >= current_price * 0.985:
        zz_bot = current_price * (1.0 + max(-15.0, avg_down_pct * 0.65) / 100.0)
    s1_lvl = float(s1["level"]) if s1 and 0 < float(s1.get("level") or 0) < current_price * 0.995 else 0.0
    piv_s1 = float(pivots_daily.get("s1") or 0.0)
    bot_c = [v for v in (zz_bot, s1_lvl, atr_sl, piv_s1 if 0 < piv_s1 < current_price * 0.995 else 0.0) if 0 < v < current_price] or [current_price * (1.0 + avg_down_pct / 100.0)]

    score = int(tech.get("score") or 50)
    rsi_val = float((tech.get("rsi") or {}).get("value") or 50.0)
    st_sig = str((tech.get("supertrend") or {}).get("signal") or "NEUTRAL")
    if leg_state == "PULLBACK_FROM_HIGH" and rsi_val <= 42 and (s1_lvl > 0 and (current_price - s1_lvl) / current_price <= 0.04):
        bias = "BOUNCE_ZONE"
    elif leg_state == "UP_FROM_LOW" and (cur_move_pct >= avg_up_pct * 0.95 or rsi_val >= 68):
        bias = "PULLBACK_RISK"
    elif score >= 60 and st_sig == "BUY" and rsi_val < 68:
        bias = "BULLISH_UP_SWING"
    elif score <= 42 or st_sig == "SELL":
        bias = "BEARISH_PULLBACK"
    else:
        bias = "RANGE_BOUND"

    return {
        "bias": bias,
        "top_low": round(min(top_c), 2),
        "top_mid": round(float(np.median(top_c)), 2),
        "bot_high": round(max(bot_c), 2),
        "bot_low": round(min(min(bot_c), max(bot_c) * 0.985), 2),
        "bot_mid": round(float(np.median(bot_c)), 2),
    }


def _compute_next_swing_projection(
    horizon_stats: dict[str, Any],
    tech: dict[str, Any],
    sr_data: dict[str, Any],
    pivots_daily: dict[str, Any],
    current_price: float,
    *,
    confluence: Optional[dict[str, Any]] = None,
    ml_point: Optional[dict[str, Any]] = None,
    delivery_data: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Blend LightGBM Quantiles + Regime-Weighted ATR-Adaptive ZigZag + S/R + Delivery/RS confluence."""
    conf = confluence or {}
    zz_map = horizon_stats.get("zigzag") or {}
    zz_scale = str(conf.get("zz_scale") or "7")
    zz = zz_map.get(zz_scale) or zz_map.get("7") or {}
    zz_pivots = zz.get("pivots") or []
    zz_sum = zz.get("summary") or {}
    bars_total = int(horizon_stats.get("bars") or 250)
    regime = str(conf.get("regime") or "SIDEWAYS")

    # Use robust medians (not outlier means) scaled by causal Nifty volatility regime
    reg_up_mult = 1.08 if regime == "BULL" else (0.88 if regime in ("BEAR", "HIGH_VOL") else 1.0)
    reg_dn_mult = 0.92 if regime == "BULL" else (1.22 if regime in ("BEAR", "HIGH_VOL") else 1.0)
    raw_up = float(zz_sum.get("med_up_pct") or zz_sum.get("avg_up_pct") or 8.0)
    raw_dn = float(zz_sum.get("med_down_pct") or zz_sum.get("avg_down_pct") or -7.0)
    avg_up_pct = max(3.5, raw_up * reg_up_mult)
    avg_down_pct = min(-3.0, raw_dn * reg_dn_mult)
    avg_up_days = max(3, int(round(float(zz_sum.get("avg_up_days") or 12))))
    avg_dn_days = max(3, int(round(float(zz_sum.get("avg_down_days") or 10))))

    leg_state = "NEUTRAL"
    anchor_type = "LOW"
    anchor_price = current_price
    anchor_date = horizon_stats.get("end_date") or ""
    days_in_leg = 0
    if len(zz_pivots) >= 2:
        last_pv = zz_pivots[-1]
        prev_pv = zz_pivots[-2]
        pv_use = prev_pv if last_pv.get("forming") else last_pv
        anchor_type = str(pv_use.get("type") or "LOW")
        anchor_price = float(pv_use.get("price") or current_price)
        anchor_date = str(pv_use.get("date") or "")
        days_in_leg = max(1, int(round((1.0 - float(pv_use.get("x") or 0.0)) * bars_total)))
        leg_state = "UP_FROM_LOW" if anchor_type == "LOW" else "PULLBACK_FROM_HIGH"

    cur_move_pct = round(((current_price - anchor_price) / anchor_price * 100.0) if anchor_price > 0 else 0.0, 2)

    supports = sr_data.get("supports") or []
    resistances = sr_data.get("resistances") or []
    s1 = supports[0] if supports else None
    s2 = supports[1] if len(supports) > 1 else None
    r1 = resistances[0] if resistances else None
    r2 = resistances[1] if len(resistances) > 1 else None

    tp = tech.get("trade_plan") or {}
    atr_sl = float(tp.get("sl_2atr") or (current_price * 0.94))
    atr_t1 = float(tp.get("target_1") or (current_price * 1.07))

    zz_top_from_anchor = anchor_price * (1.0 + avg_up_pct / 100.0) if anchor_type == "LOW" else current_price * (1.0 + avg_up_pct / 100.0)
    if zz_top_from_anchor <= current_price * 1.015:
        zz_top_from_anchor = current_price * (1.0 + min(15.0, avg_up_pct * 0.65) / 100.0)

    r1_lvl = float(r1["level"]) if r1 and float(r1.get("level") or 0) > current_price * 1.005 else 0.0
    r2_lvl = float(r2["level"]) if r2 and float(r2.get("level") or 0) > current_price * 1.01 else 0.0
    piv_r1 = float(pivots_daily.get("r1") or 0.0)
    vp_vah = float(conf.get("vp_vah") or 0.0)

    top_candidates = [
        v
        for v in (
            zz_top_from_anchor,
            r1_lvl,
            atr_t1,
            piv_r1 if piv_r1 > current_price * 1.005 else 0.0,
            vp_vah if vp_vah > current_price * 1.008 else 0.0,
        )
        if v > current_price
    ]
    if ml_point and ml_point.get("q_top_mid", 0) > current_price:
        # Weight LightGBM Quantile P50 strongly (2 entries) alongside structural R1/ATR/ZigZag
        top_candidates.extend([float(ml_point["q_top_mid"]), float(ml_point["q_top_mid"])])
    if not top_candidates:
        top_candidates = [current_price * (1.0 + avg_up_pct / 100.0)]

    next_top_mid = round(float(np.median(top_candidates)), 2)
    next_top_low = round(
        min(top_candidates)
        if not (ml_point and ml_point.get("q_top_low", 0) > current_price)
        else 0.5 * min(top_candidates) + 0.5 * float(ml_point["q_top_low"]),
        2,
    )
    next_top_high = round(
        max(max(top_candidates), next_top_low * 1.015)
        if not (ml_point and ml_point.get("q_top_high", 0) > next_top_mid)
        else 0.5 * max(top_candidates) + 0.5 * float(ml_point["q_top_high"]),
        2,
    )
    if next_top_low >= next_top_mid:
        next_top_low = round(next_top_mid * 0.985, 2)
    if next_top_high <= next_top_mid:
        next_top_high = round(next_top_mid * 1.015, 2)

    zz_bot_from_anchor = anchor_price * (1.0 + avg_down_pct / 100.0) if anchor_type == "HIGH" else current_price * (1.0 + avg_down_pct / 100.0)
    if zz_bot_from_anchor >= current_price * 0.985:
        zz_bot_from_anchor = current_price * (1.0 + max(-15.0, avg_down_pct * 0.65) / 100.0)

    s1_lvl = float(s1["level"]) if s1 and 0 < float(s1.get("level") or 0) < current_price * 0.995 else 0.0
    s2_lvl = float(s2["level"]) if s2 and 0 < float(s2.get("level") or 0) < current_price * 0.99 else 0.0
    piv_s1 = float(pivots_daily.get("s1") or 0.0)
    vp_val = float(conf.get("vp_val") or 0.0)
    vp_poc = float(conf.get("vp_poc") or 0.0)

    bot_candidates = [
        v
        for v in (
            zz_bot_from_anchor,
            s1_lvl,
            atr_sl,
            piv_s1 if 0 < piv_s1 < current_price * 0.995 else 0.0,
            vp_val if 0 < vp_val < current_price * 0.992 else 0.0,
            vp_poc if 0 < vp_poc < current_price * 0.99 else 0.0,
        )
        if 0 < v < current_price
    ]
    if ml_point and 0 < ml_point.get("q_bot_mid", 0) < current_price:
        bot_candidates.extend([float(ml_point["q_bot_mid"]), float(ml_point["q_bot_mid"])])
    if not bot_candidates:
        bot_candidates = [current_price * (1.0 + avg_down_pct / 100.0)]

    next_bot_mid = round(float(np.median(bot_candidates)), 2)
    next_bot_high = round(
        max(bot_candidates)
        if not (ml_point and 0 < ml_point.get("q_bot_high", 0) < current_price)
        else 0.5 * max(bot_candidates) + 0.5 * float(ml_point["q_bot_high"]),
        2,
    )
    next_bot_low = round(
        min(min(bot_candidates), next_bot_high * 0.985)
        if not (ml_point and 0 < ml_point.get("q_bot_low", 0) < next_bot_mid)
        else 0.5 * min(bot_candidates) + 0.5 * float(ml_point["q_bot_low"]),
        2,
    )
    if next_bot_high <= next_bot_mid:
        next_bot_high = round(min(current_price * 0.995, next_bot_mid * 1.015), 2)
    if next_bot_low >= next_bot_mid:
        next_bot_low = round(next_bot_mid * 0.985, 2)

    score = int(tech.get("score") or 50)
    rsi_val = float((tech.get("rsi") or {}).get("value") or 50.0)
    rev_prob = float(tech.get("reversal_prob") or 0.0)
    st_sig = str((tech.get("supertrend") or {}).get("signal") or "NEUTRAL")
    macd_sig = str((tech.get("macd") or {}).get("signal") or "NEUTRAL")
    adx_val = float((tech.get("adx") or {}).get("value") or 20.0)

    # Multi-factor causal probability blend: ZigZag swing cycle + S/R + Technicals + RS/CMF + centered LightGBM
    factor_score = 50.0
    signals_triggered: list[str] = [f"Regime: {regime}", f"ATR-ZigZag {zz_scale}%"]
    if st_sig == "BUY":
        factor_score += 7.5
    elif st_sig == "SELL":
        factor_score -= 7.5
    factor_score += max(-10.0, min(10.0, (score - 50) * 0.25))

    # Swing cycle exhaustion / bounce zones (crucial for daily equity mean-reversion!)
    near_s1 = s1_lvl > 0 and (current_price - s1_lvl) / max(current_price, 1e-6) <= 0.045
    near_r1 = r1_lvl > 0 and (r1_lvl - current_price) / max(current_price, 1e-6) <= 0.03
    if leg_state == "PULLBACK_FROM_HIGH" and rsi_val <= 44 and (near_s1 or abs(cur_move_pct) >= abs(avg_down_pct) * 0.8):
        factor_score += 14.0
        signals_triggered.append("Support Bounce Setup")
    elif leg_state == "UP_FROM_LOW" and (cur_move_pct >= avg_up_pct * 0.92 or rsi_val >= 67):
        factor_score -= 16.0
        signals_triggered.append(f"Cycle Extended (+{cur_move_pct:.1f}% vs med +{avg_up_pct:.1f}%)")
    elif near_r1 and rsi_val >= 62:
        factor_score -= 7.0
        signals_triggered.append("Near Resistance R1")

    rs20 = float(conf.get("rs_20_pct") or 0.0)
    if rs20 >= 2.5:
        factor_score += 4.5
        signals_triggered.append(f"RS vs Nifty +{rs20:.1f}%")
    elif rs20 <= -2.5:
        factor_score -= 4.5
        signals_triggered.append(f"RS Lag {rs20:.1f}%")

    cmf20 = float(conf.get("cmf_20") or 0.0)
    if cmf20 >= 0.08:
        factor_score += 3.5
        signals_triggered.append("CMF Accumulation")
    elif cmf20 <= -0.08:
        factor_score -= 3.5
        signals_triggered.append("CMF Distribution")

    if conf.get("obv_up"):
        factor_score += 2.0
    if conf.get("bb_squeeze"):
        signals_triggered.append("BB Squeeze")

    if delivery_data and float(delivery_data.get("delivery_pct") or 0) >= 55.0:
        factor_score += 3.0 if st_sig == "BUY" else -1.5
        signals_triggered.append(f"Delivery {float(delivery_data['delivery_pct']):.0f}%")

    factor_prob = max(20.0, min(80.0, factor_score))
    if ml_point:
        p20 = float(ml_point.get("prob_up_20d") or 45.5)
        ptb = float(ml_point.get("prob_tb_bull") or 37.6)
        signals_triggered.insert(0, f"LGBM 20D Up {p20:.0f}% · TB +2ATR {ptb:.0f}%")
        # Re-center both cross-sectional probabilities on empirical 5Y universe base rates
        p20_centered = max(18.0, min(82.0, 50.0 + (p20 - 45.5) * 1.15))
        tb_centered = max(18.0, min(82.0, 50.0 + (ptb - 37.6) * 1.15))
        ml_centered = 0.60 * p20_centered + 0.40 * tb_centered
        upside_prob = round(0.75 * factor_prob + 0.25 * ml_centered, 1)
    else:
        upside_prob = round(factor_prob, 1)
    upside_prob = max(18.0, min(82.0, upside_prob))
    downside_prob = round(100.0 - upside_prob, 1)

    if leg_state == "PULLBACK_FROM_HIGH" and rsi_val <= 44 and near_s1 and upside_prob >= 53.0:
        bias = "BOUNCE_ZONE"
        conviction = "HIGH UPSIDE EDGE" if upside_prob >= 59.0 else "MODERATE UPSIDE"
        headline = (
            f"Quant Bounce Edge ({upside_prob:.0f}% Up vs {downside_prob:.0f}% Dip · {regime}): "
            f"{abs(cur_move_pct):.1f}% off top near S1 ₹{s1_lvl or next_bot_mid}. Target zone ₹{next_top_low}–₹{next_top_high}."
        )
    elif leg_state == "UP_FROM_LOW" and (cur_move_pct >= avg_up_pct * 0.95 or rsi_val >= 68) and upside_prob < 58.0:
        bias = "PULLBACK_RISK"
        conviction = "HIGH PULLBACK RISK" if upside_prob <= 42.0 else "MODERATE DIP RISK"
        headline = (
            f"Extended Rally (+{cur_move_pct:.1f}% vs +{avg_up_pct:.1f}% · {downside_prob:.0f}% Dip Odds · {regime}): "
            f"Watch Support zone ₹{next_bot_low}–₹{next_bot_high} or breakout past ₹{r1_lvl or next_top_mid}."
        )
    elif upside_prob >= 57.5 and st_sig == "BUY" and rsi_val < 68:
        bias = "BULLISH_UP_SWING"
        conviction = "HIGH UPSIDE EDGE" if upside_prob >= 61.5 else "MODERATE UPSIDE"
        headline = (
            f"Calibrated Upside Edge ({upside_prob:.0f}% Up vs {downside_prob:.0f}% Dip · {regime}): "
            f"Favors push toward ₹{next_top_low}–₹{next_top_high}, with Support at ₹{s1_lvl or next_bot_mid}."
        )
    elif upside_prob <= 42.5 or (score <= 40 and st_sig == "SELL" and not near_s1):
        bias = "PULLBACK_RISK" if leg_state == "UP_FROM_LOW" else "BEARISH_PULLBACK"
        conviction = "HIGH PULLBACK RISK" if upside_prob <= 38.5 else "MODERATE DIP RISK"
        headline = (
            f"Elevated Pullback Odds ({downside_prob:.0f}% Dip vs {upside_prob:.0f}% Up · {regime}): "
            f"Watch Support zone ₹{next_bot_low}–₹{next_bot_high} before chasing upside past ₹{r1_lvl or next_top_mid}."
        )
    else:
        bias = "RANGE_BOUND"
        conviction = "LOW EDGE / CHOP"
        headline = (
            f"Balanced / Low Directional Edge ({upside_prob:.0f}% Up vs {downside_prob:.0f}% Dip · {regime}): "
            f"Signals mixed — expect oscillation between ₹{next_bot_mid} and ₹{next_top_mid}."
        )

    eta_up_days = max(2, avg_up_days - (days_in_leg if leg_state == "UP_FROM_LOW" else 0))
    eta_dn_days = max(2, avg_dn_days - (days_in_leg if leg_state == "PULLBACK_FROM_HIGH" else 0))

    return {
        "bias": bias,
        "conviction_tier": conviction,
        "upside_prob_pct": upside_prob,
        "downside_prob_pct": downside_prob,
        "tb_bull_prob_pct": ml_point.get("prob_tb_bull") if ml_point else None,
        "ml_used": bool(ml_point),
        "oos_fold_verified": bool(ml_point and ml_point.get("oos_fold_verified")),
        "regime": regime,
        "active_zigzag_pct": zz_scale,
        "confluence_signals": signals_triggered[:6],
        "headline": headline,
        "current_leg": {
            "state": leg_state,
            "anchor_type": anchor_type,
            "anchor_price": round(anchor_price, 2),
            "anchor_date": anchor_date,
            "move_from_anchor_pct": cur_move_pct,
            "days_elapsed": days_in_leg,
        },
        "projected_top": {
            "target_price": next_top_mid,
            "zone_low": next_top_low,
            "zone_high": next_top_high,
            "upside_pct": round((next_top_mid - current_price) / current_price * 100.0, 2),
            "upside_inr": round(next_top_mid - current_price, 2),
            "eta_trading_days": eta_up_days,
            "zigzag_avg_target": round(zz_top_from_anchor, 2),
            "sr_resistance_r1": r1_lvl or None,
            "sr_resistance_r2": r2_lvl or None,
            "atr_target_1": round(atr_t1, 2),
            "lgbm_quantile_mid": ml_point.get("q_top_mid") if ml_point else None,
        },
        "projected_bottom": {
            "target_price": next_bot_mid,
            "zone_low": next_bot_low,
            "zone_high": next_bot_high,
            "downside_pct": round((next_bot_mid - current_price) / current_price * 100.0, 2),
            "downside_inr": round(next_bot_mid - current_price, 2),
            "eta_trading_days": eta_dn_days,
            "zigzag_avg_pullback": round(zz_bot_from_anchor, 2),
            "sr_support_s1": s1_lvl or None,
            "sr_support_s2": s2_lvl or None,
            "atr_stop_2x": round(atr_sl, 2),
            "lgbm_quantile_mid": ml_point.get("q_bot_mid") if ml_point else None,
        },
        "drivers": {
            "score": score,
            "rsi": round(rsi_val, 1),
            "supertrend": st_sig,
            "macd": macd_sig,
            "adx": round(adx_val, 1),
            "reversal_prob": round(rev_prob, 1),
        },
    }


def _eval_bias_match(
    bias: str,
    first_hit: str,
    top_zone_hit: bool,
    bot_zone_hit: bool,
    actual_close_end: float,
    c_now: float,
) -> bool:
    if bias in {"BULLISH_UP_SWING", "BOUNCE_ZONE"}:
        return (first_hit == "TOP_FIRST") or (top_zone_hit and actual_close_end >= c_now)
    if bias in {"PULLBACK_RISK", "BEARISH_PULLBACK"}:
        return (first_hit == "BOTTOM_FIRST") or bot_zone_hit
    return top_zone_hit or bot_zone_hit or abs((actual_close_end - c_now) / max(c_now, 1e-6)) < 0.08


def _run_swing_projection_walkforward(
    clean_df: pd.DataFrame,
    ns_sym: str,
    symbol: str,
    nifty_df: Optional[pd.DataFrame] = None,
) -> list[dict[str, Any]]:
    """Evaluate zero-lookahead walk-forward Predicted vs Actual outcomes (Upgraded Quant/ML vs Legacy v1)."""
    n = len(clean_df)
    if n < 150:
        return []

    try:
        from aquapro.indicators import TechnicalEngine
        from backend.sr_engine import canonical_daily_pivots, compute_support_resistance_zones
    except Exception:
        return []

    try:
        from backend.swing_ml import predict_causal_swing_point
    except Exception:
        predict_causal_swing_point = None  # type: ignore[assignment]

    tech_engine = TechnicalEngine()
    all_dates = [pd.Timestamp(d).tz_localize(None).strftime("%Y-%m-%d") for d in clean_df.index]
    all_highs = clean_df["High"].to_numpy(dtype=float)
    all_lows = clean_df["Low"].to_numpy(dtype=float)
    all_closes = clean_df["Close"].to_numpy(dtype=float)
    all_vols = clean_df["Volume"].to_numpy(dtype=float) if "Volume" in clean_df.columns else np.zeros(n, dtype=float)

    lookback_bars = 252
    forward_bars = 20
    start_t = min(max(120, n // 5), n - forward_bars - 1)
    end_t = n - forward_bars - 1
    if end_t < start_t:
        return []

    stride = 15 if (end_t - start_t) > 150 else 10
    rows: list[dict[str, Any]] = []

    for t in range(start_t, end_t + 1, stride):
        p_start = max(0, t - lookback_bars)
        past_df = clean_df.iloc[p_start : t + 1]
        if len(past_df) < 60:
            continue

        c_now = round(float(all_closes[t]), 2)
        past_dates = all_dates[p_start : t + 1]
        hi_slice = all_highs[p_start : t + 1]
        lo_slice = all_lows[p_start : t + 1]
        cl_slice = all_closes[p_start : t + 1]
        vo_slice = all_vols[p_start : t + 1]
        zz_map = {str(th): _compute_zigzag_series(past_dates, hi_slice, lo_slice, float(th)) for th in (5, 7, 10, 15)}

        nifty_slice = None
        if nifty_df is not None and not nifty_df.empty:
            nifty_slice = nifty_df[nifty_df.index <= clean_df.index[t]]

        try:
            tech_eval = tech_engine.compute(past_df, symbol=symbol)
            piv_t, _, _ = canonical_daily_pivots(ns_sym, daily_hist=past_df)
            piv_t = piv_t or {}
            sr_t = compute_support_resistance_zones(past_df, n_levels=3, pivots=piv_t)
        except Exception:
            continue

        conf_t = _compute_causal_regime_and_confluence(past_df, nifty_slice, sr_t)
        ml_pt = None
        if predict_causal_swing_point is not None:
            try:
                ml_pt = predict_causal_swing_point(
                    hi_slice,
                    lo_slice,
                    cl_slice,
                    vo_slice,
                    past_dates,
                    as_of_date=all_dates[t],
                )
            except Exception:
                ml_pt = None

        legacy_proj = _compute_legacy_swing_projection(
            zz_map["7"],
            tech=tech_eval,
            sr_data=sr_t,
            pivots_daily=piv_t,
            current_price=c_now,
            bars_total=len(past_df),
        )
        proj = _compute_next_swing_projection(
            {"bars": len(past_df), "end_date": past_dates[-1], "zigzag": zz_map},
            tech=tech_eval,
            sr_data=sr_t,
            pivots_daily=piv_t,
            current_price=c_now,
            confluence=conf_t,
            ml_point=ml_pt,
        )

        pt = proj["projected_top"]
        pb = proj["projected_bottom"]
        pred_top = float(pt["target_price"])
        pred_top_zone_low = float(pt["zone_low"])
        pred_bot = float(pb["target_price"])
        pred_bot_zone_high = float(pb["zone_high"])
        pred_bot_zone_low = float(pb["zone_low"])

        f_hi = all_highs[t + 1 : t + 1 + forward_bars]
        f_lo = all_lows[t + 1 : t + 1 + forward_bars]
        f_cl = all_closes[t + 1 : t + 1 + forward_bars]
        actual_high = round(float(np.max(f_hi)), 2)
        actual_low = round(float(np.min(f_lo)), 2)
        actual_close_end = round(float(f_cl[-1]), 2)

        def _first_hit(t_px: float, b_px: float) -> tuple[str, int | None]:
            for k in range(len(f_hi)):
                hit_top_k = float(f_hi[k]) >= t_px
                hit_bot_k = float(f_lo[k]) <= b_px
                if hit_top_k and hit_bot_k:
                    return ("TOP_FIRST" if float(f_cl[k]) >= c_now else "BOTTOM_FIRST"), k + 1
                if hit_top_k:
                    return "TOP_FIRST", k + 1
                if hit_bot_k:
                    return "BOTTOM_FIRST", k + 1
            return "NEITHER", None

        first_hit, first_hit_days = _first_hit(pred_top, pred_bot)
        top_zone_hit = actual_high >= pred_top_zone_low
        top_mid_hit = actual_high >= pred_top
        bot_zone_hit = actual_low <= pred_bot_zone_high
        support_held = actual_low >= (pred_bot_zone_low * 0.985)
        bias = proj["bias"]
        bias_matched = _eval_bias_match(bias, first_hit, top_zone_hit, bot_zone_hit, actual_close_end, c_now)

        # Apples-to-apples Legacy v1 evaluation on the exact same checkpoint
        leg_fh, _ = _first_hit(legacy_proj["top_mid"], legacy_proj["bot_mid"])
        leg_top_zh = actual_high >= legacy_proj["top_low"]
        leg_bot_zh = actual_low <= legacy_proj["bot_high"]
        leg_sup_held = actual_low >= (legacy_proj["bot_low"] * 0.985)
        leg_bias_ok = _eval_bias_match(legacy_proj["bias"], leg_fh, leg_top_zh, leg_bot_zh, actual_close_end, c_now)
        leg_top_err = round((actual_high - legacy_proj["top_mid"]) / legacy_proj["top_mid"] * 100.0, 2) if legacy_proj["top_mid"] > 0 else 0.0
        leg_bot_err = round((actual_low - legacy_proj["bot_mid"]) / legacy_proj["bot_mid"] * 100.0, 2) if legacy_proj["bot_mid"] > 0 else 0.0

        primary_is_up = float(proj.get("upside_prob_pct") or 50.0) >= 50.0
        rows.append(
            {
                "idx": t,
                "date": all_dates[t],
                "price": c_now,
                "bias": bias,
                "conviction_tier": proj.get("conviction_tier"),
                "upside_prob_pct": proj.get("upside_prob_pct"),
                "oos_fold_verified": bool(proj.get("oos_fold_verified")),
                "pred_top": pred_top,
                "pred_top_zone": [pt["zone_low"], pt["zone_high"]],
                "pred_bottom": pred_bot,
                "pred_bottom_zone": [pb["zone_low"], pb["zone_high"]],
                "eta_up": int(pt.get("eta_trading_days") or 10),
                "eta_dn": int(pb.get("eta_trading_days") or 10),
                "primary_dir": "PRED_TOP" if primary_is_up else "PRED_BOTTOM",
                "actual_high_20d": actual_high,
                "actual_low_20d": actual_low,
                "actual_close_20d": actual_close_end,
                "actual_ret_20d_pct": round((actual_close_end - c_now) / c_now * 100.0, 2),
                "top_err_pct": round((actual_high - pred_top) / pred_top * 100.0, 2) if pred_top > 0 else 0.0,
                "bottom_err_pct": round((actual_low - pred_bot) / pred_bot * 100.0, 2) if pred_bot > 0 else 0.0,
                "top_zone_hit": bool(top_zone_hit),
                "top_mid_hit": bool(top_mid_hit),
                "bottom_zone_hit": bool(bot_zone_hit),
                "support_held": bool(support_held),
                "first_hit": first_hit,
                "first_hit_days": first_hit_days,
                "bias_matched": bool(bias_matched),
                "legacy_bias_matched": bool(leg_bias_ok),
                "legacy_top_zone_hit": bool(leg_top_zh),
                "legacy_support_held": bool(leg_sup_held),
                "legacy_top_err_pct": leg_top_err,
                "legacy_bottom_err_pct": leg_bot_err,
                "legacy_directional": legacy_proj["bias"] != "RANGE_BOUND",
            }
        )
    return rows


def _summarize_walkforward_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(rows)
    if total == 0:
        return {
            "total_checkpoints": 0,
            "horizon_days": 20,
            "top_zone_hit_rate": 0.0,
            "top_mid_hit_rate": 0.0,
            "bottom_zone_hit_rate": 0.0,
            "support_held_rate": 0.0,
            "bias_accuracy_pct": 0.0,
            "directional_called_count": 0,
            "directional_called_accuracy_pct": 0.0,
            "high_conviction_count": 0,
            "high_conviction_accuracy_pct": 0.0,
            "top_first_count": 0,
            "bottom_first_count": 0,
            "neither_count": 0,
            "mae_top_pct": 0.0,
            "mae_bottom_pct": 0.0,
            "baseline_comparison": None,
            "rows": [],
        }

    top_first = sum(1 for r in rows if r["first_hit"] == "TOP_FIRST")
    bot_first = sum(1 for r in rows if r["first_hit"] == "BOTTOM_FIRST")
    neither = total - top_first - bot_first

    bias_acc = round(sum(1 for r in rows if r["bias_matched"]) / total * 100.0, 1)
    top_zh = round(sum(1 for r in rows if r["top_zone_hit"]) / total * 100.0, 1)
    sup_held = round(sum(1 for r in rows if r["support_held"]) / total * 100.0, 1)
    mae_top = round(float(np.mean([abs(r["top_err_pct"]) for r in rows])), 2)
    mae_bot = round(float(np.mean([abs(r["bottom_err_pct"]) for r in rows])), 2)

    dir_rows = [r for r in rows if r.get("bias") != "RANGE_BOUND"]
    hc_rows = [r for r in rows if r.get("conviction_tier") in {"HIGH UPSIDE EDGE", "HIGH PULLBACK RISK"}]

    leg_bias = round(sum(1 for r in rows if r.get("legacy_bias_matched")) / total * 100.0, 1)
    leg_dir_rows = [r for r in rows if r.get("legacy_directional")]
    leg_dir_acc = round(sum(1 for r in leg_dir_rows if r.get("legacy_bias_matched")) / len(leg_dir_rows) * 100.0, 1) if leg_dir_rows else leg_bias
    leg_top_zh = round(sum(1 for r in rows if r.get("legacy_top_zone_hit")) / total * 100.0, 1)
    leg_sup_held = round(sum(1 for r in rows if r.get("legacy_support_held")) / total * 100.0, 1)
    leg_mae_top = round(float(np.mean([abs(float(r.get("legacy_top_err_pct") or 0.0)) for r in rows])), 2)
    leg_mae_bot = round(float(np.mean([abs(float(r.get("legacy_bottom_err_pct") or 0.0)) for r in rows])), 2)

    dir_acc = round(sum(1 for r in dir_rows if r["bias_matched"]) / len(dir_rows) * 100.0, 1) if dir_rows else bias_acc

    return {
        "total_checkpoints": total,
        "horizon_days": 20,
        "top_zone_hit_rate": top_zh,
        "top_mid_hit_rate": round(sum(1 for r in rows if r["top_mid_hit"]) / total * 100.0, 1),
        "bottom_zone_hit_rate": round(sum(1 for r in rows if r["bottom_zone_hit"]) / total * 100.0, 1),
        "support_held_rate": sup_held,
        "bias_accuracy_pct": bias_acc,
        "directional_called_count": len(dir_rows),
        "directional_called_accuracy_pct": dir_acc,
        "high_conviction_count": len(hc_rows),
        "high_conviction_accuracy_pct": round(sum(1 for r in hc_rows if r["bias_matched"]) / len(hc_rows) * 100.0, 1) if hc_rows else 0.0,
        "oos_ml_checkpoints": sum(1 for r in rows if r.get("oos_fold_verified")),
        "top_first_count": top_first,
        "bottom_first_count": bot_first,
        "neither_count": neither,
        "mae_top_pct": mae_top,
        "mae_bottom_pct": mae_bot,
        "baseline_comparison": {
            "legacy_bias_accuracy_pct": leg_bias,
            "legacy_directional_accuracy_pct": leg_dir_acc,
            "legacy_top_zone_hit_rate": leg_top_zh,
            "legacy_support_held_rate": leg_sup_held,
            "legacy_mae_top_pct": leg_mae_top,
            "legacy_mae_bottom_pct": leg_mae_bot,
            "bias_gain_pct": round(bias_acc - leg_bias, 1),
            "directional_gain_pct": round(dir_acc - leg_dir_acc, 1),
            "mae_top_improvement_pct": round(leg_mae_top - mae_top, 2),
            "mae_bottom_improvement_pct": round(leg_mae_bot - mae_bot, 2),
        },
        "rows": list(reversed(rows[-30:])),
    }


def analyze_symbol_swing_history(symbol: str, force_refresh: bool = False) -> dict[str, Any]:
    """Return 1Y / 2Y / 3Y / 5Y bottoms, peaks, and week-by-week historical swing accuracy for one symbol."""
    clean = str(symbol or "").strip().upper().replace(".NS", "").replace(".BO", "")
    ns_sym = normalize_ticker(clean)
    cache_key = f"swing_history:v6:{clean}"
    if not force_refresh:
        cached = fast_get(cache_key)
        if isinstance(cached, dict) and cached.get("horizons"):
            return cached

    from backend.market_cache import get_history

    df = get_history(ns_sym, period="5y", interval="1d", force_refresh=force_refresh)
    if df is None or df.empty or len(df) < 20:
        return {"error": f"Insufficient multi-year history available for {clean}"}

    clean_df = df.dropna(subset=["Close", "High", "Low"]).copy()
    clean_df = clean_df[(clean_df["Close"] > 0) & (clean_df["High"] >= clean_df["Low"]) & (clean_df["Low"] > 0)]
    if len(clean_df) < 20:
        return {"error": f"Insufficient clean OHLCV bars for {clean}"}

    sector = _build_sector_lookup().get(clean, "")
    current_price = round(float(clean_df["Close"].iloc[-1]), 2)
    idx_naive = pd.DatetimeIndex([pd.Timestamp(x).tz_localize(None) for x in clean_df.index])
    clean_df.index = idx_naive
    latest_dt = idx_naive[-1]

    nifty_df = get_history("^NSEI", period="5y", interval="1d", force_refresh=False)
    if nifty_df is not None and not nifty_df.empty:
        nifty_df = nifty_df.copy()
        nifty_df.index = pd.DatetimeIndex([pd.Timestamp(x).tz_localize(None) for x in nifty_df.index])

    # Compute 1Y rolling 5D swing median as benchmark so UI answers "is this 9.56% 5D swing normal or a fluke?"
    df_1y = clean_df[clean_df.index >= (latest_dt - timedelta(days=366))]
    if len(df_1y) >= 10:
        h1 = df_1y["High"].to_numpy(dtype=float)
        l1 = df_1y["Low"].to_numpy(dtype=float)
        w5_hi = np.lib.stride_tricks.sliding_window_view(h1, 5)
        w5_lo = np.lib.stride_tricks.sliding_window_view(l1, 5)
        bench_5d_pct = round(float(np.median((w5_hi.max(axis=1) - w5_lo.min(axis=1)) / np.maximum(w5_lo.min(axis=1), 1e-6) * 100.0)), 2)
    else:
        bench_5d_pct = 5.0

    # Reuse canonical 1Y technical indicators + multi-swing S/R zones (zero extra network calls)
    tech_input_df = df_1y if len(df_1y) >= 30 else clean_df
    try:
        from aquapro.indicators import TechnicalEngine

        tech_eval = TechnicalEngine().compute(tech_input_df, symbol=clean)
    except Exception:
        tech_eval = {}

    try:
        from backend.sr_engine import canonical_daily_pivots, compute_support_resistance_zones

        pivots_daily, _, _ = canonical_daily_pivots(ns_sym, daily_hist=tech_input_df)
        pivots_daily = pivots_daily or {}
        sr_data = compute_support_resistance_zones(tech_input_df, n_levels=3, pivots=pivots_daily)
    except Exception:
        pivots_daily = {}
        sr_data = {"supports": [], "resistances": [], "volume_profile": {}}

    live_confluence = _compute_causal_regime_and_confluence(clean_df, nifty_df, sr_data)
    live_delivery = None
    try:
        from backend.nse_delivery import get_delivery_metrics

        live_delivery = get_delivery_metrics(clean)
    except Exception:
        live_delivery = None

    live_ml_pt = None
    try:
        from backend.swing_ml import predict_causal_swing_point

        live_ml_pt = predict_causal_swing_point(
            clean_df["High"].to_numpy(dtype=float),
            clean_df["Low"].to_numpy(dtype=float),
            clean_df["Close"].to_numpy(dtype=float),
            clean_df["Volume"].to_numpy(dtype=float) if "Volume" in clean_df.columns else np.zeros(len(clean_df), dtype=float),
            [d.strftime("%Y-%m-%d") for d in clean_df.index],
            as_of_date=None,
        )
    except Exception:
        live_ml_pt = None

    wf_all_rows = _run_swing_projection_walkforward(clean_df, ns_sym=ns_sym, symbol=clean, nifty_df=nifty_df)

    horizons: dict[str, dict[str, Any]] = {}
    for label, days in (("1y", 366), ("2y", 732), ("3y", 1096), ("5y", 1830)):
        sub = clean_df[clean_df.index >= (latest_dt - timedelta(days=days))]
        if len(sub) >= 20:
            h_stats = _build_horizon_swing_stats(sub, current_price=current_price, benchmark_5d_pct=bench_5d_pct)
            h_stats["next_swing_projection"] = _compute_next_swing_projection(
                h_stats,
                tech=tech_eval,
                sr_data=sr_data,
                pivots_daily=pivots_daily,
                current_price=current_price,
                confluence=live_confluence,
                ml_point=live_ml_pt,
                delivery_data=live_delivery,
            )
            start_dt_str = h_stats["start_date"]
            h_wf_rows = [r for r in wf_all_rows if r["date"] >= start_dt_str]
            h_stats["walkforward_backtest"] = _summarize_walkforward_rows(h_wf_rows or wf_all_rows)

            sub_dates = [pd.Timestamp(d).tz_localize(None).strftime("%Y-%m-%d") for d in sub.index]
            date_pos = {d: i for i, d in enumerate(sub_dates)}
            n_sub = max(1, len(sub_dates) - 1)
            pred_zz: list[dict[str, Any]] = []
            for r in h_wf_rows:
                idx_0 = date_pos.get(r["date"])
                if idx_0 is None:
                    continue
                is_top = r["primary_dir"] == "PRED_TOP"
                eta = int(r["eta_up"] if is_top else r["eta_dn"])
                idx_tgt = min(len(sub_dates) - 1, idx_0 + max(3, min(18, eta)))
                pred_val = r["pred_top"] if is_top else r["pred_bottom"]
                pred_zz.append(
                    {
                        "x": round(idx_tgt / n_sub, 5),
                        "date": sub_dates[idx_tgt],
                        "origin_date": r["date"],
                        "price_then": r["price"],
                        "price": pred_val,
                        "type": r["primary_dir"],
                        "bias": r["bias"],
                        "actual_val": r["actual_high_20d"] if is_top else r["actual_low_20d"],
                        "err_pct": r["top_err_pct"] if is_top else r["bottom_err_pct"],
                        "hit": bool(r["top_zone_hit"] if is_top else r["bottom_zone_hit"]),
                    }
                )
            h_stats["predicted_zigzag"] = pred_zz
            horizons[label] = h_stats

    long_key = "5y" if "5y" in horizons else ("3y" if "3y" in horizons else ("2y" if "2y" in horizons else "1y"))
    h_1y = horizons.get("1y", {})
    h_long = horizons.get(long_key, {})
    med_1y = float((h_1y.get("weekly_accuracy") or {}).get("median_pct") or bench_5d_pct)
    med_long = float((h_long.get("weekly_accuracy") or {}).get("median_pct") or med_1y)
    bench_hits = ((h_long.get("weekly_accuracy") or {}).get("hit_rates") or [None, None, {}])[2] or {}
    bench_rate = float(bench_hits.get("rate_pct") or 0.0)
    years_span = round(len(clean_df) / 252.0, 1)

    if med_long > 0 and med_1y >= med_long * 1.25:
        consistency = "ELEVATED_RECENTLY"
        verdict = (
            f"Higher Volatility Recently: Last 1Y median week ({med_1y:.2f}%) is higher than the {long_key.upper()} median "
            f"({med_long:.2f}%). Over {long_key.upper()}, {bench_rate:.0f}% of weeks hit {bench_5d_pct:.2f}%+."
        )
    elif bench_rate >= 35.0:
        consistency = "CONSISTENT"
        verdict = (
            f"Historically Consistent ({years_span}Y data): Weekly swings match long-term behavior — "
            f"{long_key.upper()} median week is {med_long:.2f}% vs 1Y {med_1y:.2f}%, hitting ≥{bench_5d_pct:.2f}% in {bench_rate:.0f}% of weeks."
        )
    else:
        consistency = "MODERATE"
        verdict = (
            f"Moderate Repeatability: {long_key.upper()} median calendar week is {med_long:.2f}% "
            f"(hitting ≥{bench_5d_pct:.2f}% in {bench_rate:.0f}% of weeks)."
        )

    payload = {
        "symbol": clean,
        "sector": sector,
        "current_price": current_price,
        "latest_date": latest_dt.strftime("%Y-%m-%d"),
        "years_available": years_span,
        "benchmark_1y_5d_pct": bench_5d_pct,
        "benchmark_1y_5d_inr": round(current_price * bench_5d_pct / 100.0, 2),
        "consistency": consistency,
        "verdict": verdict,
        "technical_snapshot": {
            "score": int(tech_eval.get("score") or 50),
            "recommendation": tech_eval.get("recommendation") or "HOLD",
            "trend_bias": tech_eval.get("trend_bias") or "SIDEWAYS",
            "reversal_prob": float(tech_eval.get("reversal_prob") or 0.0),
            "rsi": (tech_eval.get("rsi") or {}).get("value"),
            "macd_signal": (tech_eval.get("macd") or {}).get("signal"),
            "supertrend_signal": (tech_eval.get("supertrend") or {}).get("signal"),
            "adx_value": (tech_eval.get("adx") or {}).get("value"),
            "fib_golden": (tech_eval.get("fibonacci") or {}).get("golden_ratio"),
            "atr_pct": (tech_eval.get("atr") or {}).get("atr_pct"),
            "pivots": pivots_daily,
            "supports": (sr_data.get("supports") or [])[:3],
            "resistances": (sr_data.get("resistances") or [])[:3],
            "volume_profile": sr_data.get("volume_profile") or {},
        },
        "horizons": horizons,
    }
    fast_set(cache_key, payload, ttl_seconds=600)
    return payload
