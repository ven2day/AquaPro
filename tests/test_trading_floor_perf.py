"""Tests for aquapro.trading_floor SQL fix & N+1 removal (Task 9)."""

from __future__ import annotations

from unittest.mock import patch

import numpy as np
import pandas as pd


def _sample_df(n: int = 80) -> pd.DataFrame:
    idx = pd.date_range("2026-01-01", periods=n, freq="B")
    close = 100.0 + np.linspace(0, 15, n)
    return pd.DataFrame(
        {"Open": close - 0.5, "High": close + 1.0, "Low": close - 1.0, "Close": close, "Volume": np.full(n, 100_000.0)},
        index=idx,
    )


def test_task9_ensure_defaults_sql_precedence_and_zero_n_plus_one(tmp_path, monkeypatch):
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))

    from backend.db import ensure_db, get_db
    from aquapro.trading_floor import FloorAccount, run_floor_tick

    ensure_db()
    FloorAccount.ensure_defaults()

    # Insert mixed logs containing "nan" across log_type='trade', 'research', and 'snapshot'
    with get_db() as conn:
        conn.execute(
            "INSERT INTO aquapro_floor_logs (account_name, log_type, message) VALUES (?, ?, ?)",
            ("warren", "trade", "Financial analysis: Reliance revenue beat"),
        )
        conn.execute(
            "INSERT INTO aquapro_floor_logs (account_name, log_type, message) VALUES (?, ?, ?)",
            ("george", "research", "Detected nan in external note, kept for audit"),
        )
        conn.execute(
            "INSERT INTO aquapro_floor_logs (account_name, log_type, message) VALUES (?, ?, ?)",
            ("warren", "snapshot", "Snapshot ₹nan corrupted"),
        )
        conn.execute(
            "INSERT INTO aquapro_floor_logs (account_name, log_type, message) VALUES (?, ?, ?)",
            ("ray", "snapshot", "Snapshot nan corrupted"),
        )

    FloorAccount.ensure_defaults()

    with get_db() as conn:
        remaining = conn.execute("SELECT account_name, log_type, message FROM aquapro_floor_logs ORDER BY id").fetchall()
    msgs = [(r["log_type"], r["message"]) for r in remaining]
    assert ("trade", "Financial analysis: Reliance revenue beat") in msgs
    assert ("research", "Detected nan in external note, kept for audit") in msgs
    assert all(m[0] != "snapshot" for m in msgs)

    # Verify zero ensure_defaults() calls during run_floor_tick after startup
    df = _sample_df(80)
    calls = 0
    orig_ensure = FloorAccount.ensure_defaults.__func__

    @classmethod  # type: ignore[misc]
    def tracked_ensure(cls):
        nonlocal calls
        calls += 1
        return orig_ensure(cls)

    with (
        patch.object(FloorAccount, "ensure_defaults", tracked_ensure),
        patch("aquapro.indicators.get_history", return_value=df),
        patch("aquapro.trading_floor.get_latest_price", return_value=115.0),
        patch("backend.market_regime.get_current_regime", return_value={"regime": "BULL"}),
    ):
        res = run_floor_tick(market_open=False, candidate_symbols=["RELIANCE", "TCS"])
        assert len(res["accounts"]) == 4

    assert calls == 0, f"Expected 0 ensure_defaults calls during run_floor_tick after init, got {calls}"
