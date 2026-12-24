"""AquaPro unified FastAPI router — Technicals, 8-Layer Guard, AI Council, Savings."""

from __future__ import annotations

import threading
import time

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from aquapro.ai_council import AICouncil
from aquapro.indicators import analyze_symbol_technicals
from aquapro.protection import PositionIntel, SavingsLedger, evaluate_protection
from backend.db import list_positions
from backend.quant_risk import compute_risk_position_size

router = APIRouter(prefix="/api/aquapro", tags=["aquapro"])

_PORT_PROT_LOCK = threading.Lock()
_PORT_PROT_CACHE: dict[tuple, tuple[float, dict]] = {}


class ProtectionEvalRequest(BaseModel):
    symbol: str
    avg_buy: float = 0.0
    quantity: float = 0.0
    use_ai_council: bool = False
    enforce_hard_stop: bool = False
    hard_stop_loss_pct: float = 15.0
    day_pnl_pct: float = 0.0
    day_trades: int = 0


class PositionSizeRequest(BaseModel):
    symbol: str | None = None
    capital_inr: float = 500000.0
    risk_pct: float = 1.0
    entry_price: float
    stop_loss_price: float
    target_price: float | None = None
    direction: str = "long"
    max_position_pct: float = 20.0
    max_portfolio_heat_pct: float = 6.0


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


@router.get("/predict/scorecard", deprecated=True)
def get_swing_scorecard_endpoint():
    from backend.swing_ml import get_swing_scorecard
    return get_swing_scorecard()


@router.post("/predict/train", deprecated=True)
def train_swing_model_endpoint():
    from backend.swing_ml import train_swing_lgbm_v2
    meta = train_swing_lgbm_v2(save_artifact=True)
    return {"status": "trained", "meta": meta}


@router.get("/predict/top-setups", deprecated=True)
def get_swing_top_setups_endpoint(universe: str = "nifty100_plus_csv", limit: int = 12):
    from backend.swing_ml import get_top_conviction_setups
    return get_top_conviction_setups(universe=universe, limit=max(1, min(30, limit)))


@router.get("/predict/{symbol}", deprecated=True)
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
        enforce_hard_stop=req.enforce_hard_stop,
        hard_stop_loss_pct=req.hard_stop_loss_pct,
    )
    return {
        "technicals": ind,
        "position": pos,
        "market": market,
        "ai_council": ai_res,
        "decision": decision,
    }


@router.get("/protection/portfolio")
def evaluate_portfolio_protection(enforce_hard_stop: bool = False, hard_stop_loss_pct: float = 15.0):
    positions = list_positions()
    active_positions = [p for p in positions if float(p.get("quantity", 0) or 0) > 0]
    pos_sig = tuple(
        sorted(
            (str(p.get("tradingsymbol")), round(float(p.get("quantity") or 0), 4), round(float(p.get("average_price") or 0), 2), round(float(p.get("last_price") or 0), 2))
            for p in active_positions
        )
    )
    ck = (pos_sig, bool(enforce_hard_stop), round(float(hard_stop_loss_pct), 2))
    now_m = time.monotonic()
    with _PORT_PROT_LOCK:
        hit = _PORT_PROT_CACHE.get(ck)
        if hit and now_m < hit[0]:
            return hit[1]

    intel = PositionIntel()
    market = _get_regime_safe()

    if active_positions:
        try:
            from backend.market_cache import prefetch_histories
            prefetch_histories(
                [p["tradingsymbol"] for p in active_positions],
                period="1y",
                max_workers=6,
                force_refresh=False,
            )
        except Exception:
            pass

    from concurrent.futures import ThreadPoolExecutor

    ind_map: dict[str, dict] = {}
    if active_positions:
        syms = [p["tradingsymbol"] for p in active_positions]
        with ThreadPoolExecutor(max_workers=min(6, len(syms))) as pool:
            for sym, ind in zip(syms, pool.map(analyze_symbol_technicals, syms)):
                ind_map[sym] = ind

    classified: list[dict] = []
    for p in active_positions:
        sym = p["tradingsymbol"]
        qty = float(p.get("quantity", 0) or 0)
        avg = float(p.get("average_price", 0) or 0)
        ind = ind_map.get(sym) or {}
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
                enforce_hard_stop=enforce_hard_stop,
                hard_stop_loss_pct=hard_stop_loss_pct,
            ),
        }
        for c in classified
    ]
    payload = {
        "market": market,
        "sector_health": sec_health,
        "holdings_count": len(classified),
        "evaluations": decisions,
    }
    with _PORT_PROT_LOCK:
        _PORT_PROT_CACHE[ck] = (time.monotonic() + 60.0, payload)
        if len(_PORT_PROT_CACHE) > 32:
            oldest = min(_PORT_PROT_CACHE, key=lambda k: _PORT_PROT_CACHE[k][0])
            _PORT_PROT_CACHE.pop(oldest, None)
    return payload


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


@router.post("/risk/position-size")
def size_position_with_risk(req: PositionSizeRequest):
    """Compute ATR risk-scaled share count, portfolio heat %, and itemized NSE round-trip costs."""
    hist = None
    if req.symbol:
        try:
            from backend.market_cache import get_history
            from tradingagents.utils.ticker import normalize_ticker
            hist = get_history(normalize_ticker(req.symbol), period="3mo")
        except Exception:
            hist = None
    positions = list_positions()
    res = compute_risk_position_size(
        capital_inr=req.capital_inr,
        risk_pct=req.risk_pct,
        entry_price=req.entry_price,
        stop_loss_price=req.stop_loss_price,
        target_price=req.target_price,
        direction=req.direction,
        max_position_pct=req.max_position_pct,
        max_portfolio_heat_pct=req.max_portfolio_heat_pct,
        open_positions=positions,
        hist=hist,
    )
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "Invalid sizing parameters"))
    return res
