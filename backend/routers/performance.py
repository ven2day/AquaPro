"""Strategy Performance & Forward-Testing API endpoints (₹0 AI)."""

from typing import Optional
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from backend.forward_tester import (
    close_forward_trade,
    get_forward_test_status,
    reset_forward_trades,
    run_forward_test_cycle,
    save_forward_test_config,
)
from backend.performance import (
    measure_gap_strategy,
    measure_volume_strategy,
    measure_breakout_strategy,
    measure_sr_bounce_strategy,
    measure_all_strategies,
)

router = APIRouter(prefix="/api/performance", tags=["performance"])


class ForwardTestConfigUpdate(BaseModel):
    enabled: Optional[bool] = None
    universe: Optional[str] = None
    strategies: Optional[list[str]] = None
    hold_days: Optional[int] = None
    stop_loss_pct: Optional[float] = None
    target_pct: Optional[float] = None
    slippage_pct: Optional[float] = None
    max_open_trades: Optional[int] = None
    capital_per_trade: Optional[float] = None
    mirror_to_paper_trades: Optional[bool] = None


@router.get("/all")
def run_all_strategies(
    universe: str = Query("nifty50", description="nifty50, nifty100, or custom CSV slug"),
    lookback_days: int = Query(60, description="How many days of history to analyze"),
):
    """Measure performance of all 4 strategies using shared cached OHLCV."""
    return measure_all_strategies(universe, lookback_days, [1, 3, 5])


@router.get("/forward/status")
def forward_status(limit: int = Query(100, ge=1, le=500)):
    """Return forward-test config, per-strategy scorecard, and paper trade ledger."""
    return get_forward_test_status(limit=limit)


@router.put("/forward/config")
def forward_update_config(req: ForwardTestConfigUpdate):
    """Persist forward-testing & auto-paper settings."""
    cfg = save_forward_test_config(req.model_dump(exclude_none=True))
    return {"ok": True, "config": cfg}


@router.post("/forward/run")
def forward_run_now(
    universe: Optional[str] = Query(None),
    force_refresh: bool = Query(False),
):
    """Execute one ₹0-AI forward-test cycle (mark-to-market + open new paper trades)."""
    return run_forward_test_cycle(universe=universe, force_refresh=force_refresh)


@router.post("/forward/trades/{trade_id}/close")
def forward_close_trade(trade_id: int):
    """Manually close an open forward-test paper trade at latest price."""
    res = close_forward_trade(trade_id)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "Unable to close trade"))
    return res


@router.delete("/forward/reset")
def forward_reset():
    """Clear all recorded forward-test paper trades."""
    return reset_forward_trades()


@router.get("/gap")
def run_gap_strategy(
    universe: str = Query("nifty50"),
    lookback_days: int = Query(60),
    gap_threshold: float = Query(2.0),
):
    return measure_gap_strategy(universe, lookback_days, gap_threshold, [1, 3, 5])


@router.get("/volume")
def run_volume_strategy(
    universe: str = Query("nifty50"),
    lookback_days: int = Query(60),
    volume_multiplier: float = Query(2.0),
):
    return measure_volume_strategy(universe, lookback_days, volume_multiplier, [1, 3, 5])


@router.get("/breakout")
def run_breakout_strategy(
    universe: str = Query("nifty50"),
    lookback_days: int = Query(60),
    breakout_window: int = Query(20),
    require_volume: bool = Query(True),
):
    return measure_breakout_strategy(universe, lookback_days, breakout_window, [1, 3, 5], require_volume)


@router.get("/sr-bounce")
def run_sr_bounce_strategy(
    universe: str = Query("nifty50"),
    lookback_days: int = Query(90),
):
    return measure_sr_bounce_strategy(universe, lookback_days, 3, [1, 3, 5])
