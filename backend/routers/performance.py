"""Strategy Performance & Forward-Testing API endpoints (₹0 AI)."""

from typing import Optional
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from backend.forward_tester import (
    arm_strategy_for_live,
    close_forward_trade,
    engage_kill_switch,
    get_forward_test_status,
    reset_forward_trades,
    run_forward_test_cycle,
    save_forward_test_config,
    set_master_live_lock,
)
from backend.performance import measure_all_strategies
from backend.strategy_plugins import get_custom_strategy_metadata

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
    wallet_capital_inr: Optional[float] = None
    isolated_wallets: Optional[bool] = None
    capital_per_trade: Optional[float] = None
    include_statutory_costs: Optional[bool] = None
    min_adv_cr: Optional[float] = None
    mirror_to_paper_trades: Optional[bool] = None


class ForwardPromoteRequest(BaseModel):
    strategy: str
    armed: bool = True
    broker: str = "DHAN"
    hard_cap_inr: float = 10000.0
    sandbox_only: bool = True


class ForwardMasterLockRequest(BaseModel):
    master_live_unlocked: Optional[bool] = None
    sandbox_only: Optional[bool] = None
    hard_global_cap_inr: Optional[float] = None


class ForwardKillRequest(BaseModel):
    engaged: bool = True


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


@router.get("/forward/plugins")
def forward_plugins(force_reload: bool = Query(False)):
    """List custom drop-in strategies discovered in `my_strategies/`."""
    return get_custom_strategy_metadata(force_reload=force_reload)


@router.post("/forward/live-promote")
def forward_live_promote(req: ForwardPromoteRequest):
    """Lock 2: Arm/disarm a strategy for live/sandbox routing after Lock 1 passes."""
    try:
        safety = arm_strategy_for_live(
            req.strategy,
            armed=req.armed,
            broker=req.broker,
            hard_cap_inr=req.hard_cap_inr,
            sandbox_only=req.sandbox_only,
        )
        return {"ok": True, "safety": safety}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/forward/master-lock")
def forward_master_lock(req: ForwardMasterLockRequest):
    """Lock 3: Toggle global live master switch, sandbox mode, and global hard ₹ cap."""
    safety = set_master_live_lock(
        master_live_unlocked=req.master_live_unlocked,
        sandbox_only=req.sandbox_only,
        hard_global_cap_inr=req.hard_global_cap_inr,
    )
    return {"ok": True, "safety": safety}


@router.post("/forward/kill")
def forward_kill_switch(req: ForwardKillRequest):
    """Emergency kill switch halting Forward Live Lock 3 and Auto-Sell scheduler."""
    safety = engage_kill_switch(req.engaged)
    if req.engaged:
        try:
            from backend.auto_sell import save_auto_sell_config

            save_auto_sell_config({"enabled": False})
        except Exception:
            pass
    return {"ok": True, "safety": safety}
