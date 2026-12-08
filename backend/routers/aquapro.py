"""AquaPro unified FastAPI router — Technicals, 8-Layer Guard, AI Council, Savings, Trading Floor."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from aquapro.ai_council import AICouncil
from aquapro.indicators import analyze_symbol_technicals
from aquapro.protection import PositionIntel, SavingsLedger, evaluate_protection
from aquapro.trading_floor import FloorAccount, list_floor_logs, run_floor_tick
from backend.db import list_positions

router = APIRouter(prefix="/api/aquapro", tags=["aquapro"])


class ProtectionEvalRequest(BaseModel):
    symbol: str
    avg_buy: float = 0.0
    quantity: float = 0.0
    use_ai_council: bool = False
    day_pnl_pct: float = 0.0
    day_trades: int = 0


class CouncilOutcomeRequest(BaseModel):
    votes: dict
    was_profitable: bool


class SavingsSweepRequest(BaseModel):
    symbol: str
    realized_profit_inr: float
    notes: str = ""


class FloorTradeRequest(BaseModel):
    symbol: str
    quantity: int
    rationale: str = "Manual paper simulation trade"


class FloorTickRequest(BaseModel):
    market_open: Optional[bool] = None
    candidate_symbols: Optional[list[str]] = None


class FloorResetRequest(BaseModel):
    strategy: Optional[str] = None


def _get_regime_safe() -> dict:
    try:
        from backend.market_regime import get_current_regime
        return get_current_regime() or {"regime": "SIDEWAYS", "nifty_change": 0.0}
    except Exception:
        return {"regime": "SIDEWAYS", "nifty_change": 0.0}


@router.get("/technicals/{symbol}")
def get_technicals(symbol: str, period: str = "6mo"):
    return analyze_symbol_technicals(symbol, period=period)


@router.post("/protection/evaluate")
def eval_protection(req: ProtectionEvalRequest):
    ind = analyze_symbol_technicals(req.symbol)
    if ind.get("bars", 0) == 0:
        raise HTTPException(status_code=404, detail=f"No market data found for {req.symbol}")
    intel = PositionIntel()
    pos = intel.classify(req.symbol, req.avg_buy, req.quantity, ind["price"])
    market = _get_regime_safe()
    ai_res = None
    if req.use_ai_council:
        ai_res = AICouncil().get_consensus(req.symbol, ind, pos, market)
    decision = evaluate_protection(
        req.symbol,
        ind,
        pos,
        market,
        ai_consensus=ai_res,
        day_pnl_pct=req.day_pnl_pct,
        day_trades=req.day_trades,
    )
    return {
        "technicals": ind,
        "position": pos,
        "market": market,
        "ai_council": ai_res,
        "decision": decision,
    }


@router.get("/protection/portfolio")
def evaluate_portfolio_protection():
    positions = list_positions()
    intel = PositionIntel()
    market = _get_regime_safe()

    active_positions = [p for p in positions if float(p.get("quantity", 0) or 0) > 0]
    if active_positions:
        try:
            from backend.market_cache import prefetch_histories
            prefetch_histories(
                [p["tradingsymbol"] for p in active_positions],
                period="6mo",
                max_workers=6,
                force_refresh=False,
            )
        except Exception:
            pass

    ind_map: dict[str, dict] = {}
    classified: list[dict] = []
    for p in active_positions:
        sym = p["tradingsymbol"]
        qty = float(p.get("quantity", 0) or 0)
        avg = float(p.get("average_price", 0) or 0)
        ind = analyze_symbol_technicals(sym)
        ind_map[sym] = ind
        price = ind.get("price") or float(p.get("last_price") or avg or 0)
        classified.append(intel.classify(sym, avg, qty, price))

    sec_health = intel.sector_health(classified)
    decisions = [
        {
            "position": c,
            "decision": evaluate_protection(
                c["symbol"],
                ind_map.get(c["symbol"], {}),
                c,
                market,
                sec_health=sec_health,
            ),
        }
        for c in classified
    ]
    return {
        "market": market,
        "sector_health": sec_health,
        "holdings_count": len(classified),
        "evaluations": decisions,
    }


@router.get("/council/weights")
def get_council_weights():
    council = AICouncil()
    return {
        "available_models": council.available_models(),
        "weights": council.get_weights(),
    }


@router.post("/council/outcome")
def record_council_outcome(req: CouncilOutcomeRequest):
    return {"weights": AICouncil().record_outcome(req.votes, req.was_profitable)}


@router.get("/savings")
def get_savings_summary():
    return SavingsLedger().summary()


@router.post("/savings/sweep")
def sweep_savings(req: SavingsSweepRequest):
    return SavingsLedger().record_realized_profit(req.symbol, req.realized_profit_inr, req.notes)


@router.get("/floor/accounts")
def get_floor_accounts():
    return {
        "accounts": [a.summary() for a in FloorAccount.list_all()],
        "logs": list_floor_logs(limit=40),
    }


@router.post("/floor/tick")
def trigger_floor_tick(req: FloorTickRequest):
    return run_floor_tick(market_open=req.market_open, candidate_symbols=req.candidate_symbols)


@router.post("/floor/accounts/{name}/buy")
def floor_buy(name: str, req: FloorTradeRequest):
    try:
        return FloorAccount.get(name).buy_shares(req.symbol, req.quantity, req.rationale)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/floor/accounts/{name}/sell")
def floor_sell(name: str, req: FloorTradeRequest):
    try:
        return FloorAccount.get(name).sell_shares(req.symbol, req.quantity, req.rationale)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/floor/accounts/{name}/reset")
def floor_reset(name: str, req: FloorResetRequest):
    return FloorAccount.get(name).reset(strategy=req.strategy).summary()


@router.get("/floor/logs")
def get_floor_logs(account_name: Optional[str] = None, limit: int = 50):
    return {"logs": list_floor_logs(account_name=account_name, limit=limit)}
