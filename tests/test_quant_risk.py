"""Unit and API tests for NSE statutory cost model, ADV slippage, ATR risk sizing, and L3 hard SL."""

from __future__ import annotations

from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest


def _sample_hist(days: int = 30, price: float = 1000.0, volume: float = 500_000.0) -> pd.DataFrame:
    idx = pd.date_range("2026-11-01", periods=days, freq="B")
    return pd.DataFrame(
        {
            "Open": np.full(days, price * 0.995),
            "High": np.full(days, price * 1.01),
            "Low": np.full(days, price * 0.99),
            "Close": np.full(days, price),
            "Volume": np.full(days, volume),
        },
        index=idx,
    )


def test_nse_statutory_cost_and_adv_slippage():
    from backend.quant_risk import estimate_nse_roundtrip_cost

    liquid_hist = _sample_hist(price=1000.0, volume=500_000.0)  # ADV = 50 Cr
    res = estimate_nse_roundtrip_cost(100_000.0, mode="delivery", hist=liquid_hist)
    assert res["adv_20d_cr"] == pytest.approx(50.0, abs=0.5)
    assert res["liquidity_flag"] == "OK"
    # 0.20% STT + 0.015% Stamp + Exch/SEBI/GST + Rs 21.83 DP ~ Rs 244.4 on 1L
    assert res["breakdown"]["stt_inr"] == pytest.approx(200.0, abs=0.1)
    assert res["breakdown"]["stamp_duty_inr"] == pytest.approx(15.0, abs=0.1)
    assert res["breakdown"]["dp_charge_inr"] == pytest.approx(21.83, abs=0.01)
    assert 0.23 < res["statutory_cost_pct"] < 0.28
    assert res["total_cost_pct"] >= res["statutory_cost_pct"]

    thin_hist = _sample_hist(price=50.0, volume=100_000.0)  # ADV = 0.5 Cr
    thin_res = estimate_nse_roundtrip_cost(100_000.0, mode="delivery", hist=thin_hist)
    assert thin_res["liquidity_flag"] == "ILLIQUID_MICROCAP"
    assert thin_res["impact_slippage_pct"] > res["impact_slippage_pct"]


def test_risk_position_size_and_portfolio_heat_cap():
    from backend.quant_risk import compute_risk_position_size

    # Capital 5,00,000; 1% risk = Rs 5,000; entry=1000, SL=950 (dist=50) -> 100 shares = Rs 1,00,000 (20%)
    res = compute_risk_position_size(
        capital_inr=500_000.0,
        risk_pct=1.0,
        entry_price=1000.0,
        stop_loss_price=950.0,
        target_price=1100.0,
        max_position_pct=20.0,
        max_portfolio_heat_pct=6.0,
        open_positions=[{"quantity": 300, "average_price": 1000.0, "stop_loss_price": 900.0}],  # Rs 30,000 = 6.0% heat
    )
    assert res["ok"] is True
    assert res["shares"] == 100
    assert res["open_heat_pct"] == pytest.approx(6.0, abs=0.05)
    assert res["projected_heat_pct"] == pytest.approx(7.0, abs=0.05)
    assert res["heat_breached"] is True
    assert res["rr_gross"] == pytest.approx(2.0, abs=0.01)
    assert res["rr_net"] < res["rr_gross"]


def test_l3_hard_stop_loss_override():
    from aquapro.protection import evaluate_protection

    ind = {
        "price": 75.0,
        "score": 45,
        "reversal_prob": 65,
        "rsi": {"value": 30},
        "signals": {"bull_pct": 40, "bearish": 6},
        "recommendation": "HOLD",
        "trade_plan": {"rr_ratio": 1.0},
    }
    deep_pos = {"symbol": "NHPC", "category": "DEEP_LOSS", "pnl_pct": -22.0, "sector": "Power", "qty": 100}

    legacy = evaluate_protection(
        "NHPC",
        ind,
        deep_pos,
        {"regime": "BEAR", "nifty_change": -0.5},
        enforce_hard_stop=False,
    )
    assert legacy["layer"] == "L3_DEEP_BEAR"
    assert legacy["action"] == "HOLD"

    strict = evaluate_protection(
        "NHPC",
        ind,
        deep_pos,
        {"regime": "BEAR", "nifty_change": -0.5},
        enforce_hard_stop=True,
        hard_stop_loss_pct=15.0,
    )
    assert strict["layer"] == "L3_HARD_STOP"
    assert strict["action"] == "SELL"


def test_risk_position_size_api_endpoint(monkeypatch, tmp_path):
    from tests._support import csrf_headers, fresh_test_client, login

    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    monkeypatch.delenv("TRADINGAGENTS_AUTH_PASSWORD", raising=False)
    monkeypatch.delenv("TRADINGAGENTS_LOCAL_AUTH_SECRET", raising=False)
    monkeypatch.setenv("TRADINGAGENTS_ENV", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_MODE", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_SECRET", "test-auth-secret-not-for-production")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_USERNAME", "test-user")

    hist = _sample_hist(price=1000.0, volume=400_000.0)
    with fresh_test_client() as client:
        login(client)
        headers = csrf_headers(client)
        with patch("backend.market_cache.get_history", return_value=hist):
            r = client.post(
                "/api/aquapro/risk/position-size",
                json={
                    "symbol": "RELIANCE",
                    "capital_inr": 500000,
                    "risk_pct": 1.0,
                    "entry_price": 1000,
                    "stop_loss_price": 950,
                    "target_price": 1100,
                },
                headers=headers,
            )
    assert r.status_code == 200
    body = r.json()
    assert body["shares"] == 100
    assert body["nse_costs"]["statutory_cost_inr"] > 0
    assert body["nse_costs"]["adv_20d_cr"] == pytest.approx(40.0, abs=0.5)


def test_symbol_swing_history_endpoint(monkeypatch, tmp_path):
    from tests._support import csrf_headers, fresh_test_client, login

    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    monkeypatch.delenv("TRADINGAGENTS_AUTH_PASSWORD", raising=False)
    monkeypatch.delenv("TRADINGAGENTS_LOCAL_AUTH_SECRET", raising=False)
    monkeypatch.setenv("TRADINGAGENTS_ENV", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_MODE", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_SECRET", "test-auth-secret-not-for-production")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_USERNAME", "test-user")

    # 1250 business days (~5 years) with deterministic weekly oscillation
    days = 1250
    idx = pd.date_range("2021-12-01", periods=days, freq="B")
    base = 700.0 + 60.0 * np.sin(np.arange(days) * 0.6)
    df = pd.DataFrame(
        {
            "Open": base * 0.99,
            "High": base * 1.03,
            "Low": base * 0.97,
            "Close": base,
            "Volume": np.full(days, 300_000.0),
        },
        index=idx,
    )

    with fresh_test_client() as client:
        login(client)
        headers = csrf_headers(client)
        with patch("backend.market_cache.get_history", return_value=df):
            r = client.get("/api/universes/swing-history/AVANTIFEED", headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert body["symbol"] == "AVANTIFEED"
    for k in ("1y", "2y", "3y", "5y"):
        assert k in body["horizons"]
        ext = body["horizons"][k]["period_extremes"]
        assert ext["low_price"] < body["current_price"] or ext["low_price"] > 0
        assert ext["high_price"] >= ext["low_price"]
        assert len(body["horizons"][k]["yearly_breakdown"]) >= 1
        assert len(body["horizons"][k]["recent_weeks"]) >= 5
        assert len(body["horizons"][k]["weekly_accuracy"]["hit_rates"]) == 5
        assert len(body["horizons"][k]["price_series"]) >= 10
        zz7 = body["horizons"][k]["zigzag"]["7"]["pivots"]
        assert len(zz7) >= 2
        for a, b in zip(zz7, zz7[1:]):
            assert a["type"] != b["type"]
        proj = body["horizons"][k]["next_swing_projection"]
        assert proj["projected_top"]["target_price"] > body["current_price"]
        assert 0 < proj["projected_bottom"]["target_price"] < body["current_price"]
        assert "rsi" in proj["drivers"]
        wf = body["horizons"][k]["walkforward_backtest"]
        assert wf["total_checkpoints"] >= 5
        assert 0.0 <= wf["bias_accuracy_pct"] <= 100.0
        for row in wf["rows"]:
            assert row["date"] < body["latest_date"]
            assert row["first_hit"] in ("TOP_FIRST", "BOTTOM_FIRST", "NEITHER")
        pred_zz = body["horizons"][k]["predicted_zigzag"]
        assert len(pred_zz) >= 5
        assert all(p["type"] in ("PRED_TOP", "PRED_BOTTOM") and 0.0 <= p["x"] <= 1.0 for p in pred_zz)
    assert "score" in body["technical_snapshot"]
