"""Market Scanner API endpoints."""

import asyncio
from fastapi import APIRouter
from pydantic import BaseModel
from backend.scanner import run_scan

router = APIRouter(prefix="/api/scanner", tags=["scanner"])


class ScanRequest(BaseModel):
    universe: str = "nifty50"
    strategies: list[str] = ["gap", "volume", "breakout"]
    gap_threshold: float = 2.0
    volume_multiplier: float = 2.0
    breakout_lookback: int = 20
    force_refresh: bool = False


@router.post("/run")
async def run_scanner(req: ScanRequest):
    """Run a market scan. Offloads synchronous worker threadpool off the event loop."""
    results = await asyncio.to_thread(
        run_scan,
        universe=req.universe,
        strategies=req.strategies,
        gap_threshold=req.gap_threshold,
        volume_multiplier=req.volume_multiplier,
        breakout_lookback=req.breakout_lookback,
        force_refresh=req.force_refresh,
    )
    return results
