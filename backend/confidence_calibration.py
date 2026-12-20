"""Confidence Calibration — measures whether the recommender's stated
`success_probability` is honest.

The recommendation engine outputs a `success_probability` (e.g., 65%) for
every pick. This module checks: when the engine says 65%, do the trades
actually win 65% of the time? Or is it overconfident (says 65%, wins 50%)?

Two metrics:

1. **Brier score** — single-number sharpness/calibration measure:
       brier = mean((predicted_prob - actual_outcome)²)
   Lower is better. Range [0, 1]. Reference points:
       - 0.00 perfect prediction
       - 0.25 always predicting 50% (uninformative)
       - >0.30 worse than random for two-class problems

2. **Reliability bins** — bucket trades by predicted probability into bands
   (e.g., 50-60%, 60-70%, ...) and compare bucket-mean prediction vs actual
   win rate. Flags overconfidence (predicted > actual) or underconfidence.

Win definition: a trade "wins" when its 5-day P&L is positive.
We use 5-day because that's the horizon the success_probability is implicitly
tuned for (most signals predict ~1 week directional moves).
"""

from __future__ import annotations

from typing import Optional

from backend.db import get_db


# Bin edges for the reliability diagram (probabilities as 0..1)
BIN_EDGES = [0.40, 0.50, 0.60, 0.70, 0.80, 0.90, 1.01]


def _bin_label(low: float, high: float) -> str:
    return f"{int(low * 100)}-{int(min(high, 1.0) * 100)}%"


def _bucket(p: float) -> Optional[tuple[float, float]]:
    """Return (low, high) for the bin containing probability p, or None if out of range."""
    for i in range(len(BIN_EDGES) - 1):
        lo, hi = BIN_EDGES[i], BIN_EDGES[i + 1]
        if lo <= p < hi:
            return (lo, hi)
    return None


BACKTEST_BLEND_WEIGHT = 0.35
VALID_SOURCES = ("paper", "backtest", "blended")


def compute_calibration(
    window_days: int = 180,
    source: str = "paper",
    backtest_run_id: Optional[str] = None,
    horizon_days: int = 5,
) -> dict:
    """Compute Brier score + reliability bins over paper_trades and/or recommender_backtests."""
    from backend.db import _migrate_recommender_backtests_columns, list_recommender_backtest_runs

    src = (source or "paper").strip().lower()
    if src not in VALID_SOURCES:
        src = "paper"
    hz = horizon_days if horizon_days in (5, 10, 15, 30) else 5

    observations: list[tuple[float, int, float]] = []  # (pred_prob, outcome 0/1, weight)
    paper_n = 0
    backtest_n = 0
    chosen_run_id = backtest_run_id

    if src in ("paper", "blended"):
        paper_col = "pnl_10d_pct" if hz == 10 else "pnl_5d_pct"
        with get_db() as conn:
            p_rows = conn.execute(
                f"""
                SELECT success_probability, {paper_col} AS pnl_pct
                FROM paper_trades
                WHERE {paper_col} IS NOT NULL
                  AND success_probability IS NOT NULL
                  AND entry_date >= date('now', '-{int(window_days)} days')
                """
            ).fetchall()
        for r in p_rows:
            pred = (r["success_probability"] or 0) / 100.0
            if pred <= 0 or pred >= 1:
                continue
            outcome = 1 if r["pnl_pct"] > 0 else 0
            observations.append((pred, outcome, 1.0))
            paper_n += 1

    if src in ("backtest", "blended"):
        _migrate_recommender_backtests_columns()
        if not chosen_run_id:
            runs = list_recommender_backtest_runs()
            chosen_run_id = runs[0]["run_id"] if runs else None
        if chosen_run_id:
            bt_col = f"return_{hz}d"
            bt_weight = BACKTEST_BLEND_WEIGHT if src == "blended" else 1.0
            with get_db() as conn:
                bt_rows = conn.execute(
                    f"""
                    SELECT success_probability, {bt_col} AS ret_pct
                    FROM recommender_backtests
                    WHERE run_id = ?
                      AND {bt_col} IS NOT NULL
                      AND success_probability IS NOT NULL
                      AND substr(trade_date, 1, 10) >= date('now', '-{int(window_days)} days')
                    """,
                    (chosen_run_id,),
                ).fetchall()
            for r in bt_rows:
                pred = (r["success_probability"] or 0) / 100.0
                if pred <= 0 or pred >= 1:
                    continue
                outcome = 1 if r["ret_pct"] > 0 else 0
                observations.append((pred, outcome, bt_weight))
                backtest_n += 1

    n = len(observations)
    if n == 0:
        return {
            "lookback_days": window_days,
            "source": src,
            "backtest_run_id": chosen_run_id,
            "horizon_days": hz,
            "paper_n": paper_n,
            "backtest_n": backtest_n,
            "n": 0,
            "brier_score": None,
            "brier_baseline_50": 0.25,
            "brier_improvement_pct": None,
            "calibration_quality": "no_data",
            "overall_predicted_avg": None,
            "overall_actual_win_rate": None,
            "calibration_gap": None,
            "verdict": "no_data",
            "bins": [
                {"label": _bin_label(BIN_EDGES[i], BIN_EDGES[i + 1]),
                 "low": BIN_EDGES[i], "high": BIN_EDGES[i + 1],
                 "n": 0, "predicted_avg": None,
                 "actual_win_rate": None, "gap": None}
                for i in range(len(BIN_EDGES) - 1)
            ],
        }

    total_w = sum(w for _, _, w in observations)
    brier = sum(w * ((p - o) ** 2) for p, o, w in observations) / total_w
    brier_baseline = 0.25
    brier_improvement = (brier_baseline - brier) / brier_baseline * 100 if brier_baseline > 0 else 0

    if brier <= 0.15:
        quality = "excellent"
    elif brier <= 0.20:
        quality = "good"
    elif brier <= 0.25:
        quality = "fair"
    else:
        quality = "poor"

    bin_aggs: dict[tuple[float, float], dict] = {}
    for i in range(len(BIN_EDGES) - 1):
        bin_aggs[(BIN_EDGES[i], BIN_EDGES[i + 1])] = {
            "pred_sum": 0.0, "outcome_sum": 0.0, "w_sum": 0.0, "n": 0,
        }

    for pred, outcome, w in observations:
        bucket = _bucket(pred)
        if bucket is None:
            continue
        agg = bin_aggs[bucket]
        agg["pred_sum"] += pred * w
        agg["outcome_sum"] += outcome * w
        agg["w_sum"] += w
        agg["n"] += 1

    bins_out = []
    for (lo, hi), agg in bin_aggs.items():
        bn = agg["n"]
        if bn == 0 or agg["w_sum"] <= 0:
            bins_out.append({
                "label": _bin_label(lo, hi),
                "low": lo, "high": hi,
                "n": 0,
                "predicted_avg": None,
                "actual_win_rate": None,
                "gap": None,
            })
            continue
        pred_avg = agg["pred_sum"] / agg["w_sum"]
        actual_wr = agg["outcome_sum"] / agg["w_sum"]
        bins_out.append({
            "label": _bin_label(lo, hi),
            "low": lo, "high": hi,
            "n": bn,
            "predicted_avg": round(pred_avg, 3),
            "actual_win_rate": round(actual_wr, 3),
            "gap": round(actual_wr - pred_avg, 3),
        })

    bins_out.sort(key=lambda b: b["low"])  # type: ignore[arg-type, return-value]  # TODO: fix pre-existing mypy error

    overall_pred = sum(p * w for p, _, w in observations) / total_w
    overall_actual = sum(o * w for _, o, w in observations) / total_w
    overall_gap = overall_actual - overall_pred

    if overall_gap < -0.05:
        verdict = "overconfident"
    elif overall_gap > 0.05:
        verdict = "underconfident"
    else:
        verdict = "well_calibrated"

    return {
        "lookback_days": window_days,
        "source": src,
        "backtest_run_id": chosen_run_id,
        "horizon_days": hz,
        "paper_n": paper_n,
        "backtest_n": backtest_n,
        "n": n,
        "brier_score": round(brier, 4),
        "brier_baseline_50": brier_baseline,
        "brier_improvement_pct": round(brier_improvement, 2),
        "calibration_quality": quality,
        "overall_predicted_avg": round(overall_pred, 3),
        "overall_actual_win_rate": round(overall_actual, 3),
        "calibration_gap": round(overall_gap, 3),
        "verdict": verdict,
        "bins": bins_out,
    }
