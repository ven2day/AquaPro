"""Market regime API — current regime classifier + backfill + conditional signal stats."""

from fastapi import APIRouter

from backend.market_regime import get_current_regime
from backend.regime_backfill import backfill_regime_at_entry
from backend.signal_performance import compute_signal_performance_by_regime

router = APIRouter(prefix="/api/regime", tags=["regime"])


@router.get("/current")
def current():
    """Today's Nifty regime: BULL / BEAR / SIDEWAYS / HIGH_VOL."""
    return get_current_regime()


@router.post("/backfill-trades")
def backfill():
    """Tag all paper_trades that are missing regime_at_entry."""
    return backfill_regime_at_entry()


@router.get("/signal-performance")
def signal_perf_by_regime(
    window_days: int = 180,
    source: str = "paper",
    backtest_run_id: str | None = None,
):
    """Per-signal win rates split by market regime."""
    return compute_signal_performance_by_regime(
        window_days=window_days,
        source=source,
        backtest_run_id=backtest_run_id,
    )
