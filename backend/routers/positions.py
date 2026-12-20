"""Manual equity positions CRUD routes."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.positions import (
    PositionsError,
    auto_refresh_portfolio,
    get_positions_view,
    remove_position,
    save_manual_position,
    update_position_fields,
)

router = APIRouter(prefix="/api/positions", tags=["positions"])


class ManualPositionRequest(BaseModel):
    tradingsymbol: str
    exchange: str = "NSE"
    quantity: float
    average_price: float
    last_price: float | None = None
    product: str | None = None
    isin: str | None = None
    notes: str | None = None


class PositionUpdateRequest(BaseModel):
    quantity: float | None = None
    average_price: float | None = None
    last_price: float | None = None
    notes: str | None = None


@router.get("")
def list_all():
    return get_positions_view()


@router.post("")
def add_manual(req: ManualPositionRequest):
    try:
        return {"status": "saved", "position": save_manual_position(req.model_dump())}
    except PositionsError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.put("/{exchange}/{symbol}")
def update(exchange: str, symbol: str, req: PositionUpdateRequest):
    try:
        return {"status": "updated", "position": update_position_fields(symbol, exchange, req.model_dump(exclude_unset=True))}
    except PositionsError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.delete("/{exchange}/{symbol}")
def delete(exchange: str, symbol: str):
    if not remove_position(symbol, exchange):
        raise HTTPException(status_code=404, detail=f"Position {symbol} ({exchange}) not found")
    return {"status": "deleted", "tradingsymbol": symbol.upper(), "exchange": exchange.upper()}


@router.post("/refresh-prices")
def refresh_prices():
    """Sync active brokers (if connected) and refresh live market prices for all stored holdings."""
    return auto_refresh_portfolio(force_prices=True)
