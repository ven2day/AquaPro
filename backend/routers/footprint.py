"""Footprint / Order Flow API endpoints (DhanHQ v2 Full Packet + openalgo-charts)."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from backend.footprint import get_footprint_recorder

router = APIRouter(prefix="/api/footprint", tags=["footprint"])


class FootprintSubRequest(BaseModel):
    symbols: list[str] = Field(..., min_length=1, max_length=50)


@router.get("/status")
def footprint_status():
    """Return live DhanHQ Full-packet recorder status and persisted bar counts."""
    return get_footprint_recorder().status()


@router.post("/subscribe")
def footprint_subscribe(req: FootprintSubRequest):
    """Add symbols to persistent real-time Footprint recording (DhanHQ WS Full packet)."""
    subs = get_footprint_recorder().subscribe(req.symbols)
    return {"ok": True, "subscribed_symbols": subs, "status": get_footprint_recorder().status()}


@router.post("/unsubscribe")
def footprint_unsubscribe(req: FootprintSubRequest):
    """Remove symbols from real-time Footprint recording."""
    subs = get_footprint_recorder().unsubscribe(req.symbols)
    return {"ok": True, "subscribed_symbols": subs, "status": get_footprint_recorder().status()}


@router.get("/bars")
def footprint_bars(
    symbol: str = Query(..., min_length=1, max_length=32),
    timeframe: str = Query("5m", description="1m | 5m | 15m"),
    limit: int = Query(400, ge=10, le=2000),
    period: Optional[str] = Query(None, description="2d | 5d | 1mo"),
    row_size: Optional[float] = Query(None, gt=0, description="Optional price bucket override"),
):
    """Return OHLCV candles + recorded Bid x Ask Footprint bars for openalgo-charts."""
    return get_footprint_recorder().get_bars(
        symbol=symbol,
        timeframe=timeframe,
        limit=limit,
        row_size=row_size,
        period=period,
    )


@router.get("/tape")
def footprint_tape(
    symbol: str = Query(..., min_length=1, max_length=32),
    limit: int = Query(60, ge=1, le=100),
):
    """Return latest classified prints (Time & Sales) for a symbol."""
    return {"symbol": symbol.upper(), "tape": get_footprint_recorder().get_tape(symbol, limit=limit)}


@router.get("/signal")
def footprint_signal(
    symbol: str = Query(..., min_length=1, max_length=32),
    timeframe: str = Query("5m", description="1m | 5m | 15m"),
):
    """Return computed Order Flow / Footprint signal (bounded score adjustment for main recommender)."""
    return {
        "symbol": symbol.upper(),
        "timeframe": timeframe,
        **get_footprint_recorder().get_signal(symbol, timeframe=timeframe),
    }


@router.get("/dom")
def footprint_dom(symbol: str = Query(..., min_length=1, max_length=32)):
    """Return latest 5-level live Market Depth (DOM) ladder for a symbol."""
    return get_footprint_recorder().get_dom(symbol)
