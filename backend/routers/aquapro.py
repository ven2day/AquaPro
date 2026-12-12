"""AquaPro unified FastAPI router — Technicals, 8-Layer Guard, AI Council, Savings."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from aquapro.ai_council import AICouncil
from aquapro.indicators import analyze_symbol_technicals
from aquapro.protection import PositionIntel, SavingsLedger, evaluate_protection
from backend.db import list_positions

router = APIRouter(prefix="/api/aquapro", tags=["aquapro"])


class ProtectionEvalRequest(BaseModel):
    symbol: str
    avg_buy: float = 0.0
    quantity: float = 0.0
    use_ai_council: bool = False
    day_pnl_pct: float = 0.0
    day_trades: int = 0


class SavingsSweepRequest(BaseModel):
    symbol: str
    realized_profit_inr: float
    notes: str = ""


def _get_regime_safe() -> dict:
    try:
        from backend.market_regime import get_current_regime
        return get_current_regime() or {"regime": "SIDEWAYS", "nifty_change": 0.0}
    except Exception:
        return {"regime": "SIDEWAYS", "nifty_change": 0.0}


@router.get("/technicals/{symbol}")
def get_technicals(symbol: str, period: str = "6mo"):
    return analyze_symbol_technicals(symbol, period=period)


@router.get("/predict/scorecard")
def get_swing_scorecard_endpoint():
    from backend.swing_ml import get_swing_scorecard
    return get_swing_scorecard()


@router.post("/predict/train")
def train_swing_model_endpoint():
    from backend.swing_ml import train_swing_lgbm_v2
    meta = train_swing_lgbm_v2(save_artifact=True)
    return {"status": "trained", "meta": meta}


@router.get("/predict/top-setups")
def get_swing_top_setups_endpoint(universe: str = "nifty100_plus_csv", limit: int = 12):
    from backend.swing_ml import get_top_conviction_setups
    return get_top_conviction_setups(universe=universe, limit=max(1, min(30, limit)))


@router.get("/predict/{symbol}")
def get_swing_prediction(symbol: str, force_refresh: bool = False):
    from backend.swing_predictor import predict_symbol_move
    payload = predict_symbol_move(symbol, force_refresh=force_refresh)
    if payload.get("error"):
        raise HTTPException(status_code=404, detail=payload["error"])
    return payload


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


@router.get("/savings")
def get_savings_summary():
    return SavingsLedger().summary()


@router.post("/savings/sweep")
def sweep_savings(req: SavingsSweepRequest):
    return SavingsLedger().record_realized_profit(req.symbol, req.realized_profit_inr, req.notes)
