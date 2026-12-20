"""Per-signal performance API — track which recommender signals actually win,
and let the user auto-tune the weights from real trade outcomes."""

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from typing import Optional

from backend.confidence_calibration import compute_calibration as compute_confidence_calibration
from backend.verdict_calibration import (
    backfill_outcomes as backfill_verdict_outcomes,
    compute_calibration as compute_verdict_calibration,
    snapshot_today as snapshot_verdict_today,
)

from backend.signal_performance import (
    compute_signal_performance,
    apply_tuned_weights,
    reset_tuned_weights,
    get_tuned_weights,
    compute_regime_conditional_weights,
    apply_regime_weights,
    reset_regime_weights,
    get_regime_weights,
)

router = APIRouter(prefix="/api/signal-performance", tags=["signal-performance"])


@router.get("/")
def get_performance(
    window_days: int = 90,
    source: str = "paper",
    backtest_run_id: Optional[str] = None,
):
    """Return per-signal win rate, avg return, and suggested weight delta."""
    return compute_signal_performance(
        window_days=window_days,
        source=source,
        backtest_run_id=backtest_run_id,
    )


@router.get("/active-weights")
def get_active():
    """Return the currently active tuned-weight overrides (empty if none)."""
    return {"overrides": get_tuned_weights()}


class ApplyRequest(BaseModel):
    window_days: int = 90
    only_keys: Optional[list[str]] = None  # if None, apply all suggested changes
    source: str = "paper"
    backtest_run_id: Optional[str] = None


@router.post("/apply")
def apply(req: ApplyRequest):
    """Persist suggested weight changes. Recommender will use these on the next run."""
    return apply_tuned_weights(
        window_days=req.window_days,
        only_keys=req.only_keys,
        source=req.source,
        backtest_run_id=req.backtest_run_id,
    )


@router.post("/reset")
def reset():
    """Clear all tuned overrides — fall back to DEFAULT_WEIGHTS."""
    reset_tuned_weights()
    return {"status": "ok", "message": "Tuned weights cleared"}


@router.post("/backfill-backtest")
def backfill_backtest(run_id: Optional[str] = None):
    """Populate triggered_signals and regime_at_entry on saved historical backtest rows."""
    from backend.simulation import backfill_backtest_metadata
    return backfill_backtest_metadata(run_id=run_id)


# --- Per-regime conditional weights (Tier 4.1) ---


@router.get("/regime-suggestions")
def regime_suggestions(
    window_days: int = 180,
    source: str = "paper",
    backtest_run_id: Optional[str] = None,
):
    """Compute per-regime weight suggestions (does NOT persist)."""
    return compute_regime_conditional_weights(
        window_days=window_days,
        source=source,
        backtest_run_id=backtest_run_id,
    )


@router.get("/regime-active")
def regime_active():
    """Return currently-active per-regime overrides from settings."""
    return {"by_regime": get_regime_weights()}


class ApplyRegimeRequest(BaseModel):
    window_days: int = 180
    only_regimes: Optional[list[str]] = None  # e.g., ["HIGH_VOL"] to apply only that one
    source: str = "paper"
    backtest_run_id: Optional[str] = None


@router.post("/regime-apply")
def regime_apply(req: ApplyRegimeRequest):
    """Persist per-regime suggestions. Recommender uses them on the next run."""
    return apply_regime_weights(
        window_days=req.window_days,
        only_regimes=req.only_regimes,
        source=req.source,
        backtest_run_id=req.backtest_run_id,
    )


@router.post("/regime-reset")
def regime_reset():
    """Clear per-regime overrides — recommender falls back to base tuned weights."""
    reset_regime_weights()
    return {"status": "ok", "message": "Regime weights cleared"}


@router.get("/confidence-calibration")
def get_confidence_calibration(
    window_days: int = 180,
    source: str = "paper",
    backtest_run_id: str | None = None,
    horizon_days: int = 5,
):
    """Returns Brier score + per-bin reliability stats for paper trades and/or historical backtests."""
    return compute_confidence_calibration(
        window_days=window_days,
        source=source,
        backtest_run_id=backtest_run_id,
        horizon_days=horizon_days,
    )


@router.get("/verdict-calibration")
def get_verdict_calibration(window_days: int = 90):
    """Per-verdict accuracy + recent snapshot history."""
    try:
        backfill_verdict_outcomes()
    except Exception:
        pass
    return compute_verdict_calibration(window_days=window_days)


@router.post("/verdict-calibration/snapshot")
def force_verdict_snapshot():
    """Force a snapshot of today's verdict (overwrites if already taken)."""
    return snapshot_verdict_today(force=True)


@router.post("/verdict-calibration/backfill")
def force_verdict_backfill(max_age_days: int = 30):
    """Force backfill of forward Nifty returns for past snapshots."""
    return backfill_verdict_outcomes(max_age_days=max_age_days)


legacy_redirect_router = APIRouter(tags=["calibration-redirects"])


def _redirect_with_query(target: str, request: Request) -> RedirectResponse:
    url = f"{target}?{request.url.query}" if request.url.query else target
    return RedirectResponse(url=url, status_code=308)


@legacy_redirect_router.get("/api/confidence-calibration/")
def legacy_confidence_calibration_redirect(request: Request):
    return _redirect_with_query("/api/signal-performance/confidence-calibration", request)


@legacy_redirect_router.get("/api/verdict-calibration/")
def legacy_verdict_calibration_redirect(request: Request):
    return _redirect_with_query("/api/signal-performance/verdict-calibration", request)


@legacy_redirect_router.post("/api/verdict-calibration/snapshot")
def legacy_verdict_snapshot_redirect(request: Request):
    return _redirect_with_query("/api/signal-performance/verdict-calibration/snapshot", request)


@legacy_redirect_router.post("/api/verdict-calibration/backfill")
def legacy_verdict_backfill_redirect(request: Request):
    return _redirect_with_query("/api/signal-performance/verdict-calibration/backfill", request)
