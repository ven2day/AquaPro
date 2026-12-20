"""Unit tests for zero-look-ahead per-symbol signal accuracy auditing."""

from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import patch

import numpy as np

from backend.symbol_backtest import (
    _AUDIT_CACHE,
    _apply_trade_cooldown,
    _evaluate_composite,
    _evaluate_lgbm_v2_oos,
    _evaluate_logistic_v1,
    _evaluate_order_block,
    _evaluate_support_rsi,
    audit_symbol_signal_accuracy,
)
from tests._support import csrf_headers, fresh_test_client, login


def _make_synthetic_ohlcv(n: int = 1550, seed: int = 42):
    rng = np.random.default_rng(seed)
    start_d = date(2020, 1, 1)
    dates = []
    cur_d = start_d
    while len(dates) < n:
        if cur_d.weekday() < 5:
            dates.append(cur_d.strftime("%Y-%m-%d"))
        cur_d += timedelta(days=1)

    t = np.arange(n, dtype=np.float64)
    # Multi-regime cyclical + trend synthetic series that triggers S/R, RSI, breakouts & OBs
    wave = 0.14 * np.sin(t / 28.0) + 0.06 * np.cos(t / 11.0)
    drift = 0.00035 * t
    noise = np.cumsum(rng.normal(0.0, 0.012, size=n))
    closes = 500.0 * np.exp(drift + wave + noise * 0.25)
    opens = closes * (1.0 + rng.normal(0.0, 0.006, size=n))
    highs = np.maximum(opens, closes) * (1.0 + np.abs(rng.normal(0.005, 0.006, size=n)))
    lows = np.minimum(opens, closes) * (1.0 - np.abs(rng.normal(0.005, 0.006, size=n)))
    volumes = 1_000_000.0 * (1.0 + np.abs(rng.normal(0.2, 0.8, size=n)))
    return opens, highs, lows, closes, volumes, dates


def test_zero_lookahead_future_perturbation_invariance():
    """Altering bars strictly after `cutoff` must NEVER change signals generated `<= cutoff`."""
    o, h, l, c, v, dates = _make_synthetic_ohlcv(n=1550, seed=7)
    cutoff = 1100
    scan_start = 200

    # Clone arrays and inject extreme future shock strictly after `cutoff`
    o2, h2, l2, c2, v2 = o.copy(), h.copy(), l.copy(), c.copy(), v.copy()
    o2[cutoff + 1 :] *= 3.5
    h2[cutoff + 1 :] *= 4.0
    l2[cutoff + 1 :] *= 0.25
    c2[cutoff + 1 :] *= 3.8
    v2[cutoff + 1 :] *= 25.0

    comp_a = {k: val for k, val in _evaluate_composite(o, h, l, c, v, scan_start).items() if k <= cutoff}
    comp_b = {k: val for k, val in _evaluate_composite(o2, h2, l2, c2, v2, scan_start).items() if k <= cutoff}
    assert comp_a == comp_b
    assert len(comp_a) > 0

    log_a = {k: val for k, val in _evaluate_logistic_v1(h, l, c, v, scan_start, horizon=10).items() if k <= cutoff}
    log_b = {k: val for k, val in _evaluate_logistic_v1(h2, l2, c2, v2, scan_start, horizon=10).items() if k <= cutoff}
    assert log_a == log_b
    assert len(log_a) > 0

    ob_a = {k: val for k, val in _evaluate_order_block(o, h, l, c, v, dates, scan_start).items() if k <= cutoff}
    ob_b = {k: val for k, val in _evaluate_order_block(o2, h2, l2, c2, v2, dates, scan_start).items() if k <= cutoff}
    assert ob_a == ob_b

    sr_a = {k: val for k, val in _evaluate_support_rsi(o, h, l, c, scan_start).items() if k <= cutoff}
    sr_b = {k: val for k, val in _evaluate_support_rsi(o2, h2, l2, c2, scan_start).items() if k <= cutoff}
    assert sr_a == sr_b


def test_trade_cooldown_vs_all_bars():
    raw = {
        100: {"bar_idx": 100, "signal": "BUY", "confidence_pct": 65.0, "detail": "d1"},
        101: {"bar_idx": 101, "signal": "BUY", "confidence_pct": 66.0, "detail": "d2"},
        105: {"bar_idx": 105, "signal": "BUY", "confidence_pct": 67.0, "detail": "d3"},
        110: {"bar_idx": 110, "signal": "BUY", "confidence_pct": 68.0, "detail": "d4"},
        111: {"bar_idx": 111, "signal": "SELL", "confidence_pct": 62.0, "detail": "d5"},
        114: {"bar_idx": 114, "signal": "SELL", "confidence_pct": 64.0, "detail": "d6"},
    }
    trades = _apply_trade_cooldown(raw, mode="trades", cooldown_bars=10)
    # 100 kept -> 101/105 suppressed (same dir <10); 110 kept (gap==10); 111 suppressed (<3 flip); 114 kept (gap==4 from 110)
    assert [r["bar_idx"] for r in trades] == [100, 110, 114]

    all_rows = _apply_trade_cooldown(raw, mode="all_bars", cooldown_bars=10)
    assert len(all_rows) == 6


def test_audit_symbol_signal_accuracy_windows():
    o, h, l, c, v, dates = _make_synthetic_ohlcv(n=1550, seed=19)
    _AUDIT_CACHE.clear()
    with patch("backend.symbol_backtest._load_extended_ohlcv", return_value=(o, h, l, c, v, dates, "mock_7y")), patch(
        "backend.symbol_backtest.load_swing_ml_bundle", return_value=None
    ):
        res = audit_symbol_signal_accuracy("RELIANCE", horizon=10, mode="trades", force_refresh=True)

    assert res["symbol"] == "RELIANCE"
    assert res["horizon_days"] == 10
    assert res["mode"] == "trades"
    assert res["cooldown_bars"] == 10
    assert len(res["today_signals"]) == 5

    by_id = {s["strategy_id"]: s for s in res["today_signals"]}
    assert set(by_id.keys()) == {"composite", "logistic_v1", "lgbm_v2", "order_block", "support_rsi"}
    # lgbm_v2 transparently unavailable when no model bundle exists
    assert by_id["lgbm_v2"]["windows"]["5y"]["available"] is False
    # Other models cover full windows
    for w in ("1y", "2y", "3y", "5y"):
        assert w in res["best_by_window"]
        assert by_id["composite"]["windows"][w]["available"] is True
        assert by_id["logistic_v1"]["windows"][w]["available"] is True

    # Ensure ledger rows only contain BUY or SELL (never STRONG BUY hype) and are newest-first
    for row in res["ledger"]:
        assert row["signal"] in ("BUY", "SELL")
        assert row["outcome"] in ("WIN", "LOSS", "OPEN")
    ledger_dates = [r["date"] for r in res["ledger"]]
    assert ledger_dates == sorted(ledger_dates, reverse=True)


def test_lgbm_v2_oos_strictly_respects_valid_from_date():
    """Dates prior to Fold 1 `valid_from_date` must NEVER receive lgbm_v2 signals."""
    o, h, l, c, v, dates = _make_synthetic_ohlcv(n=600, seed=31)
    split_date = dates[420]

    class _DummyMdl:
        pass

    class _DummyCal:
        def predict(self, arr):
            return np.full(len(arr), 0.65, dtype=np.float64)

    dummy_bundle = {
        "wf_folds": [
            {
                "max_train_date": dates[400],
                "valid_from_date": split_date,
                "valid_to_date": dates[-1],
                "models": {"d10": _DummyMdl()},
                "calibrators": {"d10": _DummyCal()},
            }
        ],
        "ctx_by_date": {},
        "latest_ctx": (0.0, 0.0, 0.0, 0.012, 0.5),
    }
    with patch("backend.symbol_backtest.load_swing_ml_bundle", return_value=dummy_bundle), patch(
        "backend.symbol_backtest._predict_hybrid_proba", side_effect=lambda mdl, X: np.full(len(X), 0.65)
    ):
        sigs, info = _evaluate_lgbm_v2_oos(h, l, c, v, dates, start_idx=200, horizon=10)

    assert info["available"] is True
    assert info["oos_from_date"] == split_date
    assert len(sigs) > 0
    assert all(dates[bar_idx] >= split_date for bar_idx in sigs.keys())


def test_predictor_symbol_audit_endpoint(tmp_path, monkeypatch):
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    o, h, l, c, v, dates = _make_synthetic_ohlcv(n=1550, seed=23)
    _AUDIT_CACHE.clear()
    with fresh_test_client() as client:
        login(client)
        with patch("backend.symbol_backtest._load_extended_ohlcv", return_value=(o, h, l, c, v, dates, "mock_7y")), patch(
            "backend.symbol_backtest.load_swing_ml_bundle", return_value=None
        ):
            r = client.get("/api/predictor/symbol-audit/INFY?horizon=5&mode=all_bars")
            assert r.status_code == 200
            body = r.json()
            assert body["symbol"] == "INFY"
            assert body["horizon_days"] == 5
            assert body["mode"] == "all_bars"

            bad = client.get("/api/predictor/symbol-audit/$$BAD!!")
            assert bad.status_code == 400


def test_universe_audit_endpoint(tmp_path, monkeypatch):
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    o, h, l, c, v, dates = _make_synthetic_ohlcv(n=1550, seed=41)
    _AUDIT_CACHE.clear()
    mock_map = {"RELIANCE.NS": (o, h, l, c, v, dates), "TCS.NS": (o, h, l, c, v, dates)}
    with fresh_test_client() as client:
        login(client)
        with patch("backend.universe_store.resolve_universe_tickers", return_value=["RELIANCE", "TCS"]), patch(
            "backend.symbol_backtest._load_cached_universe_arrays", return_value=mock_map
        ), patch("backend.symbol_backtest.load_swing_ml_bundle", return_value=None):
            r = client.get("/api/predictor/universe-audit?universe=nifty50&horizon=10&mode=trades&force_refresh=true")
            assert r.status_code == 200
            body = r.json()
            assert body["audited_count"] == 2
            assert {row["symbol"] for row in body["rows"]} == {"RELIANCE", "TCS"}
            for row in body["rows"]:
                assert row["today_signal"] in ("BUY", "SELL", "WAIT")
                assert "1y" in row["focus_windows"] and "5y" in row["focus_windows"]


def test_unified_quant_symbol_and_ai_verdict_fallback(tmp_path, monkeypatch):
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    o, h, l, c, v, dates = _make_synthetic_ohlcv(n=1550, seed=55)
    _AUDIT_CACHE.clear()

    fake_audit = audit_symbol_signal_accuracy.__wrapped__ if hasattr(audit_symbol_signal_accuracy, "__wrapped__") else None
    with patch("backend.symbol_backtest._load_extended_ohlcv", return_value=(o, h, l, c, v, dates, "mock_7y")), patch(
        "backend.symbol_backtest.load_swing_ml_bundle", return_value=None
    ), patch("backend.swing_predictor.predict_symbol_move", return_value={
        "ticker": "ETERNAL",
        "price": float(c[-1]),
        "horizons": {"d5": {"prob_up": 62}, "d10": {"prob_up": 64}, "d20": {"prob_up": 60}},
        "hmm_regime": {"state": "MARKUP"},
        "early_warnings": [],
    }), patch("backend.swing_movers.analyze_symbol_swing_history", return_value={
        "symbol": "ETERNAL",
        "current_price": float(c[-1]),
        "sector": "Tech",
        "horizons": {"1y": {"next_swing_projection": {"bias": "UPSIDE", "upside_prob_pct": 61, "downside_prob_pct": 39, "projected_top": {"target_price": round(float(c[-1]) * 1.06, 2)}, "projected_bottom": {"target_price": round(float(c[-1]) * 0.94, 2)}}, "walkforward_backtest": {"bias_accuracy_pct": 63.0, "total_checkpoints": 20}}},
    }), patch("aquapro.indicators.analyze_symbol_technicals", return_value={
        "bars": 120,
        "price": float(c[-1]),
        "score": 4.2,
        "trade_plan": {"sl_2atr": round(float(c[-1]) * 0.95, 2), "target_1": round(float(c[-1]) * 1.05, 2), "target_2": round(float(c[-1]) * 1.1, 2)},
    }), patch("aquapro.protection.evaluate_protection", return_value={"action": "ALLOW", "reason": "Clear"}), patch(
        "backend.quant_ai_brain.get_setting", return_value=""
    ):
        with fresh_test_client() as client:
            login(client)
            r = client.get("/api/predictor/unified/ETERNAL?horizon=10&mode=trades")
            assert r.status_code == 200
            body = r.json()
            assert body["symbol"] == "ETERNAL"
            assert "ensemble" in body and len(body["models"]) >= 5
            assert body["signal_audit"] is not None

            v = client.post("/api/predictor/ai-verdict/ETERNAL?depth=quick", headers=csrf_headers(client))
            assert v.status_code == 200
            vb = v.json()
            assert vb["ok"] is True
            assert vb["mode"] == "deterministic_fallback"
            assert vb["verdict"] in ("BUY", "SELL", "WAIT", "REDUCE")
