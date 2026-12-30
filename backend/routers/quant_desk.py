"""Quant Desk 24/7 API router (`/api/quant-desk/*`)."""

from __future__ import annotations

from fastapi import APIRouter, Query

from backend.quant_desk import get_quant_desk_overview
from backend.sector_catalog import ALL_CSV_SECTORS_SLUG

router = APIRouter(prefix="/api/quant-desk", tags=["quant-desk"])


@router.get("/overview")
def quant_desk_overview(
    universe: str = Query(ALL_CSV_SECTORS_SLUG),
    force_refresh: bool = Query(False),
):
    """Run the 7-test Gate, look-ahead & noise Controls, Critic, and Morning Memo on real NSE data."""
    return get_quant_desk_overview(universe=universe, force_refresh=force_refresh)
