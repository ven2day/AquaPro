"""Tests for Task 15 consolidation of duplicate risk/trader/research/TA modules."""

from __future__ import annotations

import math
from unittest.mock import patch

import numpy as np
import pandas as pd

from tests._support import csrf_headers, fresh_test_client, login


def test_role_reexport_shims_point_to_canonical_owners():
    from aquapro.protection import (
        create_aggressive_debator as canon_agg,
        create_conservative_debator as canon_cons,
        create_neutral_debator as canon_neu,
    )
    from aquapro.trading_floor import create_trader as canon_trader
    from aquapro.ai_council import (
        create_bear_researcher as canon_bear,
        create_bull_researcher as canon_bull,
        create_portfolio_manager as canon_pm,
        create_research_manager as canon_res_mgr,
    )
    from tradingagents.agents.risk_mgmt.aggressive_debator import create_aggressive_debator as shim_agg
    from tradingagents.agents.risk_mgmt.conservative_debator import create_conservative_debator as shim_cons
    from tradingagents.agents.risk_mgmt.neutral_debator import create_neutral_debator as shim_neu
    from tradingagents.agents.trader.trader import create_trader as shim_trader
    from tradingagents.agents.researchers.bull_researcher import create_bull_researcher as shim_bull
    from tradingagents.agents.researchers.bear_researcher import create_bear_researcher as shim_bear
    from tradingagents.agents.managers.portfolio_manager import create_portfolio_manager as shim_pm
    from tradingagents.agents.managers.research_manager import create_research_manager as shim_res_mgr

    assert shim_agg is canon_agg
    assert shim_cons is canon_cons
    assert shim_neu is canon_neu
    assert shim_trader is canon_trader
    assert shim_bull is canon_bull
    assert shim_bear is canon_bear
    assert shim_pm is canon_pm
    assert shim_res_mgr is canon_res_mgr


def test_stockstats_utils_uses_aquapro_indicators_without_stockstats():
    from tradingagents.dataflows.stockstats_utils import StockstatsUtils

    n = 240
    dates = pd.date_range("2025-01-01", periods=n, freq="B")
    close = np.linspace(100.0, 145.0, n) + np.sin(np.arange(n) * 0.2) * 3.0
    df = pd.DataFrame(
        {
            "Date": dates.strftime("%Y-%m-%d"),
            "Open": close - 0.5,
            "High": close + 1.5,
            "Low": close - 1.5,
            "Close": close,
            "Volume": np.full(n, 150_000.0),
        }
    )
    target_date = dates[-1].strftime("%Y-%m-%d")

    with patch("tradingagents.dataflows.stockstats_utils.load_ohlcv", return_value=df):
        sma50 = StockstatsUtils.get_stock_stats("RELIANCE.NS", "close_50_sma", target_date)
        rsi = StockstatsUtils.get_stock_stats("RELIANCE.NS", "rsi", target_date)
        macd = StockstatsUtils.get_stock_stats("RELIANCE.NS", "macd", target_date)
        boll = StockstatsUtils.get_stock_stats("RELIANCE.NS", "boll", target_date)
        atr = StockstatsUtils.get_stock_stats("RELIANCE.NS", "atr", target_date)
        holiday = StockstatsUtils.get_stock_stats("RELIANCE.NS", "rsi", "2020-01-01")

    assert isinstance(sma50, float) and math.isfinite(sma50)
    assert isinstance(rsi, float) and 0.0 <= rsi <= 100.0
    assert isinstance(macd, float) and math.isfinite(macd)
    assert isinstance(boll, float) and math.isfinite(boll)
    assert isinstance(atr, float) and atr > 0.0
    assert isinstance(holiday, str) and "Not a trading day" in holiday


def test_market_data_indicators_endpoint_computes_chart_series(tmp_path, monkeypatch):
    import backend.db as db

    db_file = str(tmp_path / "trading_agent.db")
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_DB_PATH", db_file)
    monkeypatch.setattr(db, "DB_PATH", db_file)
    candles = []
    base_ts = 1735689600
    for i in range(120):
        px = 200.0 + i * 0.4 + math.sin(i * 0.25) * 4.0
        candles.append(
            {
                "time": base_ts + i * 86400,
                "open": round(px - 0.5, 2),
                "high": round(px + 1.8, 2),
                "low": round(px - 1.6, 2),
                "close": round(px, 2),
                "volume": 100_000 + i * 500,
            }
        )

    with fresh_test_client() as client:
        login(client)
        resp = client.post(
            "/api/market-data/indicators",
            headers=csrf_headers(client),
            json={
                "candles": candles,
                "indicators": [
                    {"id": "sma", "params": {"length": 20}},
                    {"id": "ema", "params": {"length": 12}},
                    {"id": "bollinger", "params": {"length": 20, "mult": 2}},
                    {"id": "rsi", "params": {"length": 14}},
                    {"id": "macd", "params": {"fast": 12, "slow": 26, "signal": 9}},
                    {"id": "supertrend", "params": {"length": 10, "mult": 3}},
                ],
            },
        )
    assert resp.status_code == 200
    series = resp.json()["series"]
    assert set(series.keys()) == {"sma", "ema", "bollinger", "rsi", "macd", "supertrend"}
    assert len(series["sma"][0]["data"]) == 120 - 19
    assert len(series["bollinger"]) == 3
    assert all(0.0 <= pt["value"] <= 100.0 for pt in series["rsi"][0]["data"])
    assert len(series["macd"]) == 2
    assert len(series["supertrend"][0]["data"]) > 90
