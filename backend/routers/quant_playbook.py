"""Quant Playbook API router (`/api/quant-playbook/*`)."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Query

from backend.quant_playbook import (
    get_playbook_consensus_snapshot,
    get_quant_playbook_all_trades,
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


@router.get("/trades-all")
def quant_playbook_trades_all(
    slot_inr: float = Query(20000.0, ge=5000.0, le=1000000.0),
    universe: str = Query(ALL_CSV_SECTORS_SLUG),
    custom_symbols: Optional[str] = Query(None, max_length=8000),
    min_price: Optional[float] = Query(None, ge=0.0, le=1000000.0),
    max_price: Optional[float] = Query(None, ge=0.0, le=1000000.0),
    include_trades: bool = Query(False),
):
    """Compare all 9 CNC equity strategies side-by-side; set include_trades=true for combined CSV export."""
    return get_quant_playbook_all_trades(
        slot_inr=slot_inr,
        universe=universe,
        custom_symbols=custom_symbols,
        min_price=min_price,
        max_price=max_price,
        include_trades=include_trades,
    )


@router.get("/trades-all.csv")
def quant_playbook_trades_all_csv(
    slot_inr: float = Query(20000.0, ge=5000.0, le=1000000.0),
    universe: str = Query(ALL_CSV_SECTORS_SLUG),
    custom_symbols: Optional[str] = Query(None, max_length=8000),
    min_price: Optional[float] = Query(None, ge=0.0, le=1000000.0),
    max_price: Optional[float] = Query(None, ge=0.0, le=1000000.0),
):
    """Stream one combined CSV containing every individual trade from all 9 CNC strategies."""
    from fastapi.responses import Response

    res = get_quant_playbook_all_trades(
        slot_inr=slot_inr,
        universe=universe,
        custom_symbols=custom_symbols,
        min_price=min_price,
        max_price=max_price,
        include_trades=True,
    )
    lines = [
        "StrategyKey,StrategyName,TradeID,Symbol,SignalDate,BuyDate,BuyPrice,SellDate,SellPrice,Qty,InvestedINR,ExitValueINR,CostINR,NetPnLINR,NetPnLPct,Status"
    ]
    for r in res.get("trades") or []:
        lines.append(
            f"{r['strategy_key']},\"{r['strategy_name']}\",{r['id']},{r['symbol']},{r['signal_date']},{r['buy_date']},{r['buy_price']},{r['sell_date']},{r['sell_price']},{r['qty']},{r['invested_inr']},{r['exit_value_inr']},{r['cost_inr']},{r['net_pnl_inr']},{r['net_pnl_pct']},{r['status']}"
        )
    fname = f"all_9_strategies_trades_{int(round(slot_inr))}.csv"
    return Response(
        content="\n".join(lines),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.get("/consensus")
def quant_playbook_consensus(
    universe: str = Query(ALL_CSV_SECTORS_SLUG),
    force_refresh: bool = Query(False),
):
    """Return 4-level Sweet-Spot consensus buckets (pb_votes_3/4/2, crowded 5+, SELL, STRONG SELL) + Nifty 200DMA regime."""
    snap = get_playbook_consensus_snapshot(universe=universe, force_refresh=force_refresh)
    # Exclude huge by_symbol lookup map from HTTP payload to keep response super light
    return {k: v for k, v in snap.items() if k != "by_symbol"}


@router.post("/run-forward")
def quant_playbook_run_forward():
    """Trigger an immediate forward-tester cycle so pb_votes_2/3/4 populate Lab / Paper Trading right away."""
    from backend.forward_tester import run_forward_test_cycle

    return run_forward_test_cycle(force_refresh=False)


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
