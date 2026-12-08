"""Confidence calibration API — Brier score + reliability bins for the
recommender's `success_probability` outputs."""

from fastapi import APIRouter

from backend.confidence_calibration import compute_calibration

router = APIRouter(prefix="/api/confidence-calibration", tags=["confidence-calibration"])


@router.get("/")
def get_calibration(
    window_days: int = 180,
    source: str = "paper",
    backtest_run_id: str | None = None,
    horizon_days: int = 5,
):
    """Returns Brier score + per-bin reliability stats for paper trades and/or historical backtests."""
    return compute_calibration(
        window_days=window_days,
        source=source,
        backtest_run_id=backtest_run_id,
        horizon_days=horizon_days,
    )
