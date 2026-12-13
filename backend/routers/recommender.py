"""Recommendation Engine API — combines all strategies into ranked trade ideas."""

from fastapi import APIRouter, Query
from backend.recommender import recommend, recommend_single

router = APIRouter(prefix="/api/recommend", tags=["recommend"])


@router.get("/")
def get_recommendations(
    universe: str = Query("nifty100", description="nifty50, nifty100, or bse250"),
    min_signals: int = Query(2, description="Min aligned signals to recommend"),
    force_refresh: bool = Query(False, description="Bypass cache and pull live data for all symbols"),
    interval: str = Query("1d", description="Candle timeframe: 1d, 2h, or 4h"),
    include_forming: bool = Query(True, description="Include live forming 2h/4h bar"),
    live: bool = Query(False, description="When True during market hours, serve <=55s live-quote-refreshed signals"),
):
    """Get ranked trade recommendations combining all strategies."""
    return recommend(
        universe,
        min_signals,
        force_refresh=force_refresh,
        interval=interval,
        include_forming=include_forming,
        live=live,
    )


@router.get("/stock/{ticker}")
def analyze_single_stock(
    ticker: str,
    force_refresh: bool = Query(False, description="Bypass cache and pull live OHLCV"),
    interval: str = Query("1d", description="Candle timeframe: 1d, 2h, or 4h"),
    include_forming: bool = Query(True, description="Include live forming 2h/4h bar"),
):
    """Get recommendation for a single stock."""
    result = recommend_single(
        ticker,
        force_refresh=force_refresh,
        interval=interval,
        include_forming=include_forming,
    )
    if not result:
        return {"error": f"Could not analyze {ticker}"}
    return result
