"""Strategy endpoints — Support/Resistance, Pivot Points, and strategy-based signals."""

from fastapi import APIRouter, HTTPException, Query
import os
import pandas as pd
from backend.market_cache import get_history, get_history_meta, is_nse_open
from backend.sr_engine import (
    calculate_pivot_points,
    canonical_daily_pivots,
    compute_support_resistance_zones,
)
from tradingagents.utils.ticker import normalize_ticker
from backend.cyclical import (
    analyze_monthly_seasonality,
    analyze_day_of_week,
    analyze_sector_rotation,
    backtest_seasonal_strategy,
    scan_seasonal_opportunities,
)
from backend.quant_strategies import (
    analyze_nse_pairs,
    get_quant_lab_overview,
)
from backend.sector_radar import (
    get_sector_drilldown,
    get_sector_radar_overview,
)

router = APIRouter(prefix="/api/strategies", tags=["strategies"])


def _calculate_pivot_points(high: float, low: float, close: float) -> dict:
    """Calculate classic pivot points: PP, S1-S3, R1-R3."""
    return calculate_pivot_points(high, low, close)


def _find_support_resistance(highs: list, lows: list, closes: list, n_levels: int = 3) -> dict:
    """Backward-compatible wrapper around the institutional S/R zone engine."""
    df = pd.DataFrame({"High": highs, "Low": lows, "Close": closes, "Volume": [0.0] * len(closes)})
    return compute_support_resistance_zones(df, n_levels=n_levels)


def _canonical_daily_pivots(symbol: str, daily_hist=None) -> tuple[dict | None, dict | None, float | None]:
    """Return (pivots, based_on, current_close) using the latest completed daily session."""
    return canonical_daily_pivots(symbol, daily_hist=daily_hist, fetcher=lambda s, p: get_history(s, period=p))


@router.get("/support-resistance/scan")
def scan_support_resistance_universe(
    universe: str = Query("nifty100_plus_csv", description="Universe slug to scan"),
    period: str = Query("2y", description="1mo, 3mo, 6mo, 1y, 2y"),
    budget: float = Query(50000.0, ge=0.0, description="Capital in INR for shares-to-purchase sizing"),
    max_price: float | None = Query(None, gt=0.0, description="Optional max share price filter in INR"),
    max_dist_pct: float | None = Query(None, gt=0.0, description="Optional max % distance above support"),
    bottom_only: bool = Query(False, description="When true, return only true bottom support setups (hide mid-range/sideways)"),
    sort_by: str = Query("buy_score", description="buy_score, bottom_score, dist_bottom, dist_1y_low, dist_support, upside_r1, rr_ratio, support_strength, shares_affordable, price, change_pct, ticker, sector"),
    order: str = Query("desc", description="asc or desc"),
    verdict: str = Query("ALL", description="ALL, BOTTOM_BUY, CONFIRMED_BOTTOM, PULLBACK_BUY, WATCH_FLOOR, FALLING_KNIFE, BUY_NOW, NEAR_SUPPORT, or WAIT_PULLBACK"),
    sector: str = Query("ALL", description="Sector filter or ALL"),
    force_refresh: bool = Query(False),
):
    """Scan a universe for Support & Resistance purchase opportunities (buy-focused, never short/sell)."""
    from backend.sr_scanner import scan_universe_support_resistance

    return scan_universe_support_resistance(
        universe=universe,
        period=period,
        budget=budget,
        max_price=max_price,
        max_dist_pct=max_dist_pct,
        bottom_only=bottom_only,
        sort_by=sort_by,
        order=order,
        verdict_filter=verdict,
        sector=sector,
        force_refresh=force_refresh,
    )


@router.get("/support-resistance/{ticker}")
def get_support_resistance(
    ticker: str,
    period: str = Query("3mo", description="1mo, 3mo, 6mo, 1y"),
    n_levels: int = Query(3, ge=1, le=5, description="Number of S/R levels to return"),
    force_refresh: bool = Query(False, description="Bypass cache and pull live OHLCV"),
):
    """Calculate institutional Support/Resistance zones, Floor Pivots, Volume Profile, and OB confluence."""
    symbol = normalize_ticker(ticker)
    real_mc = getattr(get_history, "__module__", "") == "backend.market_cache"
    cache_key = f"sr:v2:{symbol}:{period}:{n_levels}"

    if real_mc and not force_refresh and not os.environ.get("PYTEST_CURRENT_TEST"):
        from backend.fast_store import fast_get

        cached = fast_get(cache_key)
        if isinstance(cached, dict) and cached.get("ticker") == symbol:
            return cached

    meta: dict = {}
    if real_mc:
        # Fetch 1y once and slice shorter windows in memory so 1M/3M/6M/1Y switching is instant
        if period in ("1mo", "3mo", "6mo"):
            hist_1y, meta = get_history_meta(symbol, period="1y", interval="1d", force_refresh=force_refresh)
            if hist_1y is not None and not hist_1y.empty:
                bars_map = {"1mo": 22, "3mo": 65, "6mo": 130}
                hist = hist_1y.iloc[-bars_map[period] :]
            else:
                hist, meta = get_history_meta(symbol, period=period, interval="1d", force_refresh=force_refresh)
        else:
            hist, meta = get_history_meta(symbol, period=period, interval="1d", force_refresh=force_refresh)
    else:
        hist = get_history(symbol, period=period)

    if hist is None or hist.empty or len(hist) < 10:
        return {"error": f"Insufficient data for {symbol}"}

    pivots, based_on, _ = _canonical_daily_pivots(
        symbol, daily_hist=hist if period in ("1mo", "3mo", "6mo", "1y", "2y", "5y") else None
    )
    if pivots is None:
        pivots = _calculate_pivot_points(float(hist["High"].iloc[-1]), float(hist["Low"].iloc[-1]), float(hist["Close"].iloc[-1]))

    vp_metrics: dict = {}
    ob_zones: list[dict] = []
    try:
        from backend.orderblocks import (
            compute_volume_profile_ladder,
            compute_volume_profile_metrics,
            locate_actionable_order_block,
        )

        opens = hist["Open"].astype(float).tolist() if "Open" in hist.columns else hist["Close"].astype(float).tolist()
        highs_l = hist["High"].astype(float).tolist()
        lows_l = hist["Low"].astype(float).tolist()
        closes_l = hist["Close"].astype(float).tolist()
        vols_l = hist["Volume"].fillna(0).astype(float).tolist() if "Volume" in hist.columns else [0.0] * len(closes_l)

        vp_metrics = compute_volume_profile_metrics(
            opens=opens, highs=highs_l, lows=lows_l, closes=closes_l, volumes=vols_l, lookback_bars=min(30, len(closes_l))
        )
        ladder = compute_volume_profile_ladder(
            opens=opens, highs=highs_l, lows=lows_l, closes=closes_l, volumes=vols_l, lookback_bars=min(30, len(closes_l))
        )
        if isinstance(ladder, dict):
            vp_metrics["vah"] = ladder.get("vah")
            vp_metrics["val"] = ladder.get("val")
        ob_info = locate_actionable_order_block(
            opens=opens, highs=highs_l, lows=lows_l, closes=closes_l, volumes=vols_l, timestamps=hist.index, is_intraday=False
        )
        ob_zones = ob_info.get("zones") or []
    except Exception:
        pass

    sr = compute_support_resistance_zones(
        hist,
        n_levels=n_levels,
        pivots=pivots,
        order_blocks=ob_zones,
        vp_metrics=vp_metrics,
    )

    period_high = round(float(hist["High"].max()), 2)
    period_low = round(float(hist["Low"].min()), 2)
    cmp_val = float(sr["current_price"])
    s1 = sr["supports"][0]["level"] if sr["supports"] else None
    r1 = sr["resistances"][0]["level"] if sr["resistances"] else None
    dist_s1 = round((cmp_val - s1) / cmp_val * 100.0, 2) if (s1 and cmp_val > 0) else None
    dist_r1 = round((r1 - cmp_val) / cmp_val * 100.0, 2) if (r1 and cmp_val > 0) else None

    atr14 = float(sr.get("atr_14") or (cmp_val * 0.015))
    trade_setup = None
    if s1 and r1 and cmp_val > 0:
        sl_bounce = round(max(0.05, float(sr["supports"][0].get("zone_low") or s1) - 0.5 * atr14), 2)
        risk = max(cmp_val - sl_bounce, atr14 * 0.5)
        rr_to_r1 = round((r1 - cmp_val) / risk, 2) if risk > 0 else 0.0
        trade_setup = {
            "bias": "NEAR_SUPPORT" if (dist_s1 is not None and dist_r1 is not None and dist_s1 <= dist_r1) else "NEAR_RESISTANCE",
            "bounce_sl": sl_bounce,
            "target_r1": r1,
            "rr_to_r1": rr_to_r1,
        }

    payload = {
        "ticker": symbol,
        "period": period,
        "data_points": len(hist),
        "current_price": sr["current_price"],
        "period_high": period_high,
        "period_low": period_low,
        "support_resistance": sr,
        "pivot_points": pivots,
        "pivot_based_on": based_on,
        "volume_profile": {
            "poc": vp_metrics.get("poc"),
            "vah": vp_metrics.get("vah"),
            "val": vp_metrics.get("val"),
            "vwap": vp_metrics.get("vwap"),
        },
        "order_blocks": ob_zones[:4],
        "trade_setup": trade_setup,
        "data_source": meta.get("source") if meta else None,
        "latest_bar": meta.get("latest_bar") if meta else None,
        "analysis": {
            "nearest_support": s1,
            "nearest_resistance": r1,
            "distance_to_support_pct": dist_s1,
            "distance_to_resistance_pct": dist_r1,
        },
    }
    if real_mc and not os.environ.get("PYTEST_CURRENT_TEST"):
        try:
            from backend.fast_store import fast_set

            fast_set(cache_key, payload, ttl_seconds=(60 if is_nse_open() else 300))
        except Exception:
            pass
    return payload


@router.get("/pivot-points/{ticker}", deprecated=True)
def get_pivot_points(ticker: str, force_refresh: bool = Query(False)):
    """Calculate daily pivot points (based on latest completed session)."""
    symbol = normalize_ticker(ticker)
    real_mc = getattr(get_history, "__module__", "") == "backend.market_cache"
    if real_mc:
        hist = get_history(symbol, period="1y", force_refresh=force_refresh)
        if hist is None or hist.empty:
            hist = get_history(symbol, period="5d", force_refresh=force_refresh)
    else:
        hist = get_history(symbol, period="5d")

    if hist is None or hist.empty or len(hist) < 2:
        return {"error": f"Insufficient data for {symbol}"}

    pivots, based_on, current_close = _canonical_daily_pivots(symbol, daily_hist=hist)

    return {
        "ticker": symbol,
        "current_price": current_close,
        "based_on": based_on,
        "pivot_points": pivots,
    }


# --- Cyclical Pattern Endpoints ---

@router.get("/cyclical/monthly/{ticker}")
def get_monthly_seasonality(
    ticker: str,
    years: int = Query(5, description="Years of history to analyze"),
    ytd: bool = Query(False, description="If true, analyze only the current calendar year YTD"),
):
    """Analyze monthly return patterns (seasonality). FREE — no AI cost."""
    return analyze_monthly_seasonality(ticker, years, ytd=ytd)


@router.get("/cyclical/day-of-week/{ticker}")
def get_day_of_week(
    ticker: str,
    months: int = Query(6, description="Months of data to analyze"),
    ytd: bool = Query(False, description="If true, analyze only the current calendar year YTD"),
):
    """Analyze day-of-week return patterns. FREE — no AI cost."""
    return analyze_day_of_week(ticker, months, ytd=ytd)


@router.get("/cyclical/sector-rotation")
def get_sector_rotation(
    months: int = Query(3, description="Lookback period in months"),
    ytd: bool = Query(False, description="If true, analyze sector performance for current calendar year YTD"),
):
    """Analyze sector rotation — which sectors are in favor. FREE — no AI cost."""
    return analyze_sector_rotation(months, ytd=ytd)


@router.get("/cyclical/opportunities")
def get_seasonal_opportunities(
    universe: str = Query("nifty100_plus_csv", description="Universe slug to scan"),
    years: int = Query(5, description="Years of history to analyze"),
    month: int | None = Query(None, description="Target month 1-12 (defaults to current IST month)"),
):
    """Scan a stock universe to find which symbols to BUY NOW based on multi-year monthly seasonality."""
    return scan_seasonal_opportunities(universe=universe, years=years, month=month)


@router.post("/cyclical/backtest-seasonal")
def run_seasonal_backtest(
    ticker: str = Query(...),
    buy_months: str = Query(..., description="Comma-separated buy months (1-12)"),
    sell_months: str = Query(..., description="Comma-separated sell months (1-12)"),
    years: int = Query(5),
):
    """Backtest a seasonal buy/sell strategy. FREE — no AI cost, pure price math."""
    try:
        buy = [int(m.strip()) for m in buy_months.split(",") if m.strip()]
        sell = [int(m.strip()) for m in sell_months.split(",") if m.strip()]
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="buy_months and sell_months must be comma-separated integers 1-12") from exc
    if not buy or not sell or any(m < 1 or m > 12 for m in buy + sell):
        raise HTTPException(status_code=400, detail="buy_months and sell_months must contain valid month numbers 1-12")
    return backtest_seasonal_strategy(ticker, buy, sell, years)


# --- Quantitative Factor, Pairs Trading, Vol-Targeting & Calendar Endpoints ---

@router.get("/quant/overview")
def get_quant_overview(
    universe: str = Query("unified", description="Universe slug"),
    target_vol_pct: float = Query(15.0, ge=8.0, le=30.0, description="Target annualized portfolio volatility %"),
    force_refresh: bool = Query(False),
):
    """5Y cost-net Quant Factor backtests, Vol Targeting + 210-DMA filter, Turn-of-Month & Overnight/Intraday."""
    return get_quant_lab_overview(universe=universe, target_vol_pct=target_vol_pct, force_refresh=force_refresh)


@router.get("/quant/pairs")
def get_quant_pairs(
    universe: str = Query("unified", description="Universe slug"),
    sector: str | None = Query(None, description="Optional sector filter"),
    sym_a: str | None = Query(None, description="Optional custom pair leg Y"),
    sym_b: str | None = Query(None, description="Optional custom pair leg X"),
    force_refresh: bool = Query(False),
):
    """Same-sector NSE rolling hedge-ratio Pairs Trading & Z-score scanner (+ optional custom pair)."""
    return analyze_nse_pairs(universe=universe, sector=sector, sym_a=sym_a, sym_b=sym_b, force_refresh=force_refresh)


@router.get("/sector-radar")
def sector_radar_overview(force_refresh: bool = Query(False)):
    """15-sector RRG rotation (RS-Ratio vs RS-Momentum), breadth & horizon outlook + UP/DOWN stock picks."""
    return get_sector_radar_overview(force_refresh=force_refresh)


@router.get("/sector-radar/{sector_slug}")
def sector_radar_drilldown(sector_slug: str, force_refresh: bool = Query(False)):
    """Full constituent stock drilldown inside one NSE sector ranked by UP and DOWN move potential."""
    return get_sector_drilldown(sector_slug, force_refresh=force_refresh)
