"""Simulation API — paper trading + historical recommender backtest."""

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from backend.simulation import (
    open_paper_trade,
    close_paper_trade as close_paper_trade_fn,
    enrich_paper_trades,
    refresh_paper_trade_prices,
    paper_trading_stats,
    run_recommender_backtest,
    compare_ob_vs_atr_backtest,
    summarize_recommender_backtest_rows,
    build_simulation_decision_summary,
    analyze_simulation_with_ai,
)
from backend.db import (
    bulk_delete_paper_trades,
    list_paper_trades,
    update_paper_trade_status,
    delete_paper_trade,
    get_recommender_backtest,
    list_recommender_backtest_runs,
)

router = APIRouter(prefix="/api/simulation", tags=["simulation"])


class OpenTradeRequest(BaseModel):
    ticker: str
    source: str = "manual"
    strategy: str | None = None
    signal: str | None = None
    timeframe: str = "1d"
    score: float | None = None
    confidence: str | None = None
    success_probability: int | None = None
    triggered_signals: list[dict] | None = None
    stop_loss: float | None = None
    target_1: float | None = None
    target_2: float | None = None
    quantity: int | None = None
    capital_inr: float | None = None
    notes: str | None = None


class BulkDeleteTradesRequest(BaseModel):
    ids: list[int] | None = None
    status: str | None = None


class SimulationAdvisorRequest(BaseModel):
    universe: str = "nifty50"
    backtest_run_id: str | None = None
    question: str | None = None
    include_live_picks: bool = True
    depth: str = "quick"
    web_grounding: bool = False


@router.post("/paper-trade")
def open_trade(req: OpenTradeRequest):
    """Open a virtual paper trade at current market price for 1d, 4h, or 2h timeframe."""
    return open_paper_trade(
        ticker=req.ticker,
        source=req.source,
        strategy=req.strategy,
        signal=req.signal,  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        timeframe=req.timeframe,
        score=req.score,  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        confidence=req.confidence,
        success_probability=req.success_probability,  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        triggered_signals=req.triggered_signals,
        stop_loss=req.stop_loss,
        target_1=req.target_1,
        target_2=req.target_2,
        quantity=req.quantity,
        capital_inr=req.capital_inr,
        notes=req.notes,  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
    )


@router.get("/paper-trades")
def list_trades(status: str | None = Query(None, description="active | expired | manually_closed")):
    """List paper trades enriched with mark-to-market live price & P&L."""
    trades = enrich_paper_trades(list_paper_trades(status=status))
    return {"trades": trades, "count": len(trades)}


@router.post("/paper-trades/bulk-delete")
def bulk_delete_trades(req: BulkDeleteTradesRequest):
    """Bulk-delete paper trades by ID list or status ('closed', 'expired', 'manually_closed', 'active', 'all')."""
    deleted = bulk_delete_paper_trades(ids=req.ids, status=req.status)
    return {"ok": True, "deleted": deleted}


@router.post("/paper-trades/refresh")
def refresh_prices():
    """Re-fetch current prices for all active paper trades and compute P&L."""
    return refresh_paper_trade_prices()


@router.get("/paper-trades/stats")
def get_stats():
    """Get aggregate stats across all paper trades."""
    return paper_trading_stats()


@router.delete("/paper-trades/{trade_id}")
def delete_trade(trade_id: int):
    delete_trade_res = delete_paper_trade(trade_id)
    _ = delete_trade_res
    return {"status": "deleted"}


@router.put("/paper-trades/{trade_id}/close")
def close_trade(trade_id: int):
    """Close a paper trade at current market price. Fetches live price and computes P&L."""
    return close_paper_trade_fn(trade_id)


# --- Recommender Historical Backtest ---

@router.post("/recommender-backtest")
def run_backtest(
    universe: str = Query("nifty50"),
    start_date: str | None = Query(None),
    end_date: str | None = Query(None),
    interval_days: int = Query(5, ge=1, le=90),
    interval: str = Query("1d", description="Candle timeframe: 1d, 2h, or 4h"),
    sl_mode: str = Query("atr", description="Stop-loss mode: 'atr' or 'ob_anchored'"),
):
    """Run recommendation engine on historical bars and measure 1/3/5/10/15/30 bar + SL/T1/T2 outcomes. FREE."""
    try:
        return run_recommender_backtest(
            universe=universe,
            start_date=start_date,
            end_date=end_date,
            interval_days=interval_days,
            interval=interval,
            sl_mode=sl_mode,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/compare-ob-sl")
def compare_ob_sl(
    universe: str = Query("nifty50"),
    start_date: str | None = Query(None),
    end_date: str | None = Query(None),
    interval_days: int = Query(5, ge=1, le=90),
    interval: str = Query("1d", description="Candle timeframe: 1d, 2h, or 4h"),
):
    """Run paired A/B backtest comparing Current ATR SL vs OB Far-Edge 0.5xATR SL on identical bars."""
    try:
        return compare_ob_vs_atr_backtest(
            universe=universe,
            start_date=start_date,
            end_date=end_date,
            interval_days=interval_days,
            interval=interval,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/recommender-backtest/{run_id}")
def get_backtest(run_id: str):
    """Get detailed results and multi-horizon summary from a specific backtest run."""
    rows = get_recommender_backtest(run_id)
    summary = summarize_recommender_backtest_rows(rows)
    dates = sorted({r["trade_date"] for r in rows if r.get("trade_date")})
    return {
        "run_id": run_id,
        "start_date": dates[0] if dates else None,
        "end_date": dates[-1] if dates else None,
        "dates_tested": len(dates),
        **summary,
        "rows": rows,
        "count": len(rows),
    }


@router.get("/recommender-backtest-history")
def list_backtests():
    """List all historical backtest runs."""
    return list_recommender_backtest_runs()


# --- Cross-Engine Decision Summary & AI Trade Advisor ---

@router.get("/decision-summary")
def get_decision_summary(
    universe: str = Query("nifty50"),
    backtest_run_id: str | None = Query(None),
    include_live_picks: bool = Query(False),
):
    """Return ₹0-AI cross-engine quant decision matrix across paper, backtest, and forward engines."""
    return build_simulation_decision_summary(
        universe=universe,
        backtest_run_id=backtest_run_id,
        include_live_picks=include_live_picks,
    )


@router.post("/ai-advisor")
def run_ai_advisor(req: SimulationAdvisorRequest):
    """Synthesize paper, historical backtest, forward testing, and live picks with Gemini."""
    return analyze_simulation_with_ai(
        universe=req.universe,
        backtest_run_id=req.backtest_run_id,
        question=req.question,
        include_live_picks=req.include_live_picks,
        depth=req.depth if req.depth in ("quick", "deep") else "quick",
        web_grounding=bool(req.web_grounding),
    )
