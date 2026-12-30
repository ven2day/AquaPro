"""Quant Playbook API router (`/api/quant-playbook/*`)."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Query

from backend.quant_playbook import (
    get_quant_playbook_overview,
    get_quant_playbook_portfolio_builder,
    get_quant_playbook_trades,
)
from backend.sector_catalog import ALL_CSV_SECTORS_SLUG

router = APIRouter(prefix="/api/quant-playbook", tags=["quant-playbook"])


@router.get("/overview")
def quant_playbook_overview(
    universe: str = Query(ALL_CSV_SECTORS_SLUG),
    custom_symbols: Optional[str] = Query(None, max_length=8000),
    min_price: Optional[float] = Query(None, ge=0.0, le=1000000.0),
    max_price: Optional[float] = Query(None, ge=0.0, le=1000000.0),
    force_refresh: bool = Query(False),
):
    """Return 14 institutional strategies, NSE radar bots, and tagged live CNC signals."""
    return get_quant_playbook_overview(
        universe=universe,
        custom_symbols=custom_symbols,
        min_price=min_price,
        max_price=max_price,
        force_refresh=force_refresh,
    )


@router.get("/trades")
def quant_playbook_trades(
    strategy: str = Query("residual_mom"),
    slot_inr: float = Query(50000.0, ge=5000.0, le=1000000.0),
    universe: str = Query(ALL_CSV_SECTORS_SLUG),
    custom_symbols: Optional[str] = Query(None, max_length=8000),
    min_price: Optional[float] = Query(None, ge=0.0, le=1000000.0),
    max_price: Optional[float] = Query(None, ge=0.0, le=1000000.0),
):
    """Return every single non-lookahead historical trade with fixed static ₹ slot sizing."""
    return get_quant_playbook_trades(
        strategy_key=strategy,
        slot_inr=slot_inr,
        universe=universe,
        custom_symbols=custom_symbols,
        min_price=min_price,
        max_price=max_price,
    )


@router.get("/portfolio-builder")
def quant_playbook_portfolio_builder(
    initial_capital: float = Query(200000.0, ge=10000.0, le=100000000.0),
    max_positions: int = Query(10, ge=1, le=30),
    weighting: str = Query("equal"),
    universe: str = Query(ALL_CSV_SECTORS_SLUG),
    custom_symbols: Optional[str] = Query(None, max_length=8000),
    min_price: Optional[float] = Query(None, ge=0.0, le=1000000.0),
    max_price: Optional[float] = Query(None, ge=0.0, le=1000000.0),
):
    """Allocate user-defined Initial Capital X into top future CNC picks + classify CSV Keep/Watch/Remove."""
    return get_quant_playbook_portfolio_builder(
        initial_capital=initial_capital,
        max_positions=max_positions,
        weighting=weighting,
        universe=universe,
        custom_symbols=custom_symbols,
        min_price=min_price,
        max_price=max_price,
    )
