"""NSE ETF Research & Comparison API endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Query

from backend.etfs import compare_etfs, get_etf_overview

router = APIRouter(prefix="/api/etfs", tags=["etfs"])


@router.get("/overview")
def etfs_overview(force_refresh: bool = Query(False)):
    """Return live-scored NSE ETF catalog, counts, risk ladder, and Nifty 50 vs 100 guide."""
    return get_etf_overview(force_refresh=force_refresh)


@router.get("/compare")
def etfs_compare(
    a: str = Query("AUTOBEES", min_length=1, max_length=24),
    b: str = Query("AUTOIETF", min_length=1, max_length=24),
):
    """Compare two ETFs side-by-side (liquidity, returns, risk, expense ratio, duplicate-index check)."""
    return compare_etfs(a, b)
