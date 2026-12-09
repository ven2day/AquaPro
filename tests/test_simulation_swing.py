"""Tests for 30-day swing path tracking, false-stop recovery, strategy attribution, and Gemini grounding."""

from __future__ import annotations

import json
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pytest


@pytest.fixture()
def isolated_home(monkeypatch):
    with tempfile.TemporaryDirectory() as tmp:
        monkeypatch.setenv("AQUAPRO_HOME", tmp)
        monkeypatch.setenv("TRADINGAGENTS_HOME", tmp)
        from backend.db import ensure_db

        ensure_db()
        yield tmp


def _make_daily_false_stop_arrays():
    """Construct 245 daily OHLCV bars with an uptrend + volume spike at bar 205, an early dip below SL, then +18% rally."""
    n = 245
    opens = np.full(n, 100.0, dtype=float)
    highs = np.full(n, 101.0, dtype=float)
    lows = np.full(n, 99.0, dtype=float)
    closes = np.full(n, 100.0, dtype=float)
    volumes = np.full(n, 100_000.0, dtype=float)

    # Gradual rise from bar 0..204 so SMA50 > SMA200 at bar 205
    for i in range(205):
        c = 80.0 + i * 0.15
        opens[i] = c - 0.3
        closes[i] = c
        highs[i] = c + 0.8
        lows[i] = c - 0.8

    # Bar 205: bullish surge (+2%) + 3x volume spike -> triggers BUY/STRONG BUY
    idx = 205
    prev_c = closes[idx - 1]
    c_sig = round(prev_c * 1.022, 2)
    opens[idx] = prev_c * 1.002
    closes[idx] = c_sig
    highs[idx] = c_sig * 1.005
    lows[idx] = prev_c * 0.998
    volumes[idx] = 350_000.0

    # Future bars 206..244 (39 bars ahead):
    # Bar +1 (idx+1): slight pullback
    closes[idx + 1] = c_sig * 0.992
    opens[idx + 1] = c_sig
    highs[idx + 1] = c_sig * 1.002
    lows[idx + 1] = c_sig * 0.988

    # Bar +2 (idx+2): sharp shakeout wick down -4.2% (hits SL cleanly)
    closes[idx + 2] = c_sig * 0.970
    opens[idx + 2] = c_sig * 0.990
    highs[idx + 2] = c_sig * 0.992
    lows[idx + 2] = c_sig * 0.958

    # Bar +3 (idx+3): continues slightly weak
    closes[idx + 3] = c_sig * 0.985
    opens[idx + 3] = c_sig * 0.972
    highs[idx + 3] = c_sig * 0.990
    lows[idx + 3] = c_sig * 0.968

    # Bars +4..+35: strong recovery & rally peaking at +19% around bar +18, ending +15% at +30d
    for step in range(4, n - idx):
        if step <= 18:
            mult = 0.99 + (step - 3) * (0.20 / 15.0)
        elif step <= 30:
            mult = 1.19 - (step - 18) * (0.04 / 12.0)
        else:
            mult = 1.15
        c = c_sig * mult
        closes[idx + step] = c
        opens[idx + step] = c * 0.995
        highs[idx + step] = c * 1.005
        lows[idx + step] = c * 0.990

    dates = [f"2026-{(i // 28) + 1:02d}-{(i % 28) + 1:02d}" for i in range(n)]
    return idx, dates, opens, highs, lows, closes, volumes


def test_evaluate_stock_at_index_tracks_full_swing_after_stop():
    from backend.simulation import _evaluate_stock_at_index

    idx, dates, opens, highs, lows, closes, volumes = _make_daily_false_stop_arrays()
    row = _evaluate_stock_at_index(
        ticker="MAXHEALTH",
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        date_strs=dates,
        target_idx_pos=idx,
        interval="1d",
    )
    assert row is not None
    assert row["signal"] in ("BUY", "STRONG BUY")
    assert row["trade_outcome"] == "STOP_HIT"
    assert row["bars_to_outcome"] == 2
    assert row["max_adverse_pct"] < -3.0

    # Full 30d swing path continues past the early SL hit
    assert row["trough_bar"] == 2
    assert row["trough_pct"] == pytest.approx(row["max_adverse_pct"], abs=0.05)
    assert row["peak_pct"] > 15.0
    assert row["peak_bar"] == 18
    assert row["recovery_bar"] is not None
    assert row["recovery_bar"] >= 4
    assert row["return_15d"] > 10.0
    assert row["return_30d"] > 10.0


def test_evaluate_stock_at_index_intraday_4h_swing():
    from backend.simulation import _evaluate_stock_at_index

    idx, _, opens, highs, lows, closes, volumes = _make_daily_false_stop_arrays()
    # Two 4h bars per trading day
    intraday_dates = [
        f"2026-{((i // 2) // 28) + 1:02d}-{((i // 2) % 28) + 1:02d} {('09:15' if i % 2 == 0 else '13:15')}"
        for i in range(len(closes))
    ]
    row = _evaluate_stock_at_index(
        ticker="INDHOTEL",
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        date_strs=intraday_dates,
        target_idx_pos=idx,
        interval="4h",
    )
    assert row is not None
    assert row["interval"] == "4h"
    assert row["trade_outcome"] == "STOP_HIT"
    assert row["peak_pct"] > 15.0
    assert row["peak_bar"] == 18
    assert row["return_10d"] is not None
    assert row["return_10d"] > 5.0


def test_summarize_recommender_backtest_rows_stop_recovery_ticker_strategy():
    from backend.simulation import summarize_recommender_backtest_rows

    rows = [
        {
            "ticker": "MAXHEALTH",
            "trade_date": "2026-10-09",
            "interval": "4h",
            "signal": "STRONG BUY",
            "score": 4.0,
            "entry_price": 892.45,
            "stop_loss": 866.52,
            "target_1": 931.35,
            "target_2": 957.28,
            "trade_outcome": "STOP_HIT",
            "bars_to_outcome": 3,
            "max_favorable_pct": 0.4,
            "max_adverse_pct": -3.1,
            "peak_pct": 22.4,
            "peak_bar": 52,
            "trough_pct": -6.2,
            "trough_bar": 8,
            "recovery_bar": 22,
            "return_1d": -3.05,
            "return_3d": -4.24,
            "return_5d": -5.12,
            "return_10d": -5.99,
            "return_15d": -1.11,
            "return_30d": 21.63,
            "triggered_signals": [
                {"type": "Near Major Support", "direction": "BULLISH", "value": "60d", "weight": 2.0},
                {"type": "Strong Uptrend", "direction": "BULLISH", "value": "SMA", "weight": 2.0},
            ],
        },
        {
            "ticker": "INDHOTEL",
            "trade_date": "2026-10-16",
            "interval": "4h",
            "signal": "STRONG BUY",
            "score": 4.5,
            "entry_price": 770.0,
            "stop_loss": 755.54,
            "target_1": 791.69,
            "target_2": 806.15,
            "trade_outcome": "STOP_HIT",
            "bars_to_outcome": 3,
            "max_favorable_pct": 0.2,
            "max_adverse_pct": -2.1,
            # Legacy NULL peak/trough fields test fallback helper
            "peak_pct": None,
            "peak_bar": None,
            "trough_pct": None,
            "trough_bar": None,
            "recovery_bar": None,
            "return_1d": -1.31,
            "return_3d": 1.88,
            "return_5d": 2.9,
            "return_10d": 6.87,
            "return_15d": 15.45,
            "return_30d": 19.16,
            "triggered_signals": [
                {"type": "Volume Spike (Bullish)", "direction": "BULLISH", "value": "2.4x", "weight": 2.0},
            ],
        },
        {
            "ticker": "JSWSTEEL",
            "trade_date": "2026-10-20",
            "interval": "4h",
            "signal": "BUY",
            "score": 3.0,
            "entry_price": 1000.0,
            "stop_loss": 975.0,
            "target_1": 1037.5,
            "target_2": 1062.5,
            "trade_outcome": "T2_HIT",
            "bars_to_outcome": 9,
            "max_favorable_pct": 6.8,
            "max_adverse_pct": -0.6,
            "peak_pct": 9.5,
            "peak_bar": 15,
            "trough_pct": -0.6,
            "trough_bar": 1,
            "recovery_bar": 2,
            "return_1d": 1.2,
            "return_3d": 3.1,
            "return_5d": 4.8,
            "return_10d": 6.2,
            "return_15d": 8.4,
            "return_30d": 7.1,
            "triggered_signals": [
                {"type": "20-Day Breakout", "direction": "BULLISH", "value": "+2%", "weight": 2.0},
                {"type": "Strong Uptrend", "direction": "BULLISH", "value": "SMA", "weight": 1.0},
            ],
        },
    ]

    summary = summarize_recommender_backtest_rows(rows)
    sr = summary["stop_recovery"]
    assert sr["stopped_total"] == 2
    assert sr["recovered_any"] == 2
    assert sr["recovered_30d"] == 2
    assert sr["recovered_30d_pct"] == 100.0
    assert sr["strong_recovered_30d"] == 2
    assert sr["recommended_sl_pct"] is not None
    assert sr["recommended_sl_pct"] > sr["avg_tight_sl_pct"]
    assert len(sr["false_stop_examples"]) == 2
    # Legacy row uses return_30d fallback for peak_pct
    indhotel_ex = next(x for x in sr["false_stop_examples"] if x["ticker"] == "INDHOTEL")
    assert indhotel_ex["peak_pct"] == pytest.approx(19.16)

    by_ticker = {t["ticker"]: t for t in summary["by_ticker"]}
    assert set(by_ticker.keys()) == {"MAXHEALTH", "INDHOTEL", "JSWSTEEL"}
    assert by_ticker["MAXHEALTH"]["best_horizon"] == "+30d"
    assert by_ticker["MAXHEALTH"]["recovered_after_stop"] == 1
    assert by_ticker["JSWSTEEL"]["best_horizon"] == "+15d"

    by_strat = {s["strategy"]: s for s in summary["by_strategy"]}
    assert "Support / RSI" in by_strat
    assert "Volume Surge" in by_strat
    assert "Breakout" in by_strat
    assert by_strat["Support / RSI"]["stop_recovery_rate"] == 100.0


def test_db_roundtrip_swing_columns(isolated_home):
    from backend.db import get_recommender_backtest, save_recommender_backtest_rows

    save_recommender_backtest_rows(
        [
            {
                "run_id": "bt_test_swing_1",
                "trade_date": "2026-10-09 09:15",
                "interval": "4h",
                "ticker": "MAXHEALTH",
                "signal": "STRONG BUY",
                "score": 4.0,
                "entry_price": 892.45,
                "stop_loss": 866.52,
                "target_1": 931.35,
                "target_2": 957.28,
                "trade_outcome": "STOP_HIT",
                "bars_to_outcome": 3,
                "max_favorable_pct": 0.4,
                "max_adverse_pct": -3.1,
                "peak_pct": 22.4,
                "peak_bar": 52,
                "trough_pct": -6.2,
                "trough_bar": 8,
                "recovery_bar": 22,
                "return_30d": 21.63,
                "confidence": "HIGH",
                "success_probability": 66,
                "triggered_signals": [{"type": "Near Major Support", "direction": "BULLISH", "weight": 2.0}],
            }
        ]
    )

    loaded = get_recommender_backtest("bt_test_swing_1")
    assert len(loaded) == 1
    row = loaded[0]
    assert row["peak_pct"] == pytest.approx(22.4)
    assert row["peak_bar"] == 52
    assert row["trough_pct"] == pytest.approx(-6.2)
    assert row["trough_bar"] == 8
    assert row["recovery_bar"] == 22


def test_advisor_grounding_and_schema(isolated_home):
    from google import genai
    from backend.db import set_setting
    from backend.routers.simulation import SimulationAdvisorRequest
    from backend.simulation import analyze_simulation_with_ai

    req = SimulationAdvisorRequest(universe="nifty50", web_grounding=True)
    assert req.web_grounding is True

    set_setting("api_key_google", "test-fake-gemini-key")

    calls: list[dict] = []

    class FakeModels:
        def generate_content(self, model, contents, config):
            calls.append({"model": model, "contents": contents, "config": config})
            has_tools = bool(getattr(config, "tools", None))
            if has_tools:
                chunk = SimpleNamespace(
                    web=SimpleNamespace(
                        uri="https://www.nseindia.com/example-catalyst",
                        title="NSE Q2 Results Catalyst",
                    )
                )
                cand = SimpleNamespace(grounding_metadata=SimpleNamespace(grounding_chunks=[chunk]))
                return SimpleNamespace(
                    text="- MAXHEALTH: Strong hospital occupancy growth supporting +30d recovery.",
                    candidates=[cand],
                    usage_metadata=SimpleNamespace(prompt_token_count=40, candidates_token_count=20),
                )
            payload = {
                "launch_status": "SELECTIVE",
                "confidence_score": 74,
                "headline": "Widen intraday stops to 4.5% to capture +15d/+30d recoveries.",
                "best_horizon": "+15d/+30d Swing",
                "best_signals": ["STRONG BUY", "Support / RSI"],
                "avoid_signals": ["SELL"],
                "stop_loss_guidance": "Tight 1.8% stops shook out before +15d/+30d recovery; use 4.5% buffer.",
                "swing_behavior_analysis": "Stocks dip early around bar 5-8 then rally strongly into bar 25-50.",
                "executive_summary": "Backtest shows early false stops recovering across +15d/+30d horizons.",
                "trade_selection_rules": ["Prefer Support / RSI setups with 4.5% SL buffer."],
                "risk_warnings": ["Watch earnings gap risk."],
                "recommended_trades": [
                    {
                        "ticker": "MAXHEALTH",
                        "action": "BUY",
                        "signal": "STRONG BUY",
                        "horizon": "+30d",
                        "score": 4.0,
                        "entry_price": 892.45,
                        "suggested_sl_pct": 5.2,
                        "catalyst_note": "Strong occupancy momentum",
                        "rationale": "Recovered +21.6% at +30d after initial shakeout.",
                    }
                ],
            }
            return SimpleNamespace(
                text=json.dumps(payload),
                candidates=[],
                usage_metadata=SimpleNamespace(prompt_token_count=120, candidates_token_count=80),
            )

    class FakeClient:
        def __init__(self, api_key):
            self.api_key = api_key
            self.models = FakeModels()

    fake_summary = {
        "launch_status": "SELECTIVE",
        "universe": "nifty50",
        "active_regime": "BULL",
        "best_horizon": {"horizon": "30d", "win_rate": 68.0, "avg_return": 5.4},
        "best_signals": ["STRONG BUY"],
        "avoid_signals": ["SELL"],
        "signal_ranking": [],
        "rules": ["Hold 15-30d"],
        "paper": {"total_trades": 0, "active": 0, "expired": 0, "horizon_5d": {}, "horizon_10d": {}},
        "backtest": {
            "run_id": "bt_mock",
            "interval": "4h",
            "start_date": "2026-10-01",
            "end_date": "2026-12-01",
            "total_signals": 10,
            "target_stats": {"stopped_total": 4},
            "stop_recovery": {"stopped_total": 4, "recovered_30d_pct": 75.0, "recommended_sl_pct": 4.8},
            "horizons": {},
            "by_signal": {},
            "top_tickers_by_hold": [{"ticker": "MAXHEALTH", "best_horizon": "+30d", "suggested_sl_pct": 5.2}],
            "by_strategy": [{"strategy": "Support / RSI", "win_rate_30d": 72.0}],
            "available_runs": 1,
        },
        "forward": {"enabled": False, "overall": {}, "best_strategy": None, "scorecard": []},
        "live_picks": [
            {
                "ticker": "MAXHEALTH",
                "signal": "STRONG BUY",
                "score": 4.0,
                "entry_price": 892.45,
                "signals": ["Near Major Support"],
            }
        ],
    }

    with (
        patch("backend.simulation.build_simulation_decision_summary", return_value=fake_summary),
        patch.object(genai, "Client", FakeClient),
    ):
        # 1. Grounding OFF -> single JSON call
        calls.clear()
        res_no_web = analyze_simulation_with_ai(universe="nifty50", web_grounding=False)
        assert res_no_web["ok"] is True
        assert res_no_web["mode"] == "ai"
        assert res_no_web["web_grounding_used"] is False
        assert res_no_web["web_citations"] == []
        assert len(calls) == 1
        assert "stop_loss_guidance" in res_no_web["analysis"]
        assert "swing_behavior_analysis" in res_no_web["analysis"]

        # 2. Grounding ON -> Step-1 search tool call + Step-2 structured JSON call
        calls.clear()
        res_web = analyze_simulation_with_ai(universe="nifty50", web_grounding=True)
        assert res_web["ok"] is True
        assert res_web["mode"] == "ai"
        assert res_web["web_grounding_used"] is True
        assert len(calls) == 2
        assert len(res_web["web_citations"]) == 1
        assert res_web["web_citations"][0]["url"] == "https://www.nseindia.com/example-catalyst"
        assert "live_web_catalysts" in calls[1]["contents"]
