"""Unified Stock Universes & NSE Sector CSV Directory API (`/api/universes`)."""

from __future__ import annotations

from typing import Optional
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from backend.scanner import UNIVERSES
from backend.sector_catalog import ALL_CSV_SECTORS_SLUG, NSE_CSV_SECTORS, get_sector_catalog_list, get_sector_universes_map
from backend.swing_movers import analyze_swing_frequency, analyze_symbol_swing_history
from backend.universe_store import (
    delete_custom_universe,
    get_unified_master_directory,
    list_universe_metadata,
    save_custom_universe,
    validate_csv_symbols,
)

router = APIRouter(prefix="/api/universes", tags=["universes"])


class CustomUniverseRequest(BaseModel):
    name: str
    csv_text: Optional[str] = None
    symbols: Optional[list[str]] = None
    slug: Optional[str] = None


class ValidateCsvRequest(BaseModel):
    csv_text: str


@router.get("/")
def list_universes():
    """List built-in, 15 NSE sector CSVs, and custom CSV universes."""
    return list_universe_metadata(base_universes=UNIVERSES)


@router.get("/master")
def get_master_universe():
    """Return one deduplicated master equity directory with NIFTY 50, NIFTY 100, 619 NSE, and My CSV filters."""
    return get_unified_master_directory(base_universes=UNIVERSES)


@router.get("/swing-movers")
def list_swing_movers(
    universe: str = ALL_CSV_SECTORS_SLUG,
    preset: str = "all",
    sort_by: str = "swing_score",
    min_turnover_cr: float = 0.0,
    min_days_2pct: float = 0.0,
    min_atr_pct: float = 0.0,
    min_flip_rate: float = 0.0,
    limit: int = Query(150, ge=1, le=650),
    force_refresh: bool = False,
):
    """Rank symbols in a universe (default all 619 NSE CSV symbols) by daily/5D swing frequency & whipsaws."""
    return analyze_swing_frequency(
        universe=universe,
        sort_by=sort_by,
        min_turnover_cr=min_turnover_cr,
        min_days_2pct=min_days_2pct,
        min_atr_pct=min_atr_pct,
        min_flip_rate=min_flip_rate,
        preset=preset,
        limit=limit,
        force_refresh=force_refresh,
    )


@router.get("/swing-history/{symbol}")
def get_symbol_swing_history(symbol: str, force_refresh: bool = False):
    """Return 1Y / 2Y / 3Y / 5Y bottoms, peaks, and week-by-week historical swing accuracy."""
    res = analyze_symbol_swing_history(symbol, force_refresh=force_refresh)
    if res.get("error"):
        raise HTTPException(status_code=404, detail=res["error"])
    return res


@router.get("/sectors")
def list_sector_csv_universes():
    """Return all 15 NSE Cash-Equity Sector CSVs (619 total stocks) + combined payload."""
    sectors = get_sector_catalog_list()
    all_syms = get_sector_universes_map().get(ALL_CSV_SECTORS_SLUG, [])
    return {
        "total_sectors": len(sectors),
        "total_symbols": len(all_syms),
        "all_slug": ALL_CSV_SECTORS_SLUG,
        "sectors": sectors,
    }


@router.get("/sectors/{slug}")
def get_sector_csv_detail(slug: str):
    """Return symbols & downloadable CSV for a single NSE sector."""
    key = (slug or "").strip().lower()
    if key == ALL_CSV_SECTORS_SLUG:
        all_syms = get_sector_universes_map().get(ALL_CSV_SECTORS_SLUG, [])
        csv_rows = ["Symbol,Sector"]
        for sec_slug, meta in NSE_CSV_SECTORS.items():
            for sym in meta["symbols"]:
                csv_rows.append(f"{sym},{meta['name']}")
        return {
            "slug": ALL_CSV_SECTORS_SLUG,
            "name": "All 15 NSE Cash-Equity CSV Sectors",
            "short_name": "All 619 CSV",
            "count": len(all_syms),
            "symbols": all_syms,
            "csv_text": "\n".join(csv_rows),
        }
    for sec in get_sector_catalog_list():
        if sec["slug"] == key:
            return sec
    raise HTTPException(status_code=404, detail=f"Sector universe '{slug}' not found")


@router.post("/validate")
def validate_custom_universe(req: ValidateCsvRequest):
    """Parse CSV text and check each symbol against DhanHQ instrument master."""
    return validate_csv_symbols(req.csv_text)


@router.post("/custom")
def upsert_custom_universe(req: CustomUniverseRequest):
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


@router.delete("/custom/{slug}")
def remove_custom_universe(slug: str):
    """Delete a custom CSV universe."""
    try:
        res = delete_custom_universe(slug)
        if not res.get("ok"):
            raise HTTPException(status_code=404, detail=res.get("error", "Not found"))
        return res
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
