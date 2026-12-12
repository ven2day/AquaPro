"""High-Frequency Swing & Volatility Screener across NSE Cash Universes."""

from __future__ import annotations

from typing import Any

import numpy as np
import orjson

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


def _load_1y_rows_batch(tickers: list[str]) -> dict[str, list]:
    """Load 1y daily OHLCV rows from Redis L2 -> chunked SQLite -> prefetch fallback."""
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
            for i in range(0, len(remaining), 400):
                chunk = remaining[i : i + 400]
                rkeys = [f"aquapro:ohlcv:{scope}:{s}|1y|1d" for s in chunk]
                raws = r.mget(rkeys)
                for sym, raw in zip(chunk, raws):
                    if raw and sym not in rows_by_sym:
                        try:
                            parsed = orjson.loads(raw)
                            if parsed:
                                rows_by_sym[sym] = parsed
                        except Exception:
                            continue
            remaining = [s for s in remaining if s not in rows_by_sym]
    except Exception:
        pass

    if remaining:
        with get_db() as conn:
            for i in range(0, len(remaining), 400):
                chunk = remaining[i : i + 400]
                ph = ",".join("?" for _ in chunk)
                db_rows = conn.execute(
                    f"""SELECT symbol, ohlcv_json FROM market_ohlcv_cache
                        WHERE period = '1y' AND interval = '1d' AND symbol IN ({ph})""",
                    chunk,
                ).fetchall()
                for row in db_rows:
                    sym = str(row["symbol"])
                    if sym not in rows_by_sym and row["ohlcv_json"]:
                        try:
                            parsed = orjson.loads(row["ohlcv_json"])
                            if parsed:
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

    h = np.array([float(r[2]) for r in clean], dtype=float)
    l = np.array([float(r[3]) for r in clean], dtype=float)
    c = np.array([float(r[4]) for r in clean], dtype=float)
    v = np.array([float(r[5] or 0.0) if len(r) > 5 else 0.0 for r in clean], dtype=float)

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
        "tags": tags,
    }


def _compute_all_metrics(universe_key: str, force_refresh: bool = False) -> list[dict[str, Any]]:
    cache_key = f"swing_movers:v1:{universe_key}"
    if not force_refresh:
        cached = fast_get(cache_key)
        if isinstance(cached, list) and cached:
            return cached

    from backend.scanner import UNIVERSES
    from backend.universe_store import resolve_universe_tickers

    tickers = resolve_universe_tickers(universe_key, base_universes=UNIVERSES, default_key=ALL_CSV_SECTORS_SLUG)
    rows_by_sym = _load_1y_rows_batch(tickers)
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
