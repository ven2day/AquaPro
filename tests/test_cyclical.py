"""Tests for current-year (YTD) cyclical patterns, seasonality comparison, day-of-week, and sector rotation."""

from __future__ import annotations

from datetime import datetime
from unittest.mock import patch

import numpy as np
import pandas as pd


def _multi_year_ohlcv() -> pd.DataFrame:
    # Spans 2024-01-02 through 2026-12-11 (business days)
    idx = pd.date_range("2024-01-02", "2026-12-11", freq="B")
    n = len(idx)
    base = 1000.0 + np.arange(n, dtype=float) * 0.5
    return pd.DataFrame(
        {
            "Open": base - 2.0,
            "High": base + 5.0,
            "Low": base - 4.0,
            "Close": base,
            "Volume": np.full(n, 100_000.0),
        },
        index=idx,
    )


def test_monthly_seasonality_includes_current_year_summary_and_ytd_mode():
    from backend.cyclical import IST, analyze_monthly_seasonality

    df = _multi_year_ohlcv()
    fake_now = IST.localize(datetime(2026, 12, 11, 15, 30))

    with (
        patch("backend.cyclical.get_history", return_value=df),
        patch("backend.cyclical.datetime") as mock_dt,
    ):
        mock_dt.now.return_value = fake_now
        out_5y = analyze_monthly_seasonality("RELIANCE", years=5, ytd=False)
        out_ytd = analyze_monthly_seasonality("RELIANCE", years=5, ytd=True)

    assert "error" not in out_5y
    assert out_5y["scope"] == "5y"
    assert out_5y["current_year_num"] == 2026
    assert out_5y["years_list"] == [2026, 2025, 2024]
    cy = out_5y["current_year"]
    assert cy is not None
    assert cy["year"] == 2026
    assert cy["ytd_return_pct"] > 0
    assert len(cy["months"]) == 12
    assert all(m["current_year_return_pct"] is not None for m in out_5y["months"])
    assert all(set(m["yearly_returns"].keys()) == {"2026", "2025", "2024"} for m in out_5y["months"])

    assert "error" not in out_ytd
    assert out_ytd["scope"] == "ytd"
    assert out_ytd["years_analyzed"] == 1
    assert out_ytd["years_list"] == [2026]
    assert all(m["sample_years"] == 1 for m in out_ytd["months"])
    assert all(set(m["yearly_returns"].keys()) == {"2026"} for m in out_ytd["months"])


def test_day_of_week_and_sector_rotation_ytd_only():
    from backend.cyclical import (
        IST,
        _SECTOR_ROTATION_CACHE,
        analyze_day_of_week,
        analyze_sector_rotation,
    )

    _SECTOR_ROTATION_CACHE.clear()
    df = _multi_year_ohlcv()
    fake_now = IST.localize(datetime(2026, 12, 11, 15, 30))

    def fake_prefetch(syms, period="1y", max_workers=10):
        return {s: df for s in syms}

    with (
        patch("backend.cyclical.get_history", return_value=df),
        patch("backend.cyclical.prefetch_histories", side_effect=fake_prefetch),
        patch("backend.cyclical.datetime") as mock_dt,
    ):
        mock_dt.now.return_value = fake_now
        dow = analyze_day_of_week("INFY", months=6, ytd=True)
        sec = analyze_sector_rotation(months=3, ytd=True)

    assert "error" not in dow
    assert dow["scope"] == "ytd"
    assert dow["current_year"] == 2026
    assert dow["start_date"].startswith("2026-")
    assert len(dow["days"]) == 5

    assert sec["scope"] == "ytd"
    assert sec["year"] == 2026
    assert len(sec["sectors"]) > 0
    assert sec["end_date"] == "2026-12-11"
