"""Watchlist CRUD + Support/Resistance, Current-Month Seasonality & Order Block Entry Timing."""

from __future__ import annotations

from datetime import datetime
import math
import threading
from typing import Any, Optional

import numpy as np
import yfinance as yf
from fastapi import APIRouter

from backend.db import add_to_watchlist, get_watchlist, remove_from_watchlist
from backend.market_cache import (
    get_cached_history_only,
    is_nse_open,
    peek_history_meta,
    prefetch_histories,
)
from backend.models import WatchlistItem
from backend.orderblocks import (
    compute_volume_profile_metrics,
    evaluate_flow_confluence,
    locate_actionable_order_block,
)
from backend.signal_primitives import compute_atr14
from backend.sr_engine import canonical_daily_pivots, compute_support_resistance_zones
from tradingagents.utils.market_calendar import IST
from tradingagents.utils.ticker import normalize_ticker

router = APIRouter(prefix="/api/watchlist", tags=["watchlist"])

_MONTH_NAMES = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]
_INTEL_CACHE_LOCK = threading.Lock()
_INTEL_CACHE: dict[tuple[str, str, float], dict[str, Any]] = {}


def _compute_current_month_seasonality(symbol: str, hist_1y: Any) -> Optional[dict[str, Any]]:
    """Compute historical seasonality stats for the current IST calendar month."""
    now_ist = datetime.now(IST)
    cur_month = now_ist.month
    cur_year = now_ist.year

    df = get_cached_history_only(symbol, period="5y", interval="1d")
    if df is None or df.empty or len(df) < 30:
        df = hist_1y
    if df is None or df.empty or "Close" not in df.columns:
        return None

    clean = df.dropna(subset=["Close"])
    if clean.empty or not hasattr(clean.index, "month"):
        return None

    cur_month_df = clean[clean.index.month == cur_month]
    if cur_month_df.empty:
        return None

    returns: list[float] = []
    cur_year_ret: Optional[float] = None
    for yr, grp in cur_month_df.groupby(cur_month_df.index.year):
        yr_int = int(yr)
        if len(grp) >= 2:
            start_c = float(grp["Close"].iloc[0])
            end_c = float(grp["Close"].iloc[-1])
        elif len(grp) == 1 and "Open" in grp.columns:
            start_c = float(grp["Open"].iloc[0])
            end_c = float(grp["Close"].iloc[0])
        else:
            continue
        if not (math.isfinite(start_c) and math.isfinite(end_c) and start_c > 0):
            continue
        ret = (end_c / start_c - 1.0) * 100.0
        if not math.isfinite(ret):
            continue
        if yr_int == cur_year:
            cur_year_ret = round(ret, 2)
        if len(grp) > 5 or yr_int == cur_year:
            returns.append(ret)

    if not returns:
        return None

    avg_ret = float(np.mean(returns))
    win_rate = float(sum(1 for r in returns if r > 0) / len(returns) * 100.0)
    signal = (
        "BULLISH"
        if avg_ret > 1.0 and win_rate >= 60.0
        else ("BEARISH" if avg_ret < -1.0 and win_rate <= 40.0 else "NEUTRAL")
    )
    m_name = _MONTH_NAMES[cur_month - 1]
    return {
        "month": cur_month,
        "month_name": m_name,
        "short_name": m_name[:3],
        "avg_return_pct": round(avg_ret, 2),
        "win_rate": round(win_rate, 1),
        "sample_years": len(returns),
        "current_year_return_pct": cur_year_ret,
        "signal": signal,
    }


def _compute_watchlist_intel(symbol: str, hist_1y: Any, price: float, latest_bar: Optional[str]) -> dict[str, Any]:
    """Compute Support, Resistance, Current-Month Seasonality, and OB Entry Timing."""
    cache_key = (symbol, str(latest_bar or ""), round(price, 2))
    with _INTEL_CACHE_LOCK:
        hit = _INTEL_CACHE.get(cache_key)
        if hit is not None:
            return hit

    if hist_1y is None or hist_1y.empty or len(hist_1y) < 15:
        return {
            "support": None,
            "resistance": None,
            "seasonality": None,
            "order_block": None,
            "entry_timing": None,
        }

    opens = hist_1y["Open"].astype(float).to_numpy()
    highs = hist_1y["High"].astype(float).to_numpy()
    lows = hist_1y["Low"].astype(float).to_numpy()
    closes = hist_1y["Close"].astype(float).to_numpy()
    volumes = (
        hist_1y["Volume"].fillna(0).astype(float).to_numpy()
        if "Volume" in hist_1y.columns
        else np.zeros(len(closes), dtype=float)
    )

    atr14 = max(compute_atr14(highs, lows, closes, period=14), price * 0.008)
    vp = compute_volume_profile_metrics(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        lookback_bars=24,
        num_bins=20,
    )
    ob_info = locate_actionable_order_block(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        direction=None,
        timestamps=list(hist_1y.index),
        atr14=atr14,
        vwap=vp.get("vwap"),
        is_intraday=False,
    )
    flow = evaluate_flow_confluence(
        ltp=price,
        vwap=vp.get("vwap"),
        poc=vp.get("poc"),
        buy_pct=vp.get("buy_pct"),
        cvd=vp.get("cvd"),
        volume=vp.get("volume"),
    )

    pivots, _, _ = canonical_daily_pivots(symbol, daily_hist=hist_1y)
    sr = compute_support_resistance_zones(
        hist_1y,
        n_levels=2,
        pivots=pivots,
        order_blocks=ob_info.get("zones"),
        vp_metrics=vp,
    )
    nearest_sup = sr["supports"][0] if sr.get("supports") else None
    nearest_res = sr["resistances"][0] if sr.get("resistances") else None
    seasonality = _compute_current_month_seasonality(symbol, hist_1y)

    best_bull = ob_info.get("best_bull")
    best_bear = ob_info.get("best_bear")
    primary_ob = best_bull or ob_info.get("primary") or best_bear

    # Determine if right now is a good time to enter/buy based on Bullish OB + Flow + S/R + Seasonality
    flow_side = str(flow.get("side") or "FLAT")
    flow_agree = int(flow.get("agree") or 0)
    bull_checks = int(flow.get("bull") or 0)
    bear_checks = int(flow.get("bear") or 0)

    bull_active = bool(best_bull and not best_bull.get("invalidated") and best_bull.get("status") != "MITIGATED")
    bull_dist = float(best_bull["dist_pct"]) if (best_bull and best_bull.get("dist_pct") is not None) else None
    bull_status = str(best_bull.get("status") or "") if best_bull else ""
    bull_q = int(best_bull.get("quality") or 0) if best_bull else 0

    bear_active = bool(best_bear and not best_bear.get("invalidated") and best_bear.get("status") != "MITIGATED")
    bear_dist = float(best_bear["dist_pct"]) if (best_bear and best_bear.get("dist_pct") is not None) else None
    bear_status = str(best_bear.get("status") or "") if best_bear else ""

    sup_dist = float(nearest_sup["distance_pct"]) if nearest_sup and nearest_sup.get("distance_pct") is not None else None
    res_dist = float(nearest_res["distance_pct"]) if nearest_res and nearest_res.get("distance_pct") is not None else None

    reasons: list[str] = []
    if bull_active and (
        bull_status == "IN_ZONE"
        or (bull_dist is not None and bull_dist <= 2.2 and bull_checks >= 2 and flow_side != "BEAR")
        or (bull_dist is not None and bull_dist <= 3.0 and flow_side == "BULL" and flow_agree >= 3)
    ):
        verdict = "BUY_NOW"
        label = "Right Time to Buy"
        can_buy_now = True
        entry_ob = best_bull
        if bull_status == "IN_ZONE":
            reasons.append(f"Price is inside Bullish OB ₹{best_bull['bot']}–₹{best_bull['top']} (Q{bull_q})")  # type: ignore[index]  # TODO: fix pre-existing mypy error
        else:
            reasons.append(f"Near Bullish OB ₹{best_bull['bot']}–₹{best_bull['top']} ({bull_dist:.1f}% away, Q{bull_q})")  # type: ignore[index]  # TODO: fix pre-existing mypy error
    elif bear_active and (bear_status == "IN_ZONE" or (bear_dist is not None and bear_dist <= 2.0)) and not (
        bull_active and bull_dist is not None and bull_dist <= 2.5
    ):
        verdict = "AVOID_BEARISH"
        label = "Bearish OB / Avoid"
        can_buy_now = False
        entry_ob = best_bear
        reasons.append(f"Near Bearish Supply OB ₹{best_bear['bot']}–₹{best_bear['top']} ({bear_status})")  # type: ignore[index]  # TODO: fix pre-existing mypy error
    elif bull_active and bull_dist is not None and bull_dist > 2.2:
        verdict = "WAIT_PULLBACK"
        label = "Wait OB Pullback"
        can_buy_now = False
        entry_ob = best_bull
        reasons.append(f"Extended {bull_dist:.1f}% above Bullish OB ₹{best_bull['bot']}–₹{best_bull['top']}")  # type: ignore[index]  # TODO: fix pre-existing mypy error
    elif flow_side == "BEAR" and bear_checks >= 3:
        verdict = "AVOID_BEARISH"
        label = "Bearish Flow / Wait"
        can_buy_now = False
        entry_ob = best_bear or primary_ob
        reasons.append(f"Bearish flow confluence ({bear_checks}/5 checks)")
    else:
        verdict = "NEUTRAL"
        label = "Watch / Neutral"
        can_buy_now = False
        entry_ob = best_bull or primary_ob
        if not bull_active:
            reasons.append("No active unmitigated Bullish OB nearby")

    if flow_side != "FLAT":
        reasons.append(f"{flow_agree}/5 {flow_side.title()} order-flow confluence")
    if nearest_sup and sup_dist is not None:
        reasons.append(f"Support S1 ₹{nearest_sup['level']} ({sup_dist:.1f}% below)")
    if nearest_res and res_dist is not None:
        reasons.append(f"Resistance R1 ₹{nearest_res['level']} ({res_dist:.1f}% above)")
    if seasonality:
        sign = "+" if seasonality["avg_return_pct"] >= 0 else ""
        reasons.append(
            f"{seasonality['short_name']} seasonality {sign}{seasonality['avg_return_pct']:.1f}% avg ({seasonality['win_rate']:.0f}% win, {seasonality['sample_years']}y)"
        )

    plan_ob = best_bull if best_bull and not best_bull.get("invalidated") else None
    entry_price = round(float(plan_ob["mid"]) if (verdict == "WAIT_PULLBACK" and plan_ob) else price, 2)
    raw_ob_sl = plan_ob.get("ob_sl") if plan_ob else None
    sl_price = (
        round(float(raw_ob_sl), 2)
        if raw_ob_sl is not None and float(raw_ob_sl) < entry_price
        else round(entry_price - 1.5 * atr14, 2)
    )
    risk = max(entry_price - sl_price, atr14 * 0.5)
    t1_price = round(entry_price + 1.8 * risk, 2)
    t2_price = round(entry_price + 2.8 * risk, 2)
    rr_ratio = round((t2_price - entry_price) / risk, 1) if risk > 0 else 2.8

    out = {
        "support": nearest_sup,
        "resistance": nearest_res,
        "seasonality": seasonality,
        "order_block": entry_ob,
        "entry_timing": {
            "verdict": verdict,
            "label": label,
            "can_buy_now": can_buy_now,
            "flow_side": flow_side,
            "flow_agree": flow_agree,
            "entry_price": entry_price,
            "stop_loss": sl_price,
            "target_1": t1_price,
            "target_2": t2_price,
            "rr_ratio": rr_ratio,
            "reasons": reasons[:4],
        },
    }
    with _INTEL_CACHE_LOCK:
        if len(_INTEL_CACHE) > 256:
            _INTEL_CACHE.clear()
        _INTEL_CACHE[cache_key] = out
    return out


@router.get("")
def list_watchlist(live: bool = False):
    """Get all watchlist items with current prices, S/R, current-month seasonality, and OB entry timing."""
    items = get_watchlist()
    if not items:
        return []
    should_force = bool(live and is_nse_open())
    sym_map: dict[str, str] = {}
    for item in items:
        try:
            sym_map[item["ticker"]] = normalize_ticker(item["ticker"])
        except Exception:
            pass
    frames = prefetch_histories(list(sym_map.values()), period="1y", force_refresh=should_force, max_workers=6) if sym_map else {}

    enriched = []
    for item in items:
        ticker = item["ticker"]
        symbol = sym_map.get(ticker, ticker)
        try:
            hist = frames.get(symbol)
            meta = peek_history_meta(symbol, period="1y") or {}
            if hist is not None and not hist.empty:
                current = hist.iloc[-1]
                prev = hist.iloc[-2]["Close"] if len(hist) > 1 else current["Close"]
                price = float(current["Close"])
                change = price - float(prev)
                latest_bar = meta.get("latest_bar")
                try:
                    intel = _compute_watchlist_intel(symbol, hist, price, latest_bar)
                except Exception:
                    intel = {
                        "support": None,
                        "resistance": None,
                        "seasonality": None,
                        "order_block": None,
                        "entry_timing": None,
                    }
                enriched.append({
                    **item,
                    "symbol": symbol,
                    "price": round(price, 2),
                    "change": round(change, 2),
                    "change_percent": round(change / float(prev) * 100, 2) if prev else 0,
                    "latest_bar": latest_bar,
                    "fetched_at": meta.get("fetched_at"),
                    "fetched_at_ist": meta.get("fetched_at_ist"),
                    "source": meta.get("source"),
                    **intel,
                })
            else:
                enriched.append({
                    **item,
                    "symbol": symbol,
                    "price": None,
                    "change": None,
                    "change_percent": None,
                    "support": None,
                    "resistance": None,
                    "seasonality": None,
                    "order_block": None,
                    "entry_timing": None,
                })
        except Exception:
            enriched.append({
                **item,
                "symbol": ticker,
                "price": None,
                "change": None,
                "change_percent": None,
                "support": None,
                "resistance": None,
                "seasonality": None,
                "order_block": None,
                "entry_timing": None,
            })
    return enriched


@router.post("")
def add_watchlist_item(item: WatchlistItem):
    """Add a ticker to the watchlist."""
    symbol = normalize_ticker(item.ticker)
    # Get company name
    name = item.name
    if not name:
        try:
            t = yf.Ticker(symbol)
            name = t.info.get("shortName", item.ticker.upper())
        except Exception:
            name = item.ticker.upper()

    add_to_watchlist(item.ticker.upper(), item.exchange, name)
    return {"status": "added", "ticker": item.ticker.upper(), "name": name}


@router.delete("/{ticker}")
def delete_watchlist_item(ticker: str):
    """Remove a ticker from the watchlist."""
    remove_from_watchlist(ticker)
    return {"status": "removed", "ticker": ticker}
