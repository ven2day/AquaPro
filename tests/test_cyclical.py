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


def test_scan_seasonal_opportunities_classifies_buy_and_avoid(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    from backend.cyclical import IST, _OPPORTUNITIES_CACHE, scan_seasonal_opportunities

    _OPPORTUNITIES_CACHE.clear()
    idx = pd.date_range("2022-01-03", "2026-12-11", freq="B")

    def _make_stock(dec_boost: float) -> pd.DataFrame:
        close = np.full(len(idx), 1000.0)
        # Apply a positive or negative drift across each December
        val = 1000.0
        for i, ts in enumerate(idx):
            if ts.month == 12:
                val *= 1.0 + (dec_boost / 20.0)
            close[i] = val
        return pd.DataFrame(
            {
                "Open": close - 1.0,
                "High": close + 3.0,
                "Low": close - 3.0,
                "Close": close,
                "Volume": np.full(len(idx), 100_000.0),
            },
            index=idx,
        )

    bull_df = _make_stock(0.06)
    bear_df = _make_stock(-0.05)

    def fake_prefetch(syms, period="5y", max_workers=12):
        return {
            "BULLCO.NS": bull_df,
            "BEARCO.NS": bear_df,
        }

    fake_now = IST.localize(datetime(2026, 12, 11, 15, 30))
    with (
        patch("backend.universe_store.resolve_universe_tickers", return_value=["BULLCO", "BEARCO"]),
        patch("backend.cyclical.prefetch_histories", side_effect=fake_prefetch),
        patch("backend.cyclical.datetime") as mock_dt,
    ):
        mock_dt.now.return_value = fake_now
        out = scan_seasonal_opportunities(universe="nifty50", years=5, month=12)

    assert "error" not in out
    assert out["target_month"] == 12
    assert out["target_month_name"] == "Dec"
    assert out["total_scanned"] == 2
    assert out["counts"]["buy_now"] == 1
    assert out["counts"]["avoid"] == 1
    assert out["buy_now"][0]["symbol"] == "BULLCO"
    assert out["buy_now"][0]["win_rate"] == 100.0
    assert "2026" in out["buy_now"][0]["yearly_returns"]
    assert out["avoid"][0]["symbol"] == "BEARCO"


def test_fast_sqlite_orjson_loader_and_tail_patching(tmp_path, monkeypatch):
    import json
    from backend.db import ensure_db, get_db
    from backend.cyclical import _load_fast_ohlcv_rows

    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    ensure_db()

    rows_5y = [
        ["2024-12-02T00:00:00", 100.0, 102.0, 99.0, 101.0, 1000.0],
        ["2025-12-01T00:00:00", 101.0, 104.0, 100.0, 103.0, 1200.0],
    ]
    rows_1y = [
        ["2025-12-01T00:00:00", 101.0, 104.0, 100.0, 103.0, 1200.0],
        ["2026-12-11T00:00:00", 104.0, 108.0, 103.0, 107.0, 1500.0],
    ]
    with get_db() as conn:
        conn.execute(
            """INSERT INTO market_ohlcv_cache (cache_key, symbol, period, interval, source, fetched_at, latest_bar, bars, ohlcv_json)
               VALUES (?, ?, ?, '1d', 'test', '2026-12-11T00:00:00', ?, ?, ?)""",
            ("TESTFAST.NS|5y|1d", "TESTFAST.NS", "5y", "2025-12-01", len(rows_5y), json.dumps(rows_5y)),
        )
        conn.execute(
            """INSERT INTO market_ohlcv_cache (cache_key, symbol, period, interval, source, fetched_at, latest_bar, bars, ohlcv_json)
               VALUES (?, ?, ?, '1d', 'test', '2026-12-11T00:00:00', ?, ?, ?)""",
            ("TESTFAST.NS|1y|1d", "TESTFAST.NS", "1y", "2026-12-11", len(rows_1y), json.dumps(rows_1y)),
        )

    loaded = _load_fast_ohlcv_rows(["TESTFAST.NS"], period="5y")
    assert "TESTFAST.NS" in loaded
    assert len(loaded["TESTFAST.NS"]) == 3
    assert loaded["TESTFAST.NS"][-1][0].startswith("2026-12-11")
    assert loaded["TESTFAST.NS"][-1][4] == 107.0


def test_load_fast_ohlcv_rows_large_universe_chunked_fallback(tmp_path, monkeypatch):
    """Reproduce 521-vs-520 SQLite binding mismatch when >400 symbols fall through 5y -> 2y -> 1y."""
    import json
    from backend.db import ensure_db, get_db
    from backend.cyclical import _load_fast_ohlcv_rows

    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    ensure_db()

    syms = [f"SYM{i:03d}.NS" for i in range(525)]
    sample_2y = [["2025-12-01T00:00:00", 100.0, 102.0, 99.0, 101.0, 1000.0]]
    sample_1y = [["2026-12-11T00:00:00", 102.0, 105.0, 101.0, 104.0, 1500.0]]

    rows_to_insert = []
    for idx, s in enumerate(syms):
        per = "2y" if idx < 5 else "1y"
        payload = sample_2y if idx < 5 else sample_1y
        last_dt = "2025-12-01" if idx < 5 else "2026-12-11"
        rows_to_insert.append((f"{s}|{per}|1d", s, per, "1d", "test", "2026-12-11T00:00:00", last_dt, 1, json.dumps(payload)))

    with get_db() as conn:
        conn.executemany(
            """INSERT INTO market_ohlcv_cache
               (cache_key, symbol, period, interval, source, fetched_at, latest_bar, bars, ohlcv_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            rows_to_insert,
        )

    with patch("yfinance.download", return_value=pd.DataFrame()):
        loaded = _load_fast_ohlcv_rows(syms, period="5y")
    assert len(loaded) == 525
    assert loaded["SYM000.NS"][-1][4] == 101.0
    assert loaded["SYM524.NS"][-1][4] == 104.0
