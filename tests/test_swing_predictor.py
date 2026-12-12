"""Tests for the 4-Module Cash Equity Move Predictor & SMC Structure Engine."""

from __future__ import annotations

from datetime import date
import os
import tempfile
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from tests._support import csrf_headers, fresh_test_client, login


SAMPLE_BHAV_CSV = """SYMBOL, SERIES, DATE1, PREV_CLOSE, OPEN_PRICE, HIGH_PRICE, LOW_PRICE, LAST_PRICE, CLOSE_PRICE, AVG_PRICE, TTL_TRD_QNTY, TURNOVER_LACS, NO_OF_TRADES, DELIV_QTY, DELIV_PER
TCS, EQ, 10-Dec-2026, 4000, 4005, 4020, 3990, 4010, 4012, 4008, 1000000, 40080, 25000, 720000, 72.00
INFY, EQ, 10-Dec-2026, 1900, 1895, 1905, 1840, 1850, 1848, 1865, 2000000, 37300, 40000, 1480000, 74.00
SMALL, BE, 10-Dec-2026, 100, 100, 102, 99, 101, 101, 100.5, 5000, 5, 50, -, -
"""


def _make_ohlcv(n: int = 240, drift: float = 0.4, seed: int = 7) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, list[str]]:
    rng = np.random.default_rng(seed)
    idx = pd.date_range(end="2026-12-11", periods=n, freq="B")
    dates = [str(d)[:10] for d in idx]
    noise = rng.normal(0.0, 6.0, size=n)
    closes = np.maximum(100.0, 1000.0 + np.cumsum(noise + drift))
    opens = np.roll(closes, 1)
    opens[0] = closes[0]
    highs = np.maximum(opens, closes) + rng.uniform(2.0, 9.0, size=n)
    lows = np.minimum(opens, closes) - rng.uniform(2.0, 9.0, size=n)
    vols = rng.uniform(80_000, 220_000, size=n)
    return opens, highs, lows, closes, vols, dates


def test_nse_delivery_csv_parsing_and_classification(tmp_path, monkeypatch):
    from backend import db as db_mod
    from backend.nse_delivery import _fetch_single_bhavcopy, get_delivery_metrics_batch

    class FakeResp:
        status_code = 200
        text = SAMPLE_BHAV_CSV

    with patch("backend.nse_delivery.requests.get", return_value=FakeResp()):
        iso, rows = _fetch_single_bhavcopy(date(2026, 12, 10))

    assert iso == "2026-12-10"
    assert len(rows) == 2  # BE row skipped cleanly
    sym_map = {r[0]: r for r in rows}
    assert sym_map["TCS"][4] == 720000.0
    assert sym_map["TCS"][5] == 72.0

    # Isolated DB test for Silent Accumulation vs Distribution Warning
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    db_mod.ensure_db()
    seeded = []
    for i in range(15):
        dt_s = f"2026-11-{10 + i:02d}"
        # TCS varying baseline then massive flat-price delivery spike on last day -> SILENT_ACCUMULATION
        tcs_dq = 95_000.0 + (i % 4) * 3_000.0 if i < 14 else 280_000.0
        tcs_dp = 48.0 if i < 14 else 74.0
        tcs_px = 4000.0 + (i % 2) * 4.0
        seeded.append(("TCS", dt_s, tcs_px, 200_000.0, tcs_dq, tcs_dp))

        # INFY baseline then heavy drop on massive delivery spike -> DISTRIBUTION_WARNING
        infy_dq = 115_000.0 + (i % 3) * 4_000.0 if i < 14 else 350_000.0
        infy_dp = 45.0 if i < 14 else 76.0
        infy_px = 1900.0 if i < 14 else 1815.0
        seeded.append(("INFY", dt_s, infy_px, 260_000.0, infy_dq, infy_dp))

    with db_mod.get_db() as conn:
        conn.executemany(
            "INSERT OR REPLACE INTO nse_delivery_cache (symbol, trade_date, close_price, ttl_trd_qty, deliv_qty, deliv_pct) VALUES (?, ?, ?, ?, ?, ?)",
            seeded,
        )

    metrics = get_delivery_metrics_batch(["TCS.NS", "INFY"])
    assert metrics["TCS"]["accumulation_tag"] == "SILENT_ACCUMULATION"
    assert metrics["TCS"]["deliv_qty_zscore"] > 1.5
    assert metrics["INFY"]["accumulation_tag"] == "DISTRIBUTION_WARNING"


def test_mansfield_rs_and_squeeze_vcp():
    from backend.swing_predictor import compute_mansfield_rs, compute_squeeze_and_vcp

    n = 220
    idx = pd.date_range(end="2026-12-11", periods=n, freq="B")
    dates = [str(d)[:10] for d in idx]
    bench_c = np.linspace(24000.0, 24200.0, n)
    stock_c = np.linspace(1000.0, 1450.0, n)  # Clear outperformance vs flat NIFTY

    rs = compute_mansfield_rs(stock_c, dates, bench_c, dates)
    assert rs["available"] is True
    assert rs["mansfield_rs_pct"] > 5.0
    assert rs["rs_rating"] in ("LEADER", "OUTPERFORMING")

    # Test 1: Genuine TTM Squeeze (preceding wider candles keep EMA/ATR20 elevated while closes coil tightly for 20 bars -> BB inside KC)
    o_sq, h_sq, l_sq, c_sq, v_sq, _ = _make_ohlcv(n=90, drift=0.1, seed=11)
    c_sq[-45:-22] = 1200.0 + np.sin(np.arange(23)) * 22.0
    h_sq[-45:-22] = c_sq[-45:-22] + 35.0
    l_sq[-45:-22] = c_sq[-45:-22] - 35.0
    # Last 22 bars: flat closes (tiny std20) with moderate intrabar wicks keeping ATR20 > 1.35 * std20
    c_sq[-22:] = 1205.0 + np.array([0.3 if i % 2 == 0 else -0.3 for i in range(22)])
    h_sq[-22:] = c_sq[-22:] + 18.0
    l_sq[-22:] = c_sq[-22:] - 18.0
    comp_sq = compute_squeeze_and_vcp(h_sq, l_sq, c_sq, v_sq)
    assert comp_sq["squeeze_on"] is True
    assert comp_sq["squeeze_bars"] >= 1

    # Test 2: Progressive Minervini VCP contractions (20d -> 10d -> 5d) + dry volume
    o, h, l, c, v, _ = _make_ohlcv(n=120, drift=0.2)
    c[-60:-20] = 1200.0 + np.sin(np.arange(40)) * 55.0
    h[-60:-20] = c[-60:-20] + 25.0
    l[-60:-20] = c[-60:-20] - 25.0
    c[-20:-10] = 1240.0 + np.sin(np.arange(10)) * 18.0
    h[-20:-10] = c[-20:-10] + 4.0
    l[-20:-10] = c[-20:-10] - 4.0
    c[-10:-5] = 1245.0 + np.sin(np.arange(5)) * 5.0
    h[-10:-5] = c[-10:-5] + 2.5
    l[-10:-5] = c[-10:-5] - 2.5
    c[-5:] = 1246.0 + np.array([0.5, -0.4, 0.3, -0.2, 0.4])
    h[-5:] = c[-5:] + 1.0
    l[-5:] = c[-5:] - 1.0
    v[-10:] = v[-50:-10].mean() * 0.45

    comp = compute_squeeze_and_vcp(h, l, c, v)
    assert comp["vcp_score"] >= 70


def test_divergences_and_smc_structure():
    from backend.orderblocks import analyze_smc_structure
    from backend.swing_predictor import compute_divergences

    n = 70
    c = np.linspace(120.0, 105.0, n)
    # Two swing lows: prior low at -26 (102), recent lower low at -6 (96), heavy up-volume boosts OBV & RSI
    c[-30:-20] = np.array([109, 107, 104, 102, 103, 106, 108, 109, 108, 107], dtype=float)
    l = c - 1.2
    h = c + 1.2
    l[-27] = 100.5
    c[-12:] = np.array([105, 103, 101, 99, 97, 96, 98, 100, 102, 104, 106, 108], dtype=float)
    l[-12:] = c[-12:] - 0.8
    h[-12:] = c[-12:] + 1.2
    l[-7] = 95.5
    v = np.full(n, 50_000.0)
    for k in range(n - 6, n):
        v[k] = 400_000.0

    divs = compute_divergences(h, l, c, v)
    assert divs["bias"] == "BULLISH"
    assert any(it["direction"] == "BULLISH" for it in divs["items"])

    # Bullish sweep first on bar 33, followed by clean unfilled Bullish FVG up to 106
    m = 42
    idx = pd.date_range(end="2026-12-11", periods=m, freq="B")
    h_s = np.full(m, 104.0)
    l_s = np.full(m, 100.0)
    c_s = np.full(m, 102.0)
    o_s = np.full(m, 101.5)
    # Confirmed swing low at bar 15
    l_s[15] = 96.0
    h_s[15] = 100.0
    c_s[15] = 99.0
    # Liquidity sweep below bar 15 swing low on bar 33 (wick 95.0, close 102.5)
    l_s[33] = 95.0
    c_s[33] = 102.5
    # Unfilled Bullish FVG formed at bar 35..37 (bot=103/104, top=106)
    h_s[35] = 103.0
    l_s[37:] = 106.0
    h_s[37:] = 111.0
    c_s[37:] = 109.5

    smc = analyze_smc_structure(o_s, h_s, l_s, c_s, timestamps=list(idx))
    assert smc["bull_fvg"] is not None
    assert 103.0 <= smc["bull_fvg"]["bot"] <= 104.0
    assert smc["bull_fvg"]["top"] == 106.0
    assert smc["liquidity_sweep"] is not None
    assert smc["liquidity_sweep"]["type"] == "BULL_SWEEP"


def test_full_evaluator_and_api_endpoint_and_portfolio(monkeypatch):
    from backend.db import ensure_db
    from backend.equity_portfolio import build_equity_portfolio_review
    from backend.swing_predictor import evaluate_swing_arrays

    with tempfile.TemporaryDirectory() as tmp:
        monkeypatch.setenv("AQUAPRO_HOME", tmp)
        monkeypatch.setenv("TRADINGAGENTS_HOME", tmp)
        monkeypatch.delenv("TRADINGAGENTS_AUTH_PASSWORD", raising=False)
        monkeypatch.delenv("TRADINGAGENTS_LOCAL_AUTH_SECRET", raising=False)
        monkeypatch.setenv("TRADINGAGENTS_ENV", "local")
        monkeypatch.setenv("TRADINGAGENTS_AUTH_MODE", "local")
        monkeypatch.setenv("TRADINGAGENTS_AUTH_SECRET", "test-auth-secret-not-for-production")
        monkeypatch.setenv("TRADINGAGENTS_AUTH_USERNAME", "test-user")
        ensure_db()

        o, h, l, c, v, dates = _make_ohlcv(n=260, drift=0.55)
        _, _, _, bc, _, bdates = _make_ohlcv(n=260, drift=0.1, seed=19)
        res = evaluate_swing_arrays(
            "RELIANCE", o, h, l, c, v, dates,
            bench_closes=bc, bench_dates=bdates,
            delivery_data={"available": True, "latest_deliv_pct": 68.5, "avg_20d_deliv_pct": 48.0, "deliv_qty_zscore": 2.3, "deliv_ratio": 1.9, "accumulation_tag": "SILENT_ACCUMULATION"},
        )
        assert res["ticker"] == "RELIANCE"
        assert res["hmm_regime"]["state"] in ("ACCUMULATION", "MARKUP", "DISTRIBUTION", "MARKDOWN")
        for hk in ("d5", "d10", "d20"):
            hz = res["horizons"][hk]
            assert 15 <= hz["prob_up"] <= 85
            assert hz["prob_up"] + hz["prob_down"] == 100
            assert hz["range_p25_pct"] <= hz["expected_median_pct"] <= hz["range_p75_pct"]
        assert res["walk_forward"]["sample_count"] > 0

        # Authenticated API test for /api/aquapro/predict/{symbol}
        with fresh_test_client() as client:
            login(client)
            headers = csrf_headers(client)
            with patch("backend.swing_predictor.predict_symbol_move", return_value=res):
                r = client.get("/api/aquapro/predict/RELIANCE", headers=headers)
                assert r.status_code == 200
                body = r.json()
                assert body["ticker"] == "RELIANCE"
                assert "horizons" in body

        # Portfolio review should attach swing_forecast and early_warnings
        mock_sf = {
            "RELIANCE": {
                "swing_forecast": {
                    "forecast_bias": "DOWN",
                    "prob_up_10d": 35,
                    "hmm_state": "DISTRIBUTION",
                    "early_warnings": ["Bearish RSI/OBV divergence detected"],
                }
            }
        }

        def _fake_enrich(by_tkr):
            for k in list(by_tkr.keys()):
                if k in mock_sf:
                    by_tkr[k]["swing_forecast"] = mock_sf[k]["swing_forecast"]
            return {"enabled": True, "enriched_count": 1}

        with (
            patch("backend.swing_predictor.enrich_universe_with_swing_predictions", side_effect=_fake_enrich),
            patch("backend.equity_portfolio._recommendation_for", return_value={"available": True, "direction": "BUY", "score": 2.5, "signals": []}),
        ):
            review = build_equity_portfolio_review(
                [{"tradingsymbol": "RELIANCE", "exchange": "NSE", "quantity": 10, "average_price": 1200, "last_price": 1250, "invested_value": 12000, "current_value": 12500, "pnl": 500, "pnl_pct": 4.17}],
                enrich=True,
            )
        assert review["holdings"][0]["early_warnings"] == ["Bearish RSI/OBV divergence detected"]
        assert len(review["insights"]["early_warning_holdings"]) == 1


def test_swing_ml_v2_training_prediction_ledger_and_endpoints(tmp_path, monkeypatch):
    from backend.db import ensure_db
    from backend.swing_ml import (
        get_swing_scorecard,
        predict_batch_ml_v2,
        record_swing_predictions,
        refresh_swing_prediction_outcomes,
        train_swing_lgbm_v2,
    )
    from backend.swing_predictor import evaluate_swing_arrays

    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    monkeypatch.delenv("TRADINGAGENTS_AUTH_PASSWORD", raising=False)
    monkeypatch.delenv("TRADINGAGENTS_LOCAL_AUTH_SECRET", raising=False)
    monkeypatch.setenv("TRADINGAGENTS_ENV", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_MODE", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_SECRET", "test-auth-secret-not-for-production")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_USERNAME", "test-user")
    ensure_db()

    # Build 6 synthetic 520-bar equity series so purged walk-forward splits have ample bars across all horizons
    rows_by_sym = {}
    arrays_for_pred = {}
    symbols = ["ALPHA", "BETA", "GAMMA", "DELTA", "EPSILON", "ZETA"]
    for idx_s, sym in enumerate(symbols):
        drift = 0.25 if idx_s % 2 == 0 else -0.05
        o, h, l, c, v, dates = _make_ohlcv(n=520, drift=drift, seed=100 + idx_s)
        rows = [
            [dates[k], round(float(o[k]), 2), round(float(h[k]), 2), round(float(l[k]), 2), round(float(c[k]), 2), int(v[k])]
            for k in range(len(c))
        ]
        rows_by_sym[f"{sym}.NS"] = rows
        arrays_for_pred[sym] = (h, l, c, v, dates)

    meta = train_swing_lgbm_v2(rows_by_sym=rows_by_sym, save_artifact=True)
    assert meta["model_version"] == "lgbm_v2"
    assert meta["stock_count"] == 6
    assert "d10" in meta["oos_metrics"]
    assert "tb12" in meta["oos_metrics"]

    preds = predict_batch_ml_v2(arrays_for_pred)
    assert set(preds.keys()) == set(symbols)
    for sym, p in preds.items():
        assert 10.0 <= p["prob_up_10d"] <= 90.0
        assert p["target_price"] > p["stop_price"]

    # Full evaluator picks up saved lgbm_v2 artifact automatically
    h0, l0, c0, v0, d0 = arrays_for_pred["ALPHA"]
    o0 = np.roll(c0, 1)
    o0[0] = c0[0]
    full_eval = evaluate_swing_arrays("ALPHA", o0, h0, l0, c0, v0, d0, delivery_data={"available": False})
    assert full_eval["model_version"] == "lgbm_v2"
    assert full_eval["conviction_tier"] in (
        "HIGH CONVICTION UP",
        "MODERATE UP",
        "NO EDGE / SKIP",
        "MODERATE DOWN",
        "HIGH CONVICTION DOWN",
    )
    assert full_eval["triple_barrier"]["target_price"] > full_eval["price"] > full_eval["triple_barrier"]["stop_price"]

    # Ledger persistence + automated grading at +5D / +10D / +20D / TB12
    import orjson
    from backend.db import get_db

    # Seed ALPHA.NS OHLCV in cache and insert a historical prediction at bar index -30 (clear bullish up trend ahead)
    idx_hist = -30
    pred_dt = d0[idx_hist]
    entry_px = float(c0[idx_hist])
    with get_db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO market_ohlcv_cache (symbol, period, interval, fetched_at, ohlcv_json) VALUES (?, '2y', '1d', datetime('now'), ?)",
            ("ALPHA.NS", orjson.dumps(rows_by_sym["ALPHA.NS"]).decode()),
        )

    fake_hist_pred = dict(full_eval)
    fake_hist_pred["as_of_date"] = pred_dt
    fake_hist_pred["price"] = entry_px
    fake_hist_pred["forecast_bias"] = "STRONG UP"
    fake_hist_pred["conviction_tier"] = "HIGH CONVICTION UP"
    fake_hist_pred["triple_barrier"] = {
        "prob_target_first": 55.0,
        "target_price": round(entry_px + 2.0, 2),
        "stop_price": round(entry_px - 50.0, 2),
        "atr_14": 10.0,
    }
    inserted = record_swing_predictions([fake_hist_pred])
    assert inserted == 1
    assert record_swing_predictions([fake_hist_pred]) == 0  # idempotent

    grade_res = refresh_swing_prediction_outcomes()
    assert grade_res["updated"] == 1
    scorecard = get_swing_scorecard()
    assert scorecard["model_trained"] is True
    assert scorecard["live_ledger"]["total_logged"] == 1
    assert scorecard["live_ledger"]["graded_10d_count"] == 1
    assert scorecard["live_ledger"]["tb_graded_count"] == 1
    assert scorecard["live_ledger"]["recent_predictions"][0]["tb_outcome"] is not None

    # Authenticated API tests for /api/aquapro/predict/scorecard & /api/aquapro/predict/top-setups
    with fresh_test_client() as client:
        login(client)
        headers = csrf_headers(client)
        r_sc = client.get("/api/aquapro/predict/scorecard", headers=headers)
        assert r_sc.status_code == 200
        assert r_sc.json()["model_trained"] is True

        fake_top = {
            "universe": "nifty100_plus_csv",
            "total_scanned": 10,
            "enriched_count": 10,
            "model_version": "lgbm_v2",
            "bullish_setups": [{"ticker": "ALPHA", "prob_up_10d": 63.0, "conviction_tier": "HIGH CONVICTION UP"}],
            "bearish_setups": [],
            "pre_move_coils": [],
        }
        with patch("backend.swing_ml.get_top_conviction_setups", return_value=fake_top):
            r_ts = client.get("/api/aquapro/predict/top-setups", headers=headers)
            assert r_ts.status_code == 200
            assert r_ts.json()["model_version"] == "lgbm_v2"


def test_aligned_universes_sectors_and_predictor_routes(tmp_path, monkeypatch):
    from backend.concentration import get_sector_for_ticker
    from backend.db import ensure_db
    from backend.sector_catalog import NSE_CSV_SECTORS
    from backend.universe_store import parse_csv_symbols

    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    monkeypatch.delenv("TRADINGAGENTS_AUTH_PASSWORD", raising=False)
    monkeypatch.delenv("TRADINGAGENTS_LOCAL_AUTH_SECRET", raising=False)
    monkeypatch.setenv("TRADINGAGENTS_ENV", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_MODE", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_SECRET", "test-auth-secret-not-for-production")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_USERNAME", "test-user")
    ensure_db()

    # 1. Verify all 15 sectors and exact 619 unique cash-equity symbols
    assert len(NSE_CSV_SECTORS) == 15
    all_syms = [s for meta in NSE_CSV_SECTORS.values() for s in meta["symbols"]]
    assert len(all_syms) == 619
    assert len(set(all_syms)) == 619

    # 2. Verify alias normalization (BAJAJ_AUTO -> BAJAJ-AUTO) & sector lookup
    assert parse_csv_symbols("BAJAJ_AUTO,SAILIFE,INFY") == ["BAJAJ-AUTO", "SAILIFE", "INFY"]
    assert get_sector_for_ticker("SAILIFE") != "Other"
    assert get_sector_for_ticker("BAJAJ-AUTO") != "Other"

    # 3. Verify aligned /api/universes/* and /api/predictor/* endpoints
    with fresh_test_client() as client:
        login(client)
        headers = csrf_headers(client)

        r_uni = client.get("/api/universes/", headers=headers)
        assert r_uni.status_code == 200
        uni_body = r_uni.json()
        assert len(uni_body.get("sector_items", [])) >= 15

        r_sec = client.get("/api/universes/sectors", headers=headers)
        assert r_sec.status_code == 200
        sec_body = r_sec.json()
        assert sec_body["total_sectors"] == 15
        assert sec_body["total_symbols"] == 619

        r_bank = client.get("/api/universes/sectors/sector_banking", headers=headers)
        assert r_bank.status_code == 200
        assert "HDFCBANK" in r_bank.json()["symbols"]

        r_sc = client.get("/api/predictor/scorecard", headers=headers)
        assert r_sc.status_code == 200
        assert "live_ledger" in r_sc.json()

        with patch(
            "backend.swing_ml.get_top_conviction_setups",
            return_value={
                "universe": "sector_banking",
                "total_scanned": 41,
                "enriched_count": 41,
                "model_version": "lgbm_v2",
                "bullish_setups": [],
                "bearish_setups": [],
                "pre_move_coils": [],
            },
        ):
            r_ts = client.get("/api/predictor/top-setups?universe=sector_banking&limit=8", headers=headers)
            assert r_ts.status_code == 200
            assert r_ts.json()["universe"] == "sector_banking"

        with patch(
            "backend.swing_predictor.predict_symbol_move",
            return_value={"ticker": "RELIANCE", "forecast_bias": "NEUTRAL", "horizons": {}},
        ):
            r_sym = client.get("/api/predictor/symbol/RELIANCE", headers=headers)
            assert r_sym.status_code == 200
            assert r_sym.json()["ticker"] == "RELIANCE"


