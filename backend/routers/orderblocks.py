"""Dedicated Order Blocks & Flow Confluence Terminal API (/api/orderblocks).

Combines AquaPro's OHLCV Order Block zones + 70% Value-Area Volume-at-Price
ladders with live DhanHQ v2 depth/VWAP and optional Tredye order-flow ticks
into a standalone endpoint designed for learning and live desk scanning.
"""

from __future__ import annotations

import logging
import math
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Any, Optional

import numpy as np
from fastapi import APIRouter, Query
from pydantic import BaseModel

from backend.brokers.dhan_config import get_dhan_status
from backend.concentration import get_sector_for_ticker
from backend.dhan_intelligence import _build_universe_lookup, _clean_symbol, fetch_quote_depth_map
from backend.market_cache import (
    get_history,
    normalize_yf_symbol,
    prefetch_cached_histories,
    prefetch_histories,
)
from backend.orderblocks import (
    analyze_smc_structure,
    apply_p90_flow_strength,
    compute_setup_score,
    compute_volume_profile_ladder,
    compute_volume_profile_metrics,
    evaluate_flow_confluence,
    locate_actionable_order_block,
)
from backend.scanner import UNIVERSES
from backend.stock_list import NSE_STOCKS
from backend.tredye_client import (
    clear_tredye_config,
    fetch_orderflow_map,
    get_tredye_status,
    save_tredye_config,
)
from backend.universe_store import canonicalize_universe_slug, resolve_universe_tickers
from tradingagents.utils.market_calendar import IST, is_market_open

logger = logging.getLogger("aquapro.orderblocks_router")

router = APIRouter(prefix="/api/orderblocks", tags=["orderblocks"])

_INTERVAL_PERIOD_MAP = {
    "15m": "1mo",
    "1h": "3mo",
    "4h": "6mo",
    "1d": "1y",
}

_TERMINAL_LOCKS_GUARD = threading.Lock()
_TERMINAL_CACHE_LOCKS: dict[str, threading.Lock] = {}
_BG_WARM_LOCK = threading.Lock()
_BG_WARM_INFLIGHT: set[str] = set()
_OB_MEM_LOCK = threading.Lock()
_OB_MEM_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


def _ob_ttl_seconds(iv: str) -> int:
    if is_market_open():
        return 180
    return 3600 if iv == "1d" else 1800


def _mem_get_ob(cache_key: str) -> Optional[dict[str, Any]]:
    now_m = time.monotonic()
    with _OB_MEM_LOCK:
        hit = _OB_MEM_CACHE.get(cache_key)
        if hit and now_m < hit[0]:
            return hit[1]
        if hit:
            _OB_MEM_CACHE.pop(cache_key, None)
    return None


def _mem_set_ob(cache_key: str, payload: dict[str, Any], ttl_seconds: float) -> None:
    exp = time.monotonic() + max(5.0, float(ttl_seconds))
    with _OB_MEM_LOCK:
        _OB_MEM_CACHE[cache_key] = (exp, payload)
        if len(_OB_MEM_CACHE) > 64:
            oldest = min(_OB_MEM_CACHE, key=lambda k: _OB_MEM_CACHE[k][0])
            _OB_MEM_CACHE.pop(oldest, None)


def _mem_pop_ob(cache_key: str) -> None:
    with _OB_MEM_LOCK:
        _OB_MEM_CACHE.pop(cache_key, None)


def _get_terminal_lock(cache_key: str) -> threading.Lock:
    with _TERMINAL_LOCKS_GUARD:
        lock = _TERMINAL_CACHE_LOCKS.get(cache_key)
        if lock is None:
            lock = threading.Lock()
            _TERMINAL_CACHE_LOCKS[cache_key] = lock
        return lock


def _schedule_ob_bg_warm(
    *,
    cache_key: str,
    tickers: list[str],
    period: str,
    interval: str,
    use_tredye: bool,
    force_refresh: bool = False,
) -> None:
    """Warm missing/stale OHLCV frames in background and invalidate stale terminal snapshot."""
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return
    with _BG_WARM_LOCK:
        if cache_key in _BG_WARM_INFLIGHT:
            return
        _BG_WARM_INFLIGHT.add(cache_key)

    def _run() -> None:
        try:
            prefetch_histories(
                tickers,
                period=period,
                interval=interval,
                max_workers=6,
                force_refresh=force_refresh,
            )
            if use_tredye:
                try:
                    fetch_orderflow_map(force_refresh=force_refresh)
                except Exception:
                    pass
            try:
                from backend.fast_store import fast_invalidate

                _mem_pop_ob(cache_key)
                fast_invalidate(cache_key)
            except Exception:
                pass
        except Exception as exc:
            logger.debug("Order blocks background warm skipped (%s): %s", cache_key, exc)
        finally:
            with _BG_WARM_LOCK:
                _BG_WARM_INFLIGHT.discard(cache_key)

    t = threading.Thread(target=_run, daemon=True, name=f"ob-warm-{interval}")
    t.start()


class TredyeConfigRequest(BaseModel):
    email: Optional[str] = None
    password: Optional[str] = None
    cookie: Optional[str] = None
    enabled: Optional[bool] = True


def _sanitize_json_safe(obj: Any) -> Any:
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


def _pick_sector_diversified_heroes(
    candidates: list[dict[str, Any]],
    limit: int = 3,
    max_per_sector: int = 2,
) -> list[dict[str, Any]]:
    heroes: list[dict[str, Any]] = []
    sector_counts: dict[str, int] = {}
    for item in candidates:
        sec = item.get("sector") or "Other"
        if sector_counts.get(sec, 0) >= max_per_sector:
            continue
        heroes.append(item)
        sector_counts[sec] = sector_counts.get(sec, 0) + 1
        if len(heroes) >= limit:
            break
    # Mark hero rank on matched dicts so callers can highlight them anywhere
    for rank, h in enumerate(heroes, start=1):
        h["is_hero"] = True
        h["hero_rank"] = rank
    return heroes


def _sort_candidates(
    candidates: list[dict[str, Any]],
    sort_mode: str,
    is_bull: bool,
) -> list[dict[str, Any]]:
    d = 1.0 if is_bull else -1.0

    def _key(it: dict[str, Any]):
        fc = it.get("flow_confluence") or {}
        want_side = "BULL" if is_bull else "BEAR"
        aligned = 1 if fc.get("side") == want_side else 0
        agree = int(fc.get("agree") or 0) if aligned else 0
        strength = int(fc.get("strength_score") or 0) if aligned else 0
        rupee_dir = float(fc.get("rupee_flow_cr") or 0.0) * d
        abs_chg = abs(float(it.get("chg_pct") or 0.0))
        setup_sc = float(it.get("setup_score") or 0.0)

        if sort_mode == "MAX_GAINS":
            return (-abs_chg, -aligned, -strength, -rupee_dir, it.get("ticker", ""))
        if sort_mode == "FLOW_SCORE":
            return (-aligned, -agree, -strength, -rupee_dir, -abs_chg, it.get("ticker", ""))
        # Default SETUP_SCORE
        return (-aligned, -setup_sc, -agree, -strength, -rupee_dir, -abs_chg, it.get("ticker", ""))

    return sorted(candidates, key=_key)


def _analyze_ob_symbol(
    ticker: str,
    period: str,
    interval: str,
    force_refresh: bool,
    dhan_depth_map: dict[str, dict[str, Any]],
    tredye_map: dict[str, dict[str, Any]],
    prefetched_map: Optional[dict[str, Any]] = None,
) -> Optional[dict[str, Any]]:
    clean = _clean_symbol(ticker)
    if not clean:
        return None
    symbol = f"{clean}.NS"
    real_mc = getattr(get_history, "__module__", "") == "backend.market_cache"
    if prefetched_map is not None:
        hist = prefetched_map.get(symbol)
        if hist is None:
            hist = prefetched_map.get(normalize_yf_symbol(symbol))
        if hist is None:
            hist = prefetched_map.get(clean)
    else:
        try:
            hist = (
                get_history(symbol, period=period, interval=interval, force_refresh=force_refresh)
                if real_mc
                else get_history(symbol, period=period, interval=interval)
            )
        except TypeError:
            hist = get_history(symbol, period=period)
        except Exception:
            return None

    if hist is None or hist.empty or len(hist) < 10:
        return None

    try:
        opens = hist["Open"].astype(float).to_numpy()
        highs = hist["High"].astype(float).to_numpy()
        lows = hist["Low"].astype(float).to_numpy()
        closes = hist["Close"].astype(float).to_numpy()
        volumes = hist["Volume"].fillna(0).astype(float).to_numpy() if "Volume" in hist.columns else np.zeros(len(closes))
    except Exception:
        return None

    ltp = float(closes[-1])
    prev_close = float(closes[-2]) if len(closes) >= 2 else ltp
    if not (math.isfinite(ltp) and ltp > 0):
        return None

    dq = dhan_depth_map.get(clean) or {}
    td = tredye_map.get(clean) or {}

    if dq.get("dhan_ltp") and dq["dhan_ltp"] > 0:
        ltp = float(dq["dhan_ltp"])
    elif td.get("ltp") and td["ltp"] > 0:
        ltp = float(td["ltp"])

    chg_pct = (
        float(td["chg_pct"])
        if td.get("chg_pct") is not None
        else ((ltp - prev_close) / prev_close * 100.0 if prev_close > 0 else 0.0)
    )

    is_intraday = interval in ("15m", "1h", "4h")
    lookback_vp = 48 if interval == "15m" else (36 if interval in ("1h", "4h") else 24)
    vp_metrics = compute_volume_profile_metrics(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        lookback_bars=lookback_vp,
        num_bins=20,
    )

    # Merge data priority: live Tredye ticks + DhanHQ v2 VWAP/Book Imbalance + OHLCV profile fallback
    vwap = dq.get("dhan_vwap") or td.get("vwap") or vp_metrics.get("vwap")
    poc = td.get("poc") or vp_metrics.get("poc")
    buy_pct = td.get("buy_pct") if td.get("buy_pct") is not None else vp_metrics.get("buy_pct")
    cvd = td.get("cvd") if td.get("cvd") is not None else vp_metrics.get("cvd")
    # Keep 24-bar OHLCV volume paired with 24-bar CVD when Tredye tick volume isn't active
    vol_total = td.get("volume") or vp_metrics.get("volume") or dq.get("volume")
    book_imb = (
        dq.get("book_imbalance_pct")
        if dq.get("book_imbalance_pct") is not None
        else td.get("book_imbalance_pct")
    )

    # 14-bar ATR
    n_len = len(closes)
    tr_tail = []
    start_tr = max(1, n_len - 14)
    for i in range(start_tr, n_len):
        tr = max(
            abs(float(highs[i]) - float(lows[i])),
            abs(float(highs[i]) - float(closes[i - 1])),
            abs(float(lows[i]) - float(closes[i - 1])),
        )
        if math.isfinite(tr):
            tr_tail.append(tr)
    atr14 = float(np.mean(tr_tail)) if tr_tail else ltp * 0.015

    ob_info = locate_actionable_order_block(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        direction=None,
        timestamps=list(hist.index),
        atr14=atr14,
        vwap=vwap,
        is_intraday=is_intraday,
    )
    smc_structure = analyze_smc_structure(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        timestamps=list(hist.index),
    )

    flow = evaluate_flow_confluence(
        ltp=ltp,
        vwap=vwap,
        poc=poc,
        buy_pct=buy_pct,
        cvd=cvd,
        volume=vol_total,
        book_imbalance_pct=book_imb,
    )

    primary_ob = ob_info.get("primary")
    best_bull = ob_info.get("best_bull")
    best_bear = ob_info.get("best_bear")

    # Determine directional alignment (prefers flow confluence; falls back to directional OB / % move)
    if flow["side"] in ("BULL", "BEAR"):
        aligned_side = flow["side"]
    elif best_bull and not best_bear:
        aligned_side = "BULL"
    elif best_bear and not best_bull:
        aligned_side = "BEAR"
    else:
        aligned_side = "BULL" if chg_pct >= 0 else "BEAR"

    aligned_ob = best_bull if aligned_side == "BULL" else best_bear
    if aligned_ob is None and primary_ob is not None:
        if (aligned_side == "BULL" and primary_ob.get("bull")) or (
            aligned_side == "BEAR" and not primary_ob.get("bull")
        ):
            aligned_ob = primary_ob

    ladder = compute_volume_profile_ladder(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        lookback_bars=lookback_vp,
        num_bins=18,
        value_area_pct=0.70,
        ob=aligned_ob or primary_ob,
        ltp=ltp,
        vwap=vwap,
        tick_buy_pct=td.get("buy_pct"),
    )

    sector = get_sector_for_ticker(clean)
    if sector == "Other" and td.get("sector"):
        sector = str(td["sector"])

    if td and dq:
        flow_source = "tredye+dhan"
    elif td:
        flow_source = "tredye+ohlcv"
    elif dq:
        flow_source = "dhan+ohlcv"
    else:
        flow_source = "ohlcv"

    # Estimate R:R targets around aligned OB only (never fall back to opposite-direction OB SL)
    active_ob = aligned_ob
    raw_ob_sl = active_ob.get("ob_sl") if active_ob else None
    valid_ob_sl = (
        raw_ob_sl is not None
        and ((aligned_side == "BULL" and float(raw_ob_sl) < ltp) or (aligned_side == "BEAR" and float(raw_ob_sl) > ltp))
    )
    sl_price = (
        float(raw_ob_sl)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        if valid_ob_sl
        else round(ltp - 1.5 * atr14 if aligned_side == "BULL" else ltp + 1.5 * atr14, 2)
    )
    risk = max(abs(ltp - float(sl_price)), atr14 * 0.5)
    t1_price = round(ltp + 1.8 * risk if aligned_side == "BULL" else ltp - 1.8 * risk, 2)
    t2_price = round(ltp + 2.8 * risk if aligned_side == "BULL" else ltp - 2.8 * risk, 2)
    risk_pct = round((risk / ltp) * 100.0, 2) if ltp > 0 else 0.0
    rr_ratio = round(abs(t2_price - ltp) / risk, 1) if risk > 0 else 2.8
    abs_chg = round(ltp - prev_close, 2)

    # Compact 28-bar OHLC bars for Hero Trade Ticket candlestick chart
    tail_n = min(28, n_len)
    tail_start = n_len - tail_n
    spark_bars: list[dict[str, Any]] = []
    idx_list = list(hist.index)
    ob_date = str(active_ob.get("date_str") or "") if active_ob else ""
    ob_bar_idx = max(2, tail_n - 8)
    for j in range(tail_start, n_len):
        ts_label = str(idx_list[j])[:16]
        if ob_date and ob_date in ts_label:
            ob_bar_idx = j - tail_start
        spark_bars.append(
            {
                "t": ts_label,
                "o": round(float(opens[j]), 2),
                "h": round(float(highs[j]), 2),
                "l": round(float(lows[j]), 2),
                "c": round(float(closes[j]), 2),
            }
        )

    # 16-point normalized cumulative % path for Left-Stage Plume Canvas (0.0 -> chg_pct)
    plume_n = 16
    p_len = min(24, n_len)
    p_slice = closes[n_len - p_len :]
    base_p = float(p_slice[0]) if len(p_slice) > 0 and p_slice[0] > 0 else ltp
    raw_path = [((float(p) - base_p) / base_p) * 100.0 for p in p_slice]
    if len(raw_path) >= 2:
        # Re-anchor end smoothly to current chg_pct while preserving relative trajectory shape
        raw_end = raw_path[-1]
        samples: list[float] = []
        for k in range(plume_n):
            u = k / (plume_n - 1)
            pos = u * (len(raw_path) - 1)
            i0 = int(math.floor(pos))
            i1 = min(len(raw_path) - 1, i0 + 1)
            frac = pos - i0
            interp = raw_path[i0] + (raw_path[i1] - raw_path[i0]) * frac
            # Blend anchored path so start = 0 and end = chg_pct
            val = (interp - raw_end * u) * 0.45 + chg_pct * (u ** 1.15)
            samples.append(round(val, 3))
        samples[0] = 0.0
        samples[-1] = round(chg_pct, 2)
        plume_series = samples
    else:
        plume_series = [round(chg_pct * (k / (plume_n - 1)), 2) for k in range(plume_n)]

    return {
        "ticker": clean,
        "symbol": symbol,
        "name": NSE_STOCKS.get(clean, clean),
        "sector": sector,
        "price": round(ltp, 2),
        "prev_close": round(prev_close, 2),
        "abs_chg": abs_chg,
        "chg_pct": round(chg_pct, 2),
        "atr14": round(atr14, 2),
        "aligned_side": aligned_side,
        "flow_source": flow_source,
        "buildup": td.get("buildup"),
        "doi": td.get("doi"),
        "rel_volume": td.get("rv"),
        "flow_confluence": flow,
        "order_block": active_ob,
        "best_bull_ob": best_bull,
        "best_bear_ob": best_bear,
        "ob_zones": ob_info.get("zones") or [],
        "smc_structure": smc_structure,
        "ladder": ladder,
        "spark_bars": spark_bars,
        "ob_bar_idx": ob_bar_idx,
        "plume_series": plume_series,
        "trade_plan": {
            "side": aligned_side,
            "entry": round(ltp, 2),
            "ob_sl": sl_price,
            "target_1": t1_price,
            "target_2": t2_price,
            "risk_pct": risk_pct,
            "rr_ratio": rr_ratio,
        },
        "setup_score": 0.0,  # populated right after P90 strength normalization
        "is_hero": False,
        "hero_rank": None,
    }


@router.get("/terminal")
def get_orderblock_terminal(
    universe: str = Query("nifty100", description="Universe slug (nifty50, nifty100, nifty100_plus_csv, bse250, or custom CSV)"),
    interval: str = Query("1d", description="15m, 1h, 4h, or 1d"),
    sort: str = Query("SETUP_SCORE", description="SETUP_SCORE, MAX_GAINS, or FLOW_SCORE"),
    side: str = Query("ALL", description="ALL, BULL, or BEAR"),
    sector: str = Query("ALL", description="Sector filter or ALL"),
    min_agree: int = Query(0, ge=0, le=5, description="Minimum aligned flow confluence checks (0-5)"),
    min_quality: int = Query(0, ge=0, le=100, description="Minimum OB quality score (0-100)"),
    top_n: int = Query(24, ge=3, le=80, description="Max cards per side"),
    force_refresh: bool = Query(False),
    use_tredye: bool = Query(True, description="Merge Tredye orderflow if configured or public CDN enabled"),
):
    """Build full Order Block + Flow Confluence Terminal snapshot with VAP ladders."""
    iv = (interval or "1d").strip().lower()
    if iv not in _INTERVAL_PERIOD_MAP:
        iv = "1d"
    period = _INTERVAL_PERIOD_MAP[iv]

    sort_mode = (sort or "SETUP_SCORE").strip().upper()
    if sort_mode not in ("SETUP_SCORE", "MAX_GAINS", "FLOW_SCORE"):
        sort_mode = "SETUP_SCORE"

    side_filter = (side or "ALL").strip().upper()
    if side_filter not in ("ALL", "BULL", "BEAR"):
        side_filter = "ALL"

    sector_filter = (sector or "ALL").strip()

    universe = canonicalize_universe_slug(universe, base_universes=UNIVERSES, default_key="nifty100")
    real_mc = getattr(get_history, "__module__", "") == "backend.market_cache"
    cache_key = f"ob_terminal_base:{universe}:{iv}:{1 if use_tredye else 0}"
    raw_items: list[dict[str, Any]] = []
    dhan_configured = False
    dhan_depth_count = 0
    tredye_st = get_tredye_status()

    cached_base = None
    use_fast_cache = real_mc and not os.environ.get("PYTEST_CURRENT_TEST")
    if use_fast_cache and not force_refresh:
        cached_base = _mem_get_ob(cache_key)
        if not (isinstance(cached_base, dict) and isinstance(cached_base.get("raw_items"), list)):
            from backend.fast_store import fast_get

            cached_base = fast_get(cache_key)
            if isinstance(cached_base, dict) and isinstance(cached_base.get("raw_items"), list):
                _mem_set_ob(cache_key, cached_base, float(_ob_ttl_seconds(iv)))

    if not (isinstance(cached_base, dict) and isinstance(cached_base.get("raw_items"), list)):
        with _get_terminal_lock(cache_key):
            if use_fast_cache and not force_refresh:
                cached_base = _mem_get_ob(cache_key)
                if not (isinstance(cached_base, dict) and isinstance(cached_base.get("raw_items"), list)):
                    from backend.fast_store import fast_get

                    cached_base = fast_get(cache_key)
                    if isinstance(cached_base, dict) and isinstance(cached_base.get("raw_items"), list):
                        _mem_set_ob(cache_key, cached_base, float(_ob_ttl_seconds(iv)))

            if not (isinstance(cached_base, dict) and isinstance(cached_base.get("raw_items"), list)):
                tickers = resolve_universe_tickers(universe, base_universes=UNIVERSES, default_key="nifty100")
                prefetched_map: Optional[dict[str, Any]] = None
                if real_mc and not os.environ.get("PYTEST_CURRENT_TEST"):
                    try:
                        # Cache-first batch load (L1 RAM -> Redis L2 -> SQLite L3) so large universes never time out
                        prefetched_map = prefetch_cached_histories(tickers, period=period, interval=iv)
                    except Exception:
                        prefetched_map = {}

                    cached_count = len(prefetched_map)
                    cold_threshold = min(len(tickers), 30)
                    if cached_count < cold_threshold:
                        # Completely cold interval/universe: sync-fetch a fast starter batch so UI renders immediately
                        starter = tickers[: min(len(tickers), 60)]
                        try:
                            starter_map = prefetch_histories(
                                starter,
                                period=period,
                                interval=iv,
                                max_workers=8,
                                force_refresh=False,
                            )
                            prefetched_map.update(starter_map)
                        except Exception:
                            pass
                        if len(tickers) > len(starter):
                            _schedule_ob_bg_warm(
                                cache_key=cache_key,
                                tickers=tickers,
                                period=period,
                                interval=iv,
                                use_tredye=use_tredye,
                                force_refresh=False,
                            )
                    elif force_refresh:
                        if len(tickers) <= 120:
                            try:
                                refreshed_map = prefetch_histories(
                                    tickers,
                                    period=period,
                                    interval=iv,
                                    max_workers=8,
                                    force_refresh=True,
                                )
                                prefetched_map.update(refreshed_map)
                            except Exception:
                                pass
                        else:
                            # Large universe (>120): keep response <5s via Dhan batch quote overlay + async backfill
                            _schedule_ob_bg_warm(
                                cache_key=cache_key,
                                tickers=tickers,
                                period=period,
                                interval=iv,
                                use_tredye=use_tredye,
                                force_refresh=True,
                            )
                    elif cached_count < len(tickers) or is_market_open():
                        _schedule_ob_bg_warm(
                            cache_key=cache_key,
                            tickers=tickers,
                            period=period,
                            interval=iv,
                            use_tredye=use_tredye,
                            force_refresh=False,
                        )
                elif real_mc:
                    try:
                        prefetched_map = prefetch_histories(
                            tickers,
                            period=period,
                            interval=iv,
                            max_workers=8,
                            force_refresh=force_refresh,
                        )
                    except Exception:
                        prefetched_map = None

                # Live DhanHQ v2 quote + 5-level depth imbalance (batched 250 at a time)
                dhan_depth_map: dict[str, dict[str, Any]] = {}
                dhan_st = get_dhan_status(verify=False)
                dhan_configured = bool(dhan_st.get("configured"))
                if dhan_configured:
                    try:
                        from backend.brokers.dhan import dhan_ready, get_dhan_client

                        if dhan_ready():
                            client = get_dhan_client()
                            sym_set, sec_to_sym, _ = _build_universe_lookup(tickers)
                            for i in range(0, len(tickers), 250):
                                chunk = tickers[i : i + 250]
                                try:
                                    chunk_res = fetch_quote_depth_map(
                                        client=client,
                                        target_symbols=chunk,
                                        sym_set=sym_set,
                                        sec_to_sym=sec_to_sym,
                                        force_refresh=force_refresh,
                                    )
                                    dhan_depth_map.update(chunk_res)
                                    if i == 0 and not chunk_res:
                                        # Token expired / empty Dhan response: skip redundant failing chunks
                                        break
                                except Exception:
                                    if i == 0:
                                        break
                                    continue
                    except Exception as exc:
                        logger.debug("Dhan quote depth fetch skipped: %s", exc)
                dhan_depth_count = len(dhan_depth_map)

                # Optional Tredye orderflow merge
                tredye_map: dict[str, dict[str, Any]] = {}
                if use_tredye:
                    try:
                        tredye_map = fetch_orderflow_map(force_refresh=force_refresh)
                    except Exception as exc:
                        logger.debug("Tredye orderflow fetch skipped: %s", exc)

                worker_force = False if real_mc else force_refresh
                workers = min(8, max(2, len(tickers)))
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    futs = {
                        pool.submit(
                            _analyze_ob_symbol,
                            t,
                            period,
                            iv,
                            worker_force,
                            dhan_depth_map,
                            tredye_map,
                            prefetched_map,
                        ): t
                        for t in tickers
                    }
                    for fut in as_completed(futs):
                        try:
                            res = fut.result()
                            if res:
                                raw_items.append(res)
                        except Exception:
                            continue

                # Universe-wide P90 flow strength normalization (0-100)
                apply_p90_flow_strength(raw_items)

                # Populate Setup Score (60% Flow + 20% Momentum + 20% OB Proximity * Quality)
                for it in raw_items:
                    fc = it.get("flow_confluence") or {}
                    ob = it.get("order_block")
                    it["setup_score"] = compute_setup_score(
                        strength_score=float(fc.get("strength_score") or 0.0),
                        chg_pct=float(it.get("chg_pct") or 0.0),
                        ob=ob,
                    )

                if use_fast_cache and raw_items:
                    ttl_s = _ob_ttl_seconds(iv)
                    base_payload = {
                        "raw_items": _sanitize_json_safe(raw_items),
                        "dhan_configured": dhan_configured,
                        "dhan_depth_count": dhan_depth_count,
                    }
                    _mem_set_ob(cache_key, base_payload, float(ttl_s))
                    try:
                        from backend.fast_store import fast_set
                        fast_set(
                            cache_key,
                            base_payload,
                            ttl_seconds=ttl_s,
                        )
                    except Exception:
                        pass

    if isinstance(cached_base, dict) and isinstance(cached_base.get("raw_items"), list):
        # Shallow-copy items so per-request hero flags never mutate shared L1 cache entries
        raw_items = [{**it, "is_hero": False, "hero_rank": None} for it in cached_base["raw_items"]]
        dhan_configured = bool(cached_base.get("dhan_configured"))
        dhan_depth_count = int(cached_base.get("dhan_depth_count") or 0)

    # Market Pulse stats BEFORE UI filters so breadth reflects whole universe
    n_bull_all = sum(1 for it in raw_items if it["aligned_side"] == "BULL")
    n_bear_all = sum(1 for it in raw_items if it["aligned_side"] == "BEAR")
    sector_stats: dict[str, dict[str, Any]] = {}
    for it in raw_items:
        sec = it.get("sector") or "Other"
        bucket = sector_stats.setdefault(sec, {"sector": sec, "total": 0, "bull": 0, "bear": 0, "chg_sum": 0.0})
        bucket["total"] += 1
        bucket["chg_sum"] += float(it.get("chg_pct") or 0.0)
        if it["aligned_side"] == "BULL":
            bucket["bull"] += 1
        else:
            bucket["bear"] += 1

    sectors_summary = []
    for sec, st in sector_stats.items():
        cnt = max(1, st["total"])
        sectors_summary.append(
            {
                "sector": sec,
                "total": st["total"],
                "bull": st["bull"],
                "bear": st["bear"],
                "avg_chg_pct": round(st["chg_sum"] / cnt, 2),
            }
        )
    sectors_summary.sort(key=lambda s: -s["avg_chg_pct"])
    top_bull_sector = sectors_summary[0] if sectors_summary else None
    top_bear_sector = sectors_summary[-1] if sectors_summary else None

    # Apply interactive filters
    filtered: list[dict[str, Any]] = []
    for it in raw_items:
        if sector_filter.upper() != "ALL" and (it.get("sector") or "").lower() != sector_filter.lower():
            continue
        fc = it.get("flow_confluence") or {}
        if int(fc.get("agree") or 0) < min_agree:
            continue
        ob = it.get("order_block")
        if min_quality > 0:
            if not ob or int(ob.get("quality") or 0) < min_quality:
                continue
        filtered.append(it)

    bulls_raw = [it for it in filtered if it["aligned_side"] == "BULL"]
    bears_raw = [it for it in filtered if it["aligned_side"] == "BEAR"]

    bulls_sorted = _sort_candidates(bulls_raw, sort_mode, is_bull=True)
    bears_sorted = _sort_candidates(bears_raw, sort_mode, is_bull=False)

    hero_bulls = _pick_sector_diversified_heroes(bulls_sorted, limit=3, max_per_sector=2)
    hero_bears = _pick_sector_diversified_heroes(bears_sorted, limit=3, max_per_sector=2)

    if side_filter == "BULL":
        bears_out = []
        hero_bears = []
        bulls_out = bulls_sorted[:top_n]
    elif side_filter == "BEAR":
        bulls_out = []
        hero_bulls = []
        bears_out = bears_sorted[:top_n]
    else:
        bulls_out = bulls_sorted[:top_n]
        bears_out = bears_sorted[:top_n]

    hero_tickers = {h["ticker"] for h in hero_bulls + hero_bears}
    selected_tickers = {it["ticker"] for it in bulls_out + bears_out}
    pulse_dots = [
        {
            "ticker": it["ticker"],
            "sector": it["sector"],
            "chg_pct": it["chg_pct"],
            "side": it["aligned_side"],
            "setup_score": it["setup_score"],
            "agree": int((it.get("flow_confluence") or {}).get("agree") or 0),
            "is_hero": it["ticker"] in hero_tickers,
            "is_selected": it["ticker"] in selected_tickers,
            "in_ob_zone": bool((it.get("order_block") or {}).get("status") == "IN_ZONE"),
            "plume_series": it.get("plume_series") or [],
        }
        for it in sorted(raw_items, key=lambda x: float(x.get("chg_pct") or 0.0))
    ]

    payload = {
        "universe": universe,
        "interval": iv,
        "period": period,
        "sort": sort_mode,
        "side": side_filter,
        "sector": sector_filter,
        "total_scanned": len(raw_items),
        "market_open": is_market_open(),
        "generated_at_ist": datetime.now(timezone.utc).astimezone(IST).strftime("%Y-%m-%d %H:%M:%S IST"),
        "feeds": {
            "ohlcv": {"active": True, "symbols": len(raw_items)},
            "dhan": {
                "configured": dhan_configured,
                "active": dhan_depth_count > 0,
                "depth_symbols": dhan_depth_count,
            },
            "tredye": {
                **tredye_st,
                "matched_symbols": sum(1 for it in raw_items if "tredye" in str(it.get("flow_source") or "")),
            },
        },
        "pulse": {
            "n_bull": n_bull_all,
            "n_bear": n_bear_all,
            "total": len(raw_items),
            "bull_pct": round(n_bull_all / max(1, len(raw_items)) * 100.0, 1),
            "top_bull_sector": top_bull_sector,
            "top_bear_sector": top_bear_sector,
            "sectors": sectors_summary,
            "dots": pulse_dots,
        },
        "hero_bulls": hero_bulls,
        "hero_bears": hero_bears,
        "bulls": bulls_out,
        "bears": bears_out,
    }
    return _sanitize_json_safe(payload)


@router.get("/tredye-status")
def tredye_status():
    return get_tredye_status()


@router.post("/tredye-config")
def tredye_save_config(req: TredyeConfigRequest):
    status = save_tredye_config(
        email=req.email,
        password=req.password,
        cookie=req.cookie,
        enabled=req.enabled,
    )
    return {"status": "saved", "tredye": status}


@router.delete("/tredye-config")
def tredye_delete_config():
    status = clear_tredye_config()
    return {"status": "cleared", "tredye": status}


@router.post("/tredye-test")
def tredye_test_connection():
    data = fetch_orderflow_map(force_refresh=True, allow_public_cdn=True)
    status = get_tredye_status()
    return {
        "ok": len(data) > 0,
        "matched_count": len(data),
        "tredye": status,
    }
