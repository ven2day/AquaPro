"""Regression tests for data accuracy, signal consolidation, and S/R optimization."""

from __future__ import annotations

from datetime import date, datetime
from unittest.mock import patch

import numpy as np
import pandas as pd


def test_signal_primitives_prior_sr_and_zero_volume():
    from backend.signal_primitives import close_breakout_status, partial_day_volume_ratio, prior_sr_bounds, wilder_rsi

    highs = np.array([100.0] * 60 + [125.0])
    lows = np.array([90.0] * 60 + [85.0])
    r_high, r_low = prior_sr_bounds(highs, lows, lookback=60)
    assert r_high == 100.0
    assert r_low == 90.0

    # Zero prior volume must yield 0.0 ratio, never a fabricated 1.0
    vr, avg_v, _ = partial_day_volume_ratio(np.zeros(25), 0.0)
    assert vr == 0.0
    assert avg_v == 0.0

    brk = close_breakout_status(105.0, highs, lows, vol_ratio=0.0, lookback=20)
    assert brk is not None
    assert brk["type"] == "Breakout (Weak Volume)"

    rsi = wilder_rsi(np.linspace(100.0, 130.0, 30), period=14)
    assert rsi is not None and rsi > 70.0


def test_canonical_daily_pivots_session_boundary():
    from backend.sr_engine import canonical_daily_pivots
    from tradingagents.utils.market_calendar import IST

    idx = pd.DatetimeIndex([
        IST.localize(datetime(2026, 12, 10, 0, 0)),
        IST.localize(datetime(2026, 12, 11, 0, 0)),
    ])
    df = pd.DataFrame(
        {
            "Open": [100.0, 110.0],
            "High": [105.0, 120.0],
            "Low": [95.0, 108.0],
            "Close": [102.0, 118.0],
            "Volume": [1000.0, 1200.0],
        },
        index=idx,
    )

    # On Saturday Dec 12 (market closed), latest bar Dec 11 is already completed -> use Dec 11 (idx -1)
    with patch("backend.sr_engine.datetime") as mock_dt:
        mock_dt.now.return_value = IST.localize(datetime(2026, 12, 12, 11, 0))
        mock_dt.fromisoformat.side_effect = datetime.fromisoformat
        piv, based_on, cur = canonical_daily_pivots("RELIANCE.NS", daily_hist=df)
        assert based_on is not None
        assert based_on["date"] == "2026-12-11"
        assert cur == 118.0
        assert piv["pivot"] == round((120.0 + 108.0 + 118.0) / 3.0, 2)

    # During open session on Dec 11 at 11:00 IST, Dec 11 is forming -> use Dec 10 (idx -2)
    with patch("backend.sr_engine.datetime") as mock_dt:
        mock_dt.now.return_value = IST.localize(datetime(2026, 12, 11, 11, 0))
        mock_dt.fromisoformat.side_effect = datetime.fromisoformat
        piv_open, based_on_open, _ = canonical_daily_pivots("RELIANCE.NS", daily_hist=df)
        assert based_on_open is not None
        assert based_on_open["date"] == "2026-12-10"
        assert piv_open["pivot"] == round((105.0 + 95.0 + 102.0) / 3.0, 2)


def test_sr_zones_include_recent_swings_and_nearest_first():
    from backend.sr_engine import compute_support_resistance_zones

    n = 90
    idx = pd.date_range("2026-08-01", periods=n, freq="B")
    close = np.full(n, 200.0)
    high = np.full(n, 202.0)
    low = np.full(n, 198.0)
    vol = np.full(n, 100_000.0)

    # Strong recent resistance at 212 (bars -12 and -6, inside last 25 bars!)
    for p in (-12, -6):
        high[p] = 212.0
        close[p] = 206.0
        vol[p] = 220_000.0
    # Distant resistance at 245 (bar 15, touched 3 times)
    for p in (14, 15, 16):
        high[p] = 245.0
    # Recent support at 190
    for p in (-18, -9):
        low[p] = 190.0
        close[p] = 195.0
        vol[p] = 200_000.0

    df = pd.DataFrame({"Open": close, "High": high, "Low": low, "Close": close, "Volume": vol}, index=idx)
    res = compute_support_resistance_zones(df, n_levels=3, vp_metrics={"poc": 200.0})
    r_levels = [r["level"] for r in res["resistances"]]
    s_levels = [s["level"] for s in res["supports"]]
    assert any(abs(lvl - 212.0) <= 3.0 for lvl in r_levels), f"Expected recent ~212 resistance in {r_levels}"
    assert any(abs(lvl - 190.0) <= 3.0 for lvl in s_levels), f"Expected ~190 support in {s_levels}"
    assert r_levels == sorted(r_levels)
    assert s_levels == sorted(s_levels, reverse=True)


def test_recommender_evidence_only_and_gap_up_held_and_no_self_resistance():
    from backend.recommender import _analyze_stock, _recompute_classification

    n = 80
    idx = pd.date_range("2026-08-01", periods=n, freq="B")
    closes = np.linspace(100.0, 120.0, n)
    opens = closes - 0.5
    highs = closes + 0.5
    lows = closes - 1.0
    vols = np.full(n, 500_000.0)

    # Gap up > 2% that held above prior close + breakout above prior 20d high
    opens[-1] = closes[-2] * 1.03
    closes[-1] = closes[-2] * 1.045
    highs[-1] = closes[-1] * 1.002
    lows[-1] = opens[-1] * 0.995
    vols[-1] = 1_200_000.0

    df = pd.DataFrame({"Open": opens, "High": highs, "Low": lows, "Close": closes, "Volume": vols}, index=idx)
    with patch("backend.recommender.get_history", return_value=df):
        out = _analyze_stock("TEST", interval="1d")
    assert out is not None
    sig_types = {s["type"] for s in out["signals"]}
    assert "Gap Up (Held)" in sig_types
    assert "Near Major Resistance" not in sig_types
    assert out["short_term_score"] > 0

    # Evidence-only weight=0 signals must NOT inflate counts
    out["signals"].append({"type": "Dhan 24-Tech Consensus (Bullish)", "direction": "BULLISH", "weight": 0.0, "evidence_only": True})
    before_cnt = out["bullish_signal_count"]
    _recompute_classification(out, out["score"])
    assert out["bullish_signal_count"] == before_cnt


def test_auto_scanner_no_same_bar_lookahead_fill(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    from backend.auto_scanner import process_queued_paper_orders, stage_paper_order
    from backend.db import ensure_db

    ensure_db()
    stage_res = stage_paper_order(
        ticker="RELIANCE",
        horizon="SHORT_TERM",
        order_type="LIMIT",
        limit_price=2500.0,
        quantity=5,
        stop_loss=2400.0,
        target_price=2700.0,
    )
    assert stage_res["ok"] is True

    # Bar date == today (created_date): force_fill=False must NOT fill on the same bar
    today_idx = pd.DatetimeIndex([pd.Timestamp.now(tz="Asia/Kolkata").normalize()])
    same_bar = pd.DataFrame(
        {"Open": [2490.0], "High": [2520.0], "Low": [2480.0], "Close": [2510.0], "Volume": [100000.0]},
        index=today_idx,
    )
    with patch("backend.auto_scanner.get_history", return_value=same_bar):
        res = process_queued_paper_orders(force_fill=False)
    assert len(res["filled"]) == 0
    assert res["still_queued"] == 1


def test_swing_bearish_triple_barrier_direction():
    from backend.swing_predictor import evaluate_swing_arrays

    n = 120
    dates = [d.strftime("%Y-%m-%d") for d in pd.date_range("2026-06-01", periods=n, freq="B")]
    # Strong downtrend so logistic model predicts DOWN / STRONG DOWN
    c = np.linspace(300.0, 150.0, n) + np.sin(np.arange(n)) * 1.5
    o = c + 1.0
    h = c + 2.5
    l = c - 2.0
    v = np.full(n, 400_000.0)

    out = evaluate_swing_arrays(
        "BEAR",
        o,
        h,
        l,
        c,
        v,
        dates,
        delivery_data={"available": False, "accumulation_tag": "UNAVAILABLE"},
        ml_v2_override={
            "model_version": "lgbm_v2",
            "prob_up_5d": 32.0,
            "prob_up_10d": 30.0,
            "prob_up_20d": 35.0,
            "prob_triple_barrier": 30.0,
            "atr_14": 4.0,
            "target_price": round(float(c[-1]) + 8.0, 2),
            "stop_price": round(float(c[-1]) - 4.8, 2),
            "target_pct": 5.0,
            "stop_pct": -3.0,
            "expected_r": 0.4,
            "oos_benchmark": {},
        },
    )
    tb = out["triple_barrier"]
    assert out["forecast_bias"] in ("DOWN", "STRONG DOWN")
    assert tb["target_price"] < out["price"] < tb["stop_price"]


def test_aquapro_indicators_sell_plan_and_nse_holidays():
    from aquapro.indicators import TechnicalEngine
    from tradingagents.utils.market_calendar import is_trading_day

    eng = TechnicalEngine()
    sell_tp = eng._trade_plan(1000.0, 20.0, "STRONG_SELL")
    assert sell_tp["sl_2atr"] > 1000.0 > sell_tp["target_1"]
    buy_tp = eng._trade_plan(1000.0, 20.0, "STRONG_BUY")
    assert buy_tp["rr_ratio"] >= 1.5

    assert is_trading_day(date(2026, 3, 3)) is False   # Holi 2026
    assert is_trading_day(date(2026, 11, 10)) is False # Diwali-Balipratipada 2026


def test_nse_delivery_split_guard(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    from backend.db import ensure_db, get_db
    from backend.nse_delivery import get_delivery_metrics_batch

    ensure_db()
    with get_db() as conn:
        for i in range(6):
            dt = f"2026-12-0{i+1}"
            px = 1000.0 if i < 5 else 200.0  # 5:1 split
            dq = 10000.0 if i < 5 else 50000.0
            conn.execute(
                "INSERT OR REPLACE INTO nse_delivery_cache (symbol, trade_date, close_price, ttl_trd_qty, deliv_qty, deliv_pct) VALUES (?, ?, ?, ?, ?, ?)",
                ("SPLITCO", dt, px, dq * 2, dq, 50.0),
            )
    out = get_delivery_metrics_batch(["SPLITCO"])
    assert out["SPLITCO"]["accumulation_tag"] == "CORPORATE_ACTION_OR_SPLIT"


def test_unified_master_universe_deduplicates_and_filters(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    from backend.universe_store import get_unified_master_directory, resolve_universe_tickers, save_custom_universe

    # Save a CSV containing duplicates of NIFTY 50, old alias TATAMOTORS, and a unique symbol
    save_custom_universe("My Test List", csv_text="RELIANCE\nTCS\nTATAMOTORS\nMYCUSTOM1")
    master = get_unified_master_directory()
    syms = [r["symbol"] for r in master["symbols"]]
    assert len(syms) == len(set(syms)), "Unified master must have zero duplicate symbols"
    assert master["duplicates_removed"] > 0
    assert "TMPV" in syms
    assert "TATAMOTORS" not in syms
    assert "MYCUSTOM1" in syms

    by_sym = {r["symbol"]: r for r in master["symbols"]}
    assert by_sym["RELIANCE"]["in_nifty50"] is True
    assert by_sym["RELIANCE"]["in_nifty100"] is True
    assert by_sym["RELIANCE"]["in_custom_csv"] is True
    assert by_sym["MYCUSTOM1"]["in_custom_csv"] is True
    assert by_sym["MYCUSTOM1"]["in_nifty50"] is False

    unified_list = resolve_universe_tickers("unified")
    assert len(unified_list) == len(set(unified_list))
    assert "MYCUSTOM1" in unified_list


def test_support_resistance_universe_buy_scanner_and_sorting(tmp_path, monkeypatch):
    from unittest.mock import patch
    import numpy as np
    import pandas as pd
    from tests._support import csrf_headers, fresh_test_client, login

    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_ENV", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_MODE", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_SECRET", "test-auth-secret-not-for-production")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_USERNAME", "test-user")

    from backend.db import ensure_db
    from backend.market_cache import clear_cache

    clear_cache()
    ensure_db()

    idx = pd.bdate_range("2026-06-01", periods=80)
    # Stock A: near support around 100, price 101.5 -> high buy score
    c_a = np.array([105 + 4 * np.sin(i / 4) for i in range(76)] + [102.0, 100.8, 101.0, 101.5])
    df_a = pd.DataFrame({"Open": c_a - 0.3, "High": c_a + 1.2, "Low": c_a - 1.0, "Close": c_a, "Volume": np.full(80, 120000.0)}, index=idx)
    # Stock B: higher price 500
    c_b = np.array([480 + 15 * np.sin(i / 4) for i in range(76)] + [495.0, 498.0, 499.0, 500.0])
    df_b = pd.DataFrame({"Open": c_b - 1.0, "High": c_b + 3.0, "Low": c_b - 2.5, "Close": c_b, "Volume": np.full(80, 80000.0)}, index=idx)

    def fake_get_history(symbol, period="1y", **kwargs):
        return df_a if "AAA" in symbol else df_b

    with (
        patch("backend.sr_scanner.resolve_universe_tickers", return_value=["AAA", "BBB"]),
        patch("backend.sr_scanner.get_history", side_effect=fake_get_history),
    ):
        with fresh_test_client() as client:
            login(client)
            headers = csrf_headers(client)

            r = client.get("/api/strategies/support-resistance/scan?universe=nifty50&period=3mo&budget=10000&sort_by=shares_affordable&order=desc", headers=headers)
            assert r.status_code == 200
            body = r.json()
            assert body["counts"]["total"] == 2
            items = body["items"]
            assert len(items) == 2
            assert items[0]["ticker"] == "AAA"
            assert items[0]["purchasable_shares"] == int(10000 // items[0]["price"])
            assert items[0]["verdict"] in ("BUY_NOW", "NEAR_SUPPORT", "WAIT_PULLBACK")
            assert len(items[0]["report"]["causes"]) >= 1
            assert items[0]["trade_plan"]["stop_loss"] < items[0]["price"]

            # Asc order flips to BBB first when sorting by price asc/desc
            r_asc = client.get("/api/strategies/support-resistance/scan?universe=nifty50&period=3mo&budget=10000&sort_by=price&order=desc", headers=headers)
            assert r_asc.status_code == 200
            assert r_asc.json()["items"][0]["ticker"] == "BBB"


