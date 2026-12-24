"""Tests for the upgraded Paper Trading Desk backend API & mark-to-market ledger."""

from unittest.mock import patch

import numpy as np
import pandas as pd


def _sample_df(close_last: float = 110.0) -> pd.DataFrame:
    idx = pd.bdate_range(end="2026-12-23", periods=40)
    closes = np.linspace(100.0, close_last, 40)
    return pd.DataFrame(
        {
            "Open": closes - 0.5,
            "High": closes + 2.0,
            "Low": closes - 2.0,
            "Close": closes,
            "Volume": np.full(40, 100000.0),
        },
        index=idx,
    )


def test_paper_trading_desk_sizing_mtm_close_and_bulk_delete(tmp_path, monkeypatch):
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    monkeypatch.delenv("TRADINGAGENTS_AUTH_PASSWORD", raising=False)
    monkeypatch.delenv("TRADINGAGENTS_LOCAL_AUTH_SECRET", raising=False)
    monkeypatch.setenv("TRADINGAGENTS_ENV", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_MODE", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_SECRET", "test-auth-secret-not-for-production")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_USERNAME", "test-user")

    from backend.db import ensure_db, list_paper_trades
    from backend.simulation import (
        close_paper_trade,
        enrich_paper_trades,
        open_paper_trade,
        paper_trading_stats,
    )
    from tests._support import csrf_headers, fresh_test_client, login

    ensure_db()
    entry_df = _sample_df(100.0)
    live_df = _sample_df(112.0)

    with patch("backend.simulation.get_history", return_value=entry_df):
        opened = open_paper_trade(
            ticker="RELIANCE",
            source="manual",
            signal="BUY",
            timeframe="1d",
            capital_inr=50000.0,
        )

    assert opened["ok"] is True
    assert opened["quantity"] == 500
    assert opened["entry_price"] == 100.0
    assert opened["stop_loss"] < 100.0
    assert opened["target_1"] > 100.0

    with patch("backend.simulation.get_cached_history_only", return_value=live_df):
        enriched = enrich_paper_trades(list_paper_trades())
        assert len(enriched) == 1
        assert enriched[0]["current_price"] == 112.0
        assert enriched[0]["live_pnl_pct"] == 12.0
        assert enriched[0]["live_pnl_inr"] == 6000.0

        stats = paper_trading_stats()
        assert stats["live_summary"]["active_count"] == 1
        assert stats["live_summary"]["unrealized_pnl_inr"] == 6000.0

    with patch("backend.simulation.get_history", return_value=live_df):
        closed = close_paper_trade(opened["trade_id"])
    assert closed["ok"] is True
    assert closed["close_price"] == 112.0
    assert closed["pnl_pct"] == 12.0

    with fresh_test_client() as client:
        login(client)
        headers = csrf_headers(client)

        res_list = client.get("/api/simulation/paper-trades", headers=headers)
        assert res_list.status_code == 200
        rows = res_list.json()["trades"]
        assert rows[0]["status"] == "manually_closed"
        assert rows[0]["close_price"] == 112.0
        assert rows[0]["closed_pnl_pct"] == 12.0

        res_del = client.post(
            "/api/simulation/paper-trades/bulk-delete",
            json={"status": "closed"},
            headers=headers,
        )
        assert res_del.status_code == 200
        assert res_del.json()["deleted"] == 1
        assert list_paper_trades() == []
