"""Dedicated Cash Equity Advance Move Predictor API (`/api/predictor`)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

router = APIRouter(prefix="/api/predictor", tags=["predictor"])


@router.get("/scorecard")
def get_predictor_scorecard():
    """Return Hybrid LightGBM v2 purged OOS metrics and live outcome ledger."""
    from backend.swing_ml import get_swing_scorecard
    return get_swing_scorecard()


@router.post("/train")
def train_predictor_model():
    """Retrain Hybrid LightGBM v2 model on latest multi-year cached NSE history."""
    from backend.swing_ml import train_swing_lgbm_v2
    meta = train_swing_lgbm_v2(save_artifact=True)
    return {"status": "trained", "meta": meta}


@router.get("/top-setups")
def get_predictor_top_setups(universe: str = "nifty100_plus_csv", limit: int = 12):
    """Scan a universe or NSE Sector CSV for highest-conviction bullish, bearish, and pre-move setups."""
    from backend.swing_ml import get_top_conviction_setups
    return get_top_conviction_setups(universe=universe, limit=max(1, min(30, limit)))


@router.get("/symbol/{symbol}")
def predict_symbol(symbol: str, force_refresh: bool = False):
    """Return full 4-Module + Hybrid LGBM v2 (5D/10D/20D) & Triple-Barrier forecast for a symbol."""
    from backend.swing_predictor import predict_symbol_move
    payload = predict_symbol_move(symbol, force_refresh=force_refresh)
    if payload.get("error"):
        raise HTTPException(status_code=404, detail=payload["error"])
    return payload
