"""Dedicated Cash Equity Advance Move Predictor API (`/api/predictor`)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

router = APIRouter(prefix="/api/predictor", tags=["predictor"])


@router.get("/scorecard")
def get_predictor_scorecard(force_refresh: bool = False):
    """Return Hybrid LightGBM v2 purged OOS metrics and live outcome ledger."""
    from backend.swing_ml import get_swing_scorecard
    return get_swing_scorecard(force_refresh=force_refresh)


@router.post("/train")
def train_predictor_model():
    """Retrain Hybrid LightGBM v2 model on latest multi-year cached NSE history."""
    from backend.swing_ml import train_swing_lgbm_v2
    meta = train_swing_lgbm_v2(save_artifact=True)
    return {"status": "trained", "meta": meta}


@router.get("/top-setups")
def get_predictor_top_setups(universe: str = "nifty100_plus_csv", limit: int = 12, force_refresh: bool = False):
    """Scan a universe or NSE Sector CSV for highest-conviction bullish, bearish, and pre-move setups."""
    from backend.swing_ml import get_top_conviction_setups
    return get_top_conviction_setups(universe=universe, limit=max(1, min(30, limit)), force_refresh=force_refresh)


@router.get("/symbol/{symbol}")
def predict_symbol(symbol: str, force_refresh: bool = False):
    """Return full 4-Module + Hybrid LGBM v2 (5D/10D/20D) & Triple-Barrier forecast for a symbol."""
    from backend.swing_predictor import predict_symbol_move
    payload = predict_symbol_move(symbol, force_refresh=force_refresh)
    if payload.get("error"):
        raise HTTPException(status_code=404, detail=payload["error"])
    return payload


@router.get("/universe-audit")
def audit_universe_signals(
    universe: str = "nifty100_plus_csv",
    horizon: int = 10,
    mode: str = "trades",
    force_refresh: bool = False,
):
    """Universe-wide zero-look-ahead live calls ranked by each symbol's proven 1Y/2Y/3Y/5Y accuracy."""
    from backend.symbol_backtest import audit_universe_signal_accuracy

    return audit_universe_signal_accuracy(
        universe=universe,
        horizon=horizon,
        mode=mode,
        force_refresh=force_refresh,
    )


@router.get("/unified/{symbol}")
def unified_quant_symbol(
    symbol: str,
    horizon: int = 10,
    mode: str = "trades",
    force_refresh: bool = False,
):
    """Unified single-symbol quant workspace payload: All 6 models, ZigZag history, 5Y audit & guard."""
    from backend.quant_ai_brain import get_unified_quant_symbol
    from tradingagents.utils.ticker import InvalidTickerError

    try:
        payload = get_unified_quant_symbol(
            symbol,
            horizon=horizon,
            mode=mode,
            force_refresh=force_refresh,
        )
    except InvalidTickerError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if payload.get("error"):
        raise HTTPException(status_code=404, detail=payload["error"])
    return payload


@router.post("/ai-verdict/{symbol}")
def quant_ai_verdict(
    symbol: str,
    depth: str = "quick",
    question: str | None = None,
):
    """One-click AI Chief Strategist synthesis over all verified quant model outputs."""
    from backend.quant_ai_brain import generate_quant_ai_verdict
    from tradingagents.utils.ticker import InvalidTickerError

    try:
        payload = generate_quant_ai_verdict(
            symbol,
            question=question,
            depth="deep" if depth == "deep" else "quick",
        )
    except InvalidTickerError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if payload.get("error"):
        raise HTTPException(status_code=404, detail=payload["error"])
    return payload


@router.get("/symbol-audit/{symbol}")
def audit_symbol_signals(
    symbol: str,
    horizon: int = 10,
    mode: str = "trades",
    force_refresh: bool = False,
):
    """Zero-look-ahead per-symbol historical signal accuracy across 1Y, 2Y, 3Y, and 5Y windows."""
    from backend.symbol_backtest import audit_symbol_signal_accuracy
    from tradingagents.utils.ticker import InvalidTickerError

    try:
        payload = audit_symbol_signal_accuracy(
            symbol,
            horizon=horizon,
            mode=mode,
            force_refresh=force_refresh,
        )
    except InvalidTickerError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if payload.get("error"):
        raise HTTPException(status_code=404, detail=payload["error"])
    return payload


@router.get("/universe-audit")  # type: ignore[no-redef]  # TODO: fix pre-existing mypy error
def audit_universe_signals(
    universe: str = "nifty100_plus_csv",
    horizon: int = 10,
    mode: str = "trades",
    force_refresh: bool = False,
):
    """Universe-wide zero-look-ahead live calls ranked by each symbol's proven 1Y/2Y/3Y/5Y accuracy."""
    from backend.symbol_backtest import audit_universe_signal_accuracy

    return audit_universe_signal_accuracy(
        universe=universe,
        horizon=horizon,
        mode=mode,
        force_refresh=force_refresh,
    )


@router.get("/unified/{symbol}")  # type: ignore[no-redef]  # TODO: fix pre-existing mypy error
def unified_quant_symbol(
    symbol: str,
    horizon: int = 10,
    mode: str = "trades",
    force_refresh: bool = False,
):
    """Unified single-symbol quant workspace payload: All 6 models, ZigZag history, 5Y audit & guard."""
    from backend.quant_ai_brain import get_unified_quant_symbol
    from tradingagents.utils.ticker import InvalidTickerError

    try:
        payload = get_unified_quant_symbol(
            symbol,
            horizon=horizon,
            mode=mode,
            force_refresh=force_refresh,
        )
    except InvalidTickerError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if payload.get("error"):
        raise HTTPException(status_code=404, detail=payload["error"])
    return payload


@router.post("/ai-verdict/{symbol}")  # type: ignore[no-redef]  # TODO: fix pre-existing mypy error
def quant_ai_verdict(
    symbol: str,
    depth: str = "quick",
    question: str | None = None,
):
    """One-click AI Chief Strategist synthesis over all verified quant model outputs."""
    from backend.quant_ai_brain import generate_quant_ai_verdict
    from tradingagents.utils.ticker import InvalidTickerError

    try:
        payload = generate_quant_ai_verdict(
            symbol,
            question=question,
            depth="deep" if depth == "deep" else "quick",
        )
    except InvalidTickerError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if payload.get("error"):
        raise HTTPException(status_code=404, detail=payload["error"])
    return payload
