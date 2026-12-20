"""Market Scanner API endpoints."""

import asyncio
from typing import Optional
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from backend.scanner import run_scan, UNIVERSES
from backend.universe_store import (
    delete_custom_universe,
    list_universe_metadata,
    save_custom_universe,
    validate_csv_symbols,
)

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


class CustomUniverseRequest(BaseModel):
    name: str
    csv_text: Optional[str] = None
    symbols: Optional[list[str]] = None
    slug: Optional[str] = None


class ValidateCsvRequest(BaseModel):
    csv_text: str


@router.get("/universes/list", deprecated=True)
async def list_universes():
    """List built-in and custom CSV stock universes."""
    return list_universe_metadata(base_universes=UNIVERSES)


@router.post("/universes/validate", deprecated=True)
async def validate_custom_universe(req: ValidateCsvRequest):
    """Parse CSV text and check each symbol against DhanHQ instrument master."""
    return validate_csv_symbols(req.csv_text)


@router.post("/universes/custom", deprecated=True)
async def upsert_custom_universe(req: CustomUniverseRequest):
    """Create or update a custom stock universe from uploaded CSV or pasted symbols."""
    try:
        return save_custom_universe(
            name=req.name,
            csv_text=req.csv_text,
            symbols=req.symbols,
            slug=req.slug,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/universes/custom/{slug}", deprecated=True)
async def remove_custom_universe(slug: str):
    """Delete a custom CSV universe."""
    try:
        res = delete_custom_universe(slug)
        if not res.get("ok"):
            raise HTTPException(status_code=404, detail=res.get("error", "Not found"))
        return res
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
