"""Canonical 4-Gate Decision Desk router."""

from fastapi import APIRouter, Query

from backend.decision_desk import build_decision_board, evaluate_symbol_decision

router = APIRouter(prefix="/api/decision", tags=["decision"])


@router.get("/board")
def get_decision_board(
    universe: str = Query("unified", description="Universe slug"),
    budget: float = Query(50000.0, ge=5000.0, le=10000000.0),
    force_refresh: bool = Query(False),
):
    """Single source of truth for Desk, Signals, Predict, Sectors & Holdings."""
    return build_decision_board(universe=universe, budget=budget, force_refresh=force_refresh)


@router.get("/symbol/{symbol}")
def get_symbol_decision(
    symbol: str,
    universe: str = Query("unified"),
    budget: float = Query(50000.0, ge=5000.0, le=10000000.0),
    force_refresh: bool = Query(False),
):
    """Canonical 4-gate verdict + 3-family vote breakdown + single trade plan for one symbol."""
    return evaluate_symbol_decision(
        symbol=symbol,
        universe=universe,
        budget=budget,
        force_refresh=force_refresh,
    )
