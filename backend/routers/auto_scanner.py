"""Auto-Scanner Loop & Next-Day Paper Order Queue endpoints."""

from typing import Optional

from fastapi import APIRouter, Query
from pydantic import BaseModel

from backend.auto_scanner import (
    cancel_staged_paper_order,
    get_auto_scanner_status,
    list_scan_alerts,
    list_staged_paper_orders,
    process_queued_paper_orders,
    run_auto_scan_cycle,
    save_auto_scan_config,
    stage_paper_order,
)

router = APIRouter(prefix="/api/auto-scanner", tags=["auto-scanner"])


class AutoScanConfigUpdate(BaseModel):
    enabled: Optional[bool] = None
    universe: Optional[str] = None
    interval_minutes: Optional[int] = None
    min_signals: Optional[int] = None
    telegram_alerts: Optional[bool] = None
    auto_stage_short_term_n: Optional[int] = None
    auto_stage_long_term_n: Optional[int] = None
    default_quantity: Optional[int] = None


class StageOrderRequest(BaseModel):
    ticker: str
    horizon: str = "SHORT_TERM"
    order_type: str = "LIMIT"
    limit_price: Optional[float] = None
    quantity: int = 10
    stop_loss: Optional[float] = None
    target_price: Optional[float] = None
    source: str = "next_day_queue"
    notes: Optional[str] = None


@router.get("/status")
def status(universe: Optional[str] = Query(None)):
    """Return auto-scanner loop configuration, runtime status, and queue counts."""
    return get_auto_scanner_status(universe=universe)


@router.put("/config")
def update_config(req: AutoScanConfigUpdate):
    """Update zero-AI auto-scanner loop configuration and start/stop worker."""
    cfg = save_auto_scan_config(req.model_dump(exclude_none=True))
    return {"status": "saved", "config": cfg}


@router.post("/run-now")
def run_now(
    universe: Optional[str] = Query(None),
    min_signals: Optional[int] = Query(None),
    force_refresh: bool = Query(True, description="Bypass cache and pull live OHLCV for all symbols"),
):
    """Run one ₹0-AI scan cycle immediately and persist Short-Term + Long-Term alerts."""
    return run_auto_scan_cycle(universe=universe, min_signals=min_signals, force_refresh=force_refresh)


@router.get("/alerts")
def alerts(
    horizon: Optional[str] = Query(None, description="SHORT_TERM | LONG_TERM"),
    limit: int = Query(30, ge=1, le=100),
    universe: Optional[str] = Query(None, description="Optional universe slug filter"),
):
    """List latest Short-Term and Long-Term buy candidates saved by the scanner."""
    items = list_scan_alerts(horizon=horizon, limit=limit, universe=universe)
    return {"alerts": items, "count": len(items)}


@router.get("/orders")
def get_orders(order_status: Optional[str] = Query(None, alias="status")):
    """List next-day queued/filled/cancelled paper orders."""
    orders = list_staged_paper_orders(status=order_status)
    return {"orders": orders, "count": len(orders)}


@router.post("/orders")
def create_order(req: StageOrderRequest):
    """Stage a virtual paper buy order for tomorrow's session (never real-money)."""
    return stage_paper_order(
        ticker=req.ticker,
        horizon=req.horizon,
        order_type=req.order_type,
        limit_price=req.limit_price,
        quantity=req.quantity,
        stop_loss=req.stop_loss,
        target_price=req.target_price,
        source=req.source,
        notes=req.notes,
    )


@router.post("/orders/process")
def process_orders(force_fill: bool = Query(False)):
    """Check queued next-day paper orders against latest OHLC and fill triggered buys."""
    return process_queued_paper_orders(force_fill=force_fill)


@router.delete("/orders/{order_id}")
def delete_order(order_id: int):
    """Cancel a queued next-day paper order."""
    return cancel_staged_paper_order(order_id)
