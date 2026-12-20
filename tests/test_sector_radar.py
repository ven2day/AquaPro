"""Tests for Sector Radar RRG rotation, breadth, and intra-sector UP/DOWN stock predictor."""

from __future__ import annotations

import tempfile
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest


def _make_df(closes: np.ndarray, volumes: np.ndarray | None = None) -> pd.DataFrame:
    dates = pd.date_range("2026-01-01", periods=len(closes), freq="B")
    vols = volumes if volumes is not None else np.full(len(closes), 1_000_000.0)
    return pd.DataFrame(
        {
            "Open": closes * 0.995,
            "High": closes * 1.01,
            "Low": closes * 0.99,
            "Close": closes,
            "Volume": vols,
        },
        index=dates,
    )


@pytest.fixture()
def radar_env(monkeypatch):
    with tempfile.TemporaryDirectory() as tmp:
        monkeypatch.setenv("AQUAPRO_HOME", tmp)
        monkeypatch.setenv("TRADINGAGENTS_HOME", tmp)
        from backend.db import ensure_db

        ensure_db()
        yield tmp


def test_sector_radar_identifies_improving_sector_and_up_down_stocks(radar_env):
    from backend.sector_radar import get_sector_drilldown, get_sector_radar_overview

    n = 120
    # Flat benchmark NIFTY 50
    nifty = np.linspace(22000.0, 22400.0, n)

    # Sector 1 (sector_it_tech): downtrend first 90 bars, sharp rotation UP in last 30 bars -> IMPROVING / LEADING
    it_bull_1 = np.concatenate([np.linspace(1200, 1000, 90), np.linspace(1005, 1320, 30)])
    it_bull_2 = np.concatenate([np.linspace(900, 820, 90), np.linspace(825, 1040, 30)])
    it_bear = np.concatenate([np.linspace(600, 620, 80), np.linspace(615, 480, 40)])

    # Sector 2 (sector_banking): weak downtrend -> LAGGING / AVOID
    bk_weak_1 = np.linspace(1000, 810, n)
    bk_weak_2 = np.linspace(500, 410, n)

    vol_surge = np.full(n, 500_000.0)
    vol_surge[-1] = 1_500_000.0

    mock_frames = {
        "^NSEI": _make_df(nifty),
        "TCS.NS": _make_df(it_bull_1, vol_surge),
        "INFY.NS": _make_df(it_bull_2, vol_surge),
        "WIPRO.NS": _make_df(it_bear, vol_surge),
        "HDFCBANK.NS": _make_df(bk_weak_1),
        "SBIN.NS": _make_df(bk_weak_2),
    }
    mock_deliv = {
        "TCS": {"deliv_zscore": 1.8, "deliv_pct": 64.0},
        "INFY": {"deliv_zscore": 1.1, "deliv_pct": 58.0},
        "WIPRO": {"deliv_zscore": -0.9, "deliv_pct": 32.0},
    }

    with patch("backend.sector_radar.prefetch_histories", return_value=mock_frames), patch(
        "backend.sector_radar.get_delivery_metrics_batch", return_value=mock_deliv
    ):
        ov = get_sector_radar_overview(force_refresh=True)
        assert ov["sectors_count"] >= 2
        by_slug = {s["slug"]: s for s in ov["sectors"]}

        it = by_slug["sector_it_tech"]
        bk = by_slug["sector_banking"]
        assert it["potential_score"] > bk["potential_score"]
        assert it["quadrant"] in ("LEADING", "IMPROVING")
        assert bk["quadrant"] in ("LAGGING", "WEAKENING")
        assert it["pct_above_20dma"] > bk["pct_above_20dma"]

        drill = get_sector_drilldown("sector_it_tech", force_refresh=True)
        sec = drill["sector"]
        assert sec["top_up_stocks"][0]["symbol"] in ("TCS", "INFY")
        assert sec["top_up_stocks"][0]["outlook"] in ("STRONG_UP", "EARLY_UP")
        assert sec["top_down_stocks"][0]["symbol"] == "WIPRO"
        assert sec["top_down_stocks"][0]["down_score"] > sec["top_down_stocks"][0]["up_score"]


def test_sector_radar_api_routes(radar_env, monkeypatch):
    import backend.app  # noqa: F401
    from tests._support import csrf_headers, fresh_test_client, login

    monkeypatch.delenv("TRADINGAGENTS_AUTH_PASSWORD", raising=False)
    monkeypatch.delenv("TRADINGAGENTS_LOCAL_AUTH_SECRET", raising=False)
    monkeypatch.setenv("TRADINGAGENTS_ENV", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_MODE", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_SECRET", "test-auth-secret-not-for-production")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_USERNAME", "test-user")

    n = 90
    nifty = np.linspace(22000.0, 22300.0, n)
    tcs = np.linspace(3500.0, 4100.0, n)
    mock_frames = {"^NSEI": _make_df(nifty), "TCS.NS": _make_df(tcs)}

    with fresh_test_client() as client:
        login(client)
        headers = csrf_headers(client)
        with patch("backend.sector_radar.prefetch_histories", return_value=mock_frames), patch(
            "backend.sector_radar.get_delivery_metrics_batch", return_value={}
        ):
            res = client.get("/api/strategies/sector-radar", headers=headers)
            assert res.status_code == 200, res.text
            data = res.json()
            assert data["sectors_count"] >= 1

            res2 = client.get("/api/strategies/sector-radar/sector_it_tech", headers=headers)
            assert res2.status_code == 200, res2.text
            assert res2.json()["sector"]["slug"] == "sector_it_tech"
