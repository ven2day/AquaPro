"""Tests for NSE ETF Research engine and /api/etfs endpoints."""

from __future__ import annotations

from unittest.mock import patch

import numpy as np
import pandas as pd


def _mock_df(start_px: float = 250.0, end_px: float = 290.0, avg_vol: float = 200000.0) -> pd.DataFrame:
    idx = pd.bdate_range(end="2026-12-29", periods=250)
    closes = np.linspace(start_px, end_px, 250)
    return pd.DataFrame(
        {
            "Open": closes * 0.995,
            "High": closes * 1.01,
            "Low": closes * 0.99,
            "Close": closes,
            "Volume": np.full(250, avg_vol),
        },
        index=idx,
    )


def test_etf_overview_compare_and_api(tmp_path, monkeypatch):
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    monkeypatch.delenv("TRADINGAGENTS_AUTH_PASSWORD", raising=False)
    monkeypatch.delenv("TRADINGAGENTS_LOCAL_AUTH_SECRET", raising=False)
    monkeypatch.setenv("TRADINGAGENTS_ENV", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_MODE", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_SECRET", "test-auth-secret-not-for-production")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_USERNAME", "test-user")

    from backend.db import ensure_db
    import backend.etfs  # noqa: F401
    from tests._support import csrf_headers, fresh_test_client, login

    ensure_db()
    frames = {
        "NIFTYBEES.NS": _mock_df(240.0, 270.0, 500000.0),
        "AUTOBEES.NS": _mock_df(240.0, 288.0, 200000.0),   # ~₹5.76 Cr/day
        "AUTOIETF.NS": _mock_df(24.0, 28.8, 400000.0),     # ~₹1.15 Cr/day
    }

    with patch("backend.etfs.prefetch_histories", return_value=frames):
        with fresh_test_client() as client:
            login(client)
            headers = csrf_headers(client)

            ov = client.get("/api/etfs/overview", headers=headers)
            assert ov.status_code == 200
            data = ov.json()
            assert data["counts"]["total"] == 25
            assert len(data["risk_ladder"]) == 7
            assert len(data["nifty50_vs_100"]) == 5
            nifty = next(r for r in data["etfs"] if r["symbol"] == "NIFTYBEES")
            assert nifty["signal"] in ("STRONG BUY", "BUY", "HOLD", "SELL", "STRONG SELL")
            assert nifty["liquidity"] == "HIGH"

            cmp_res = client.get("/api/etfs/compare?a=AUTOBEES&b=AUTOIETF", headers=headers)
            assert cmp_res.status_code == 200
            c = cmp_res.json()
            assert c["same_index"] is True
            assert c["liquidity_winner"] == "AUTOBEES"
            assert c["expense_winner"] == "AUTOIETF"
