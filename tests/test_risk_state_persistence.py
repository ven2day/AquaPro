"""Task 10: Persist day_pnl_pct and day_trades across restarts and roll over on new trading days."""

from __future__ import annotations

import tempfile
from datetime import date
from unittest.mock import patch

import pytest

from aquapro.protection import PositionIntel, evaluate_protection
from aquapro.risk_state import RiskStateStore, rollover_risk_states
from backend.db import ensure_db


@pytest.fixture()
def isolated_db(monkeypatch):
    with tempfile.TemporaryDirectory() as tmp:
        monkeypatch.setenv("AQUAPRO_HOME", tmp)
        monkeypatch.setenv("TRADINGAGENTS_HOME", tmp)
        ensure_db()
        yield tmp


def test_pnl_persists_across_restart(isolated_db):
    d1 = date(2026, 12, 18)
    with patch("backend.market_cache.expected_latest_trading_day", return_value=d1):
        store1 = RiskStateStore(account_id="main")
        store1.set(day_pnl_pct=-3.0, day_trades=2)

        # Simulate process restart with a brand-new RiskStateStore instance and startup rollover
        rollover_risk_states()
        store2 = RiskStateStore(account_id="main")
        state = store2.get()
        assert state["trading_day"] == "2026-12-18"
        assert state["day_pnl_pct"] == pytest.approx(-3.0)
        assert state["day_trades"] == 2

        # evaluate_protection automatically picks up persisted -3.0% day_pnl_pct
        flat = PositionIntel().classify("RELIANCE", 0.0, 0.0, 1250.0)
        ind = {"price": 1250.0, "score": 80, "reversal_prob": 10, "rsi": {"value": 55}, "signals": {"bull_pct": 85}, "recommendation": "STRONG_BUY", "trade_plan": {"rr_ratio": 2.0}}
        dec = evaluate_protection("RELIANCE", ind, flat, {"regime": "BULL"}, account_id="main")
        assert dec["layer"] == "L1_CIRCUIT_BREAKER"
        assert dec["action"] == "WAIT"


def test_new_trading_day_resets(isolated_db):
    d_minus_1 = date(2026, 12, 17)
    d_today = date(2026, 12, 18)

    with patch("backend.market_cache.expected_latest_trading_day", return_value=d_minus_1):
        store = RiskStateStore(account_id="main")
        store.set(day_pnl_pct=-4.2, day_trades=3)
        assert store.get()["day_pnl_pct"] == pytest.approx(-4.2)

    with patch("backend.market_cache.expected_latest_trading_day", return_value=d_today):
        # First call on D automatically rolls over to fresh 0.0 row
        fresh_store = RiskStateStore(account_id="main")
        state = fresh_store.get()
        assert state["trading_day"] == "2026-12-18"
        assert state["day_pnl_pct"] == 0.0
        assert state["day_trades"] == 0

        # Startup rollover also resets any lagging accounts cleanly
        rollover_risk_states()
        assert RiskStateStore(account_id="main").get()["day_pnl_pct"] == 0.0
