"""Tests for closed-candle Order Block zones, OB-anchored 0.5×ATR SL, paired A/B backtest, and Flow Confluence."""

from __future__ import annotations

import tempfile
from unittest.mock import MagicMock, patch

import numpy as np
import pandas as pd
import pytest


@pytest.fixture()
def isolated_env(monkeypatch):
    with tempfile.TemporaryDirectory() as tmp:
        monkeypatch.setenv("AQUAPRO_HOME", tmp)
        monkeypatch.setenv("TRADINGAGENTS_HOME", tmp)
        monkeypatch.delenv("TRADINGAGENTS_AUTH_PASSWORD", raising=False)
        monkeypatch.delenv("TRADINGAGENTS_LOCAL_AUTH_SECRET", raising=False)
        monkeypatch.setenv("TRADINGAGENTS_ENV", "local")
        monkeypatch.setenv("TRADINGAGENTS_AUTH_MODE", "local")
        monkeypatch.setenv("TRADINGAGENTS_AUTH_SECRET", "test-auth-secret-not-for-production")
        monkeypatch.setenv("TRADINGAGENTS_AUTH_USERNAME", "test-user")

        from backend.db import ensure_db
        from backend.market_cache import clear_cache

        clear_cache()
        ensure_db()
        yield tmp


def _make_bullish_ob_series(pullback_into_zone: bool = True):
    """Build OHLCV arrays containing a clean down candle -> impulse breakout -> optional retest into OB."""
    n = 28
    opens = np.full(n, 100.0, dtype=float)
    highs = np.full(n, 101.0, dtype=float)
    lows = np.full(n, 99.0, dtype=float)
    closes = np.full(n, 100.2, dtype=float)
    volumes = np.full(n, 100_000.0, dtype=float)

    for i in range(12):
        base = 100.0 + i * 0.1
        opens[i] = base
        closes[i] = base + 0.3
        highs[i] = base + 0.9
        lows[i] = base - 0.7

    # Bar 12: bearish down candle BEFORE bullish impulse (Bullish Order Block)
    opens[12] = 102.0
    highs[12] = 102.5
    lows[12] = 100.0
    closes[12] = 100.4
    volumes[12] = 180_000.0

    # Bars 13..15: strong bullish impulse (> 1.8x trailing range & closes > prior high ~102.5)
    opens[13], highs[13], lows[13], closes[13] = 100.6, 105.0, 100.5, 104.5
    opens[14], highs[14], lows[14], closes[14] = 104.5, 108.5, 104.2, 108.0
    opens[15], highs[15], lows[15], closes[15] = 108.0, 110.0, 107.2, 109.2
    volumes[13:16] = 350_000.0

    for i in range(16, n):
        if pullback_into_zone and i >= n - 2:
            # Last 2 bars pull cleanly back inside [100.0, 102.5] without invalidating (< 100.0)
            c = 101.4 if i == n - 1 else 102.0
            opens[i] = c + 0.4
            highs[i] = c + 0.8
            lows[i] = 100.6
            closes[i] = c
        else:
            c = 109.0 - (i - 16) * 0.3
            opens[i] = c + 0.2
            highs[i] = c + 0.8
            lows[i] = max(103.5, c - 0.6)
            closes[i] = c
    return opens, highs, lows, closes, volumes


def _make_daily_shakeout_df():
    """Construct a 245-bar DataFrame with a Bullish OB right below signal entry + temporary SL shakeout -> +18% rally."""
    n = 245
    dates = pd.bdate_range("2025-06-02", periods=n)
    opens = np.full(n, 100.0, dtype=float)
    highs = np.full(n, 101.0, dtype=float)
    lows = np.full(n, 99.0, dtype=float)
    closes = np.full(n, 100.0, dtype=float)
    volumes = np.full(n, 100_000.0, dtype=float)

    for i in range(195):
        c = 80.0 + i * 0.14
        opens[i] = c - 0.25
        closes[i] = c
        highs[i] = c + 0.75
        lows[i] = c - 0.75

    # Bar 195: clean Bullish OB down candle around 105..107.6 before impulse
    opens[195], highs[195], lows[195], closes[195] = 107.5, 107.8, 105.0, 105.4
    volumes[195] = 200_000.0
    # Impulse breakout bars 196..198
    opens[196], highs[196], lows[196], closes[196] = 105.6, 111.0, 105.4, 110.5
    opens[197], highs[197], lows[197], closes[197] = 110.5, 114.5, 110.0, 113.8
    opens[198], highs[198], lows[198], closes[198] = 113.8, 115.0, 112.5, 113.0
    volumes[196:199] = 320_000.0

    # Bars 199..204: pullback settling above OB top (~108.5)
    for j, i in enumerate(range(199, 205)):
        c = 112.0 - j * 0.65
        opens[i] = c + 0.3
        closes[i] = c
        highs[i] = c + 0.7
        lows[i] = max(108.0, c - 0.5)

    # Bar 205: bullish breakout + volume spike -> BUY/STRONG BUY near 111.2 (ATR SL ~107.5, OB SL ~104.2)
    idx = 205
    prev_c = closes[idx - 1]
    c_sig = round(prev_c * 1.024, 2)
    opens[idx] = prev_c * 1.002
    closes[idx] = c_sig
    highs[idx] = c_sig * 1.004
    lows[idx] = prev_c * 0.996
    volumes[idx] = 380_000.0

    # Bar +1..+2: dip into 106.2 (stops tight ATR SL ~108, stays well above OB far-edge 0.5*ATR SL ~104.2!)
    opens[idx + 1], highs[idx + 1], lows[idx + 1], closes[idx + 1] = c_sig, c_sig * 1.001, c_sig * 0.985, c_sig * 0.988
    opens[idx + 2], highs[idx + 2], lows[idx + 2], closes[idx + 2] = c_sig * 0.988, c_sig * 0.99, 106.2, 107.2
    opens[idx + 3], highs[idx + 3], lows[idx + 3], closes[idx + 3] = 107.3, 110.0, 106.8, 109.6

    # Bars +4..+39: rally to +18% target
    for step in range(4, n - idx):
        mult = 1.0 + min(0.20, step * 0.012)
        c = round(c_sig * mult, 2)
        opens[idx + step] = round(c * 0.995, 2)
        closes[idx + step] = c
        highs[idx + step] = round(c * 1.005, 2)
        lows[idx + step] = round(c * 0.992, 2)

    return pd.DataFrame(
        {"Open": opens, "High": highs, "Low": lows, "Close": closes, "Volume": volumes},
        index=dates,
    ), idx


def test_detect_order_blocks_and_causal_no_lookahead():
    from backend.orderblocks import detect_order_blocks, locate_actionable_order_block

    opens, highs, lows, closes, volumes = _make_bullish_ob_series(pullback_into_zone=True)
    obs = detect_order_blocks(opens, highs, lows, closes, volumes)
    assert len(obs) >= 1
    bull_ob = next(o for o in obs if o["bull"])
    assert bull_ob["ob_idx"] == 12
    assert bull_ob["bot"] == pytest.approx(100.0, abs=0.05)
    assert bull_ob["top"] == pytest.approx(102.5, abs=0.05)
    assert bull_ob["str"] >= 1.8

    # Causal check: truncating series BEFORE the breakout (at bar 12) must NOT detect the future OB at bar 12
    pre_break = detect_order_blocks(opens[:13], highs[:13], lows[:13], closes[:13], volumes[:13])
    assert all(o["ob_idx"] != 12 for o in pre_break)

    loc = locate_actionable_order_block(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        direction=1,
        atr14=2.0,
        vwap=100.5,
        is_intraday=False,
    )
    primary = loc["primary"]
    assert primary is not None
    assert primary["bull"] is True
    assert primary["status"] == "IN_ZONE"
    assert primary["ob_sl"] == pytest.approx(primary["bot"] - 0.5 * 2.0, abs=0.05)
    assert 0 <= primary["quality"] <= 100


def test_volume_profile_flow_confluence_and_p90_strength():
    from backend.orderblocks import (
        apply_p90_flow_strength,
        compute_volume_profile_metrics,
        evaluate_flow_confluence,
    )

    n = 20
    opens = np.linspace(100.0, 118.0, n)
    lows = opens - 0.5
    closes = opens + 1.4
    highs = closes + 0.3
    volumes = np.linspace(100_000.0, 300_000.0, n)

    vp = compute_volume_profile_metrics(opens, highs, lows, closes, volumes, lookback_bars=20)
    assert vp["vwap"] is not None and vp["vwap"] < closes[-1]
    assert vp["poc"] is not None
    assert vp["buy_pct"] is not None and vp["buy_pct"] > 55.0
    assert vp["cvd"] is not None and vp["cvd"] > 0

    fc = evaluate_flow_confluence(
        ltp=float(closes[-1]),
        vwap=vp["vwap"],
        poc=vp["poc"],
        buy_pct=vp["buy_pct"],
        cvd=vp["cvd"],
        volume=vp["volume"],
        book_imbalance_pct=24.0,
    )
    assert fc["side"] == "BULL"
    assert fc["agree"] == 5
    assert fc["total_checks"] == 5
    assert fc["label"] == "5/5 BULL"

    # Neutral band test
    flat_fc = evaluate_flow_confluence(
        ltp=100.01,
        vwap=100.00,
        poc=100.00,
        buy_pct=50.5,
        cvd=10.0,
        volume=100_000.0,
        book_imbalance_pct=1.0,
    )
    assert flat_fc["side"] == "FLAT"

    # P90 normalization across a multi-stock universe
    items = [
        {"price": float(closes[-1]), "flow_confluence": fc},
        {
            "price": 200.0,
            "flow_confluence": evaluate_flow_confluence(
                ltp=200.0, vwap=205.0, poc=204.0, buy_pct=38.0, cvd=-80_000.0, volume=200_000.0, book_imbalance_pct=-18.0
            ),
        },
    ]
    apply_p90_flow_strength(items)
    assert 0 <= items[0]["flow_confluence"]["strength_score"] <= 100
    assert 0 <= items[1]["flow_confluence"]["strength_score"] <= 100
    assert items[0]["flow_confluence"]["strength_score"] > 50


def test_backtest_ob_sl_vs_atr_ab_and_db_persistence(isolated_env):
    from backend.db import get_recommender_backtest, list_recommender_backtest_runs
    from backend.simulation import compare_ob_vs_atr_backtest

    df, idx = _make_daily_shakeout_df()
    sig_date = df.index[idx].strftime("%Y-%m-%d")

    cmp_res = compare_ob_vs_atr_backtest(
        universe="custom_test",
        start_date=sig_date,
        end_date=sig_date,
        interval_days=1,
        interval="1d",
        _hist_map_override={"TESTSTOCK.NS": df},
    )
    assert "atr" in cmp_res and "ob_anchored" in cmp_res and "delta" in cmp_res
    assert cmp_res["atr"]["sl_mode"] == "atr"
    assert cmp_res["ob_anchored"]["sl_mode"] == "ob_anchored"
    assert cmp_res["atr"]["total_signals"] >= 1
    assert cmp_res["ob_anchored"]["total_signals"] == cmp_res["atr"]["total_signals"]

    # Verify DB persistence of sl_mode, sl_source, and ob_* fields
    ob_rows = get_recommender_backtest(cmp_res["ob_anchored"]["run_id"])
    assert len(ob_rows) >= 1
    assert any(r.get("sl_mode") == "ob_anchored" for r in ob_rows)
    assert any(r.get("ob_bot") is not None and r.get("ob_top") is not None for r in ob_rows)
    assert any(r.get("sl_source") == "OB_0.5ATR" for r in ob_rows)

    runs = list_recommender_backtest_runs()
    by_id = {r["run_id"]: r for r in runs}
    assert by_id[cmp_res["atr"]["run_id"]]["sl_mode"] == "atr"
    assert by_id[cmp_res["ob_anchored"]["run_id"]]["sl_mode"] == "ob_anchored"


def test_dhan_quote_depth_flow_merge_and_mock_safety(isolated_env, monkeypatch):
    from backend.brokers.dhan_instruments import DhanInstrument, register_instruments
    from backend.dhan_intelligence import clear_dhan_intelligence_cache, enrich_universe_with_dhan_intelligence

    clear_dhan_intelligence_cache()
    register_instruments([
        DhanInstrument("RELIANCE", "2885", "NSE_EQ", "EQUITY", "Reliance Industries"),
    ])

    fake_client = MagicMock()
    fake_client.get_market_movers.return_value = {"data": []}
    fake_client.get_news_headlines.return_value = {"data": []}
    fake_client.get_technical_indicators.return_value = {}
    fake_client.get_company_info.return_value = {}
    # Note: UNKNOWNSYM is NOT registered -> must be skipped by resolve_instrument pre-filter without raising
    fake_client.get_quote.return_value = {
        "data": {
            "NSE_EQ": {
                "2885": {
                    "last_price": 2960.0,
                    "average_price": 2930.0,
                    "buy_quantity": 750_000,
                    "sell_quantity": 250_000,
                    "volume": 2_000_000,
                }
            }
        }
    }

    items = {
        "RELIANCE": {
            "ticker": "RELIANCE",
            "price": 2958.0,
            "change_pct": 1.8,
            "score": 4.0,
            "direction": "STRONG BUY",
            "signals": [],
            "trade_plan": {"entry_limit": 2958.0, "stop_loss": 2900.0, "target_1": 3050.0, "atr_14": 32.0},
            "flow_confluence": {
                "vwap": 2935.0,
                "poc": 2925.0,
                "buy_pct": 62.0,
                "cvd": 400_000.0,
            },
        },
        "UNKNOWNSYM": {
            "ticker": "UNKNOWNSYM",
            "price": 100.0,
            "change_pct": 0.5,
            "score": 1.0,
            "direction": "NEUTRAL",
            "signals": [],
        },
    }

    summary = enrich_universe_with_dhan_intelligence(items, weights={}, client_override=fake_client)
    assert summary["enabled"] is True
    assert summary["quote_depth_matched"] == 1
    assert "RELIANCE" in fake_client.get_quote.call_args[0][0]
    assert "UNKNOWNSYM" not in fake_client.get_quote.call_args[0][0]

    rel = items["RELIANCE"]
    assert rel["flow_confluence"]["book_imbalance_pct"] == pytest.approx(50.0, abs=0.1)
    assert rel["flow_confluence"]["vwap"] == 2930.0
    assert rel["flow_confluence"]["agree"] == 5
    assert rel["dhan_intel"]["flow_label"] == "5/5 BULL"
    assert rel["dhan_intel"]["book_imbalance_pct"] == pytest.approx(50.0, abs=0.1)

    # Mock returning non-dict must degrade safely to 0 matches without crashing
    clear_dhan_intelligence_cache()
    bare_mock = MagicMock()
    bare_mock.get_market_movers.return_value = {"data": []}
    bare_mock.get_news_headlines.return_value = {"data": []}
    summary2 = enrich_universe_with_dhan_intelligence(items, weights={}, force_refresh=True, client_override=bare_mock)
    assert summary2["quote_depth_matched"] == 0


def test_chart_endpoint_returns_order_blocks(isolated_env, monkeypatch):
    import os
    from tests._support import configure_local_auth_environment, csrf_headers, fresh_test_client, login

    pre_keys = {k: os.environ.get(k) for k in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY")}
    import backend.app  # noqa: F401 - ensure load_dotenv runs before local auth override

    for k, v in pre_keys.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    configure_local_auth_environment()
    monkeypatch.setenv("TRADINGAGENTS_AUTH_MODE", "local")

    df, _ = _make_daily_shakeout_df()

    with patch("backend.routers.market_data.get_history_meta", return_value=(df, {"source": "unit_test"})):
        with fresh_test_client() as client:
            login(client)
            headers = csrf_headers(client)
            resp = client.get("/api/market-data/chart/RELIANCE?period=6mo&interval=1d", headers=headers)
            assert resp.status_code == 200
            body = resp.json()
            assert "order_blocks" in body
            assert "primary_order_block" in body
            assert isinstance(body["order_blocks"], list)
            assert len(body["order_blocks"]) >= 1
            assert body["primary_order_block"]["bot"] < body["primary_order_block"]["top"]


def test_volume_profile_ladder_and_setup_score():
    from backend.orderblocks import compute_setup_score, compute_volume_profile_ladder, locate_actionable_order_block

    o, h, l, c, v = _make_bullish_ob_series(pullback_into_zone=True)
    ob_info = locate_actionable_order_block(o, h, l, c, v, direction=1, is_intraday=True)
    primary = ob_info["primary"]
    assert primary is not None

    ladder = compute_volume_profile_ladder(
        o,
        h,
        l,
        c,
        v,
        lookback_bars=28,
        num_bins=16,
        value_area_pct=0.70,
        ob=primary,
        ltp=float(c[-1]),
        vwap=104.0,
    )
    bins = ladder["bins"]
    assert len(bins) == 16
    # Highest-to-lowest price ordering
    assert bins[0]["price_mid"] > bins[-1]["price_mid"]
    assert sum(1 for b in bins if b["is_poc"]) == 1
    assert any(b["in_value_area"] for b in bins)
    assert any(b["in_ob_zone"] for b in bins)
    assert any(b["has_ltp"] for b in bins)
    assert ladder["val"] <= ladder["poc"] <= ladder["vah"]

    sc_in = compute_setup_score(80.0, 4.0, {"status": "IN_ZONE", "dist_pct": 0.0, "quality": 90, "invalidated": False})
    sc_far = compute_setup_score(40.0, 1.0, {"status": "UNTESTED", "dist_pct": 3.0, "quality": 60, "invalidated": False})
    assert 75.0 <= sc_in <= 100.0
    assert sc_in > sc_far


def test_orderblocks_terminal_and_tredye_config_endpoints(isolated_env, monkeypatch):
    import os
    from tests._support import configure_local_auth_environment, csrf_headers, fresh_test_client, login

    pre_keys = {k: os.environ.get(k) for k in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY")}
    import backend.app  # noqa: F401 - ensure load_dotenv runs before local auth override

    for k, v in pre_keys.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    configure_local_auth_environment()
    monkeypatch.setenv("TRADINGAGENTS_AUTH_MODE", "local")

    df_bull, _ = _make_daily_shakeout_df()
    # Bearish reversed frame
    df_bear = df_bull.copy()
    df_bear["Close"] = 250.0 - (df_bear["Close"] - 80.0)
    df_bear["Open"] = 250.0 - (df_bear["Open"] - 80.0)
    hi_b = 250.0 - (df_bull["Low"] - 80.0)
    lo_b = 250.0 - (df_bull["High"] - 80.0)
    df_bear["High"] = hi_b
    df_bear["Low"] = lo_b

    frames = {
        "RELIANCE.NS": df_bull,
        "TCS.NS": df_bull,
        "HDFCBANK.NS": df_bull,
        "ICICIBANK.NS": df_bull,
        "INFY.NS": df_bear,
        "SBIN.NS": df_bear,
    }

    def fake_get_history(symbol, period="1y", interval="1d", force_refresh=False):
        return frames.get(symbol, pd.DataFrame())

    fake_tredye = {
        "RELIANCE": {
            "symbol": "RELIANCE",
            "ltp": float(df_bull["Close"].iloc[-1]),
            "chg_pct": 3.8,
            "vwap": float(df_bull["Close"].iloc[-1]) * 0.985,
            "poc": float(df_bull["Close"].iloc[-1]) * 0.98,
            "buy_pct": 68.0,
            "cvd": 550_000.0,
            "volume": 2_000_000.0,
            "book_imbalance_pct": 24.0,
            "buildup": "LONG BUILD-UP",
            "sector": "Energy",
        },
        "INFY": {
            "symbol": "INFY",
            "ltp": float(df_bear["Close"].iloc[-1]),
            "chg_pct": -3.2,
            "vwap": float(df_bear["Close"].iloc[-1]) * 1.015,
            "poc": float(df_bear["Close"].iloc[-1]) * 1.02,
            "buy_pct": 34.0,
            "cvd": -420_000.0,
            "volume": 1_800_000.0,
            "book_imbalance_pct": -21.0,
            "buildup": "SHORT BUILD-UP",
            "sector": "IT",
        },
    }

    with (
        patch("backend.routers.orderblocks.resolve_universe_tickers", return_value=["RELIANCE", "TCS", "HDFCBANK", "ICICIBANK", "INFY", "SBIN"]),
        patch("backend.routers.orderblocks.get_history", side_effect=fake_get_history),
        patch("backend.routers.orderblocks.fetch_orderflow_map", return_value=fake_tredye),
        patch("backend.routers.orderblocks.get_dhan_status", return_value={"configured": False}),
    ):
        with fresh_test_client() as client:
            login(client)
            headers = csrf_headers(client)

            # 1. Terminal endpoint with Tredye fusion + SETUP_SCORE
            resp = client.get("/api/orderblocks/terminal?universe=nifty50&interval=1d&sort=SETUP_SCORE", headers=headers)
            assert resp.status_code == 200
            body = resp.json()
            assert body["total_scanned"] == 6
            assert body["feeds"]["tredye"]["matched_symbols"] == 2
            assert body["pulse"]["total"] == 6
            assert len(body["hero_bulls"]) >= 1
            rel = next((x for x in body["bulls"] if x["ticker"] == "RELIANCE"), None)
            assert rel is not None
            assert rel["buildup"] == "LONG BUILD-UP"
            assert rel["flow_source"] == "tredye+ohlcv"
            assert len(rel["ladder"]["bins"]) == 18
            assert rel["setup_score"] > 0
            assert len(rel["spark_bars"]) == 28
            assert len(rel["plume_series"]) == 16
            assert rel["plume_series"][0] == 0.0
            assert rel["abs_chg"] is not None
            assert rel["trade_plan"]["rr_ratio"] == pytest.approx(2.8, abs=0.2)
            assert rel["trade_plan"]["risk_pct"] > 0
            assert len(body["pulse"]["dots"][0]["plume_series"]) == 16

            # 2. Tredye config saves & masks credentials cleanly
            cfg_resp = client.post(
                "/api/orderblocks/tredye-config",
                json={"email": "trader@example.com", "password": "super-secret-password", "cookie": "sid=secret123", "enabled": True},
                headers=headers,
            )
            assert cfg_resp.status_code == 200
            st = cfg_resp.json()["tredye"]
            assert st["configured"] is True
            assert st["has_cookie"] is True
            assert st["has_password"] is True
            assert "super-secret-password" not in str(cfg_resp.text)
            assert "secret123" not in str(cfg_resp.text)

            del_resp = client.delete("/api/orderblocks/tredye-config", headers=headers)
            assert del_resp.status_code == 200
            assert del_resp.json()["tredye"]["configured"] is False


def test_vectorized_resample_and_prefetched_orderblocks_cache(isolated_env, monkeypatch):
    import pandas as pd
    from backend.market_cache import resample_nse_intraday
    from tradingagents.utils.market_calendar import IST

    idx = pd.date_range("2026-06-01 09:15", "2026-06-03 15:15", freq="1h", tz=IST)
    idx = idx[(idx.hour >= 9) & (idx.hour <= 15)]
    df_1h = pd.DataFrame(
        {
            "Open": [100.0 + i for i in range(len(idx))],
            "High": [102.0 + i for i in range(len(idx))],
            "Low": [99.0 + i for i in range(len(idx))],
            "Close": [101.0 + i for i in range(len(idx))],
            "Volume": [1000.0] * len(idx),
        },
        index=idx,
    )

    r2 = resample_nse_intraday(df_1h, "2h", include_forming=True)
    r4 = resample_nse_intraday(df_1h, "4h", include_forming=True)
    assert not r2.empty and not r4.empty
    assert len(r2) == 9  # 3 days * 3 (09:15, 11:15, 13:15)
    assert len(r4) == 6  # 3 days * 2 (09:15, 13:15)
    assert set(r4.index.strftime("%H:%M")) == {"09:15", "13:15"}

    # Verify _analyze_ob_symbol uses prefetched_map directly without calling get_history
    from backend.routers.orderblocks import _analyze_ob_symbol

    o, h, l, c, v = _make_bullish_ob_series()
    df_daily = pd.DataFrame(
        {"Open": o, "High": h, "Low": l, "Close": c, "Volume": v},
        index=pd.bdate_range("2026-01-01", periods=len(c)),
    )
    with patch("backend.routers.orderblocks.get_history", side_effect=AssertionError("should not call get_history")):
        res = _analyze_ob_symbol(
            "RELIANCE",
            "1y",
            "1d",
            False,
            {},
            {},
            prefetched_map={"RELIANCE.NS": df_daily},
        )
    assert res is not None
    assert res["ticker"] == "RELIANCE"


def test_watchlist_enrichment_returns_sr_seasonality_and_ob_entry(isolated_env):
    from tests._support import csrf_headers, fresh_test_client, login
    from tradingagents.utils.market_calendar import IST

    o, h, l, c, v = _make_bullish_ob_series(pullback_into_zone=True)
    # Build 60+ daily bars with the OB pullback pattern at the tail so S/R + Seasonality + Bullish OB are populated
    pad = 40
    o_full = np.concatenate([np.full(pad, 98.0), o])
    h_full = np.concatenate([np.full(pad, 106.0), h])
    l_full = np.concatenate([np.full(pad, 96.0), l])
    c_full = np.concatenate([np.full(pad, 99.0), c])
    v_full = np.concatenate([np.full(pad, 90_000.0), v])
    end_bday = pd.Timestamp.now(tz=IST).normalize()
    while end_bday.weekday() >= 5:
        end_bday -= pd.Timedelta(days=1)
    idx = pd.date_range(end=end_bday, periods=len(c_full), freq="B")
    df = pd.DataFrame({"Open": o_full, "High": h_full, "Low": l_full, "Close": c_full, "Volume": v_full}, index=idx)

    with (
        patch("backend.routers.watchlist.prefetch_histories", return_value={"RELIANCE.NS": df}),
        patch("backend.routers.watchlist.peek_history_meta", return_value={"latest_bar": str(idx[-1])[:10]}),
        patch("backend.routers.watchlist.get_cached_history_only", return_value=df),
    ):
        with fresh_test_client() as client:
            login(client)
            headers = csrf_headers(client)
            add_res = client.post("/api/watchlist", json={"ticker": "RELIANCE", "name": "Reliance Industries"}, headers=headers)
            assert add_res.status_code == 200

            res = client.get("/api/watchlist", headers=headers)
            assert res.status_code == 200
            rows = res.json()
            assert len(rows) == 1
            row = rows[0]
            assert row["ticker"] == "RELIANCE"
            assert row["support"] is not None and row["support"]["level"] > 0
            assert row["resistance"] is not None and row["resistance"]["level"] > 0
            assert row["seasonality"] is not None and "avg_return_pct" in row["seasonality"]
            assert row["order_block"] is not None
            et = row["entry_timing"]
            assert et is not None
            assert et["verdict"] == "BUY_NOW"
            assert et["can_buy_now"] is True
            assert et["stop_loss"] < et["entry_price"] < et["target_1"]
            assert len(et["reasons"]) >= 1


def test_orderblocks_cache_first_reuse_and_no_sync_stall(isolated_env):
    from backend import market_cache as mc
    from backend.routers.orderblocks import _analyze_ob_symbol

    # Build a synthetic 1h/6mo frame cached only under 6mo (not 3mo)
    o, h, l, c, v = _make_bullish_ob_series(pullback_into_zone=True)
    n_h = 650
    pad_n = max(0, n_h - len(c))
    o_h = np.concatenate([np.full(pad_n, o[0]), o])[-n_h:]
    h_h = np.concatenate([np.full(pad_n, h[0]), h])[-n_h:]
    l_h = np.concatenate([np.full(pad_n, l[0]), l])[-n_h:]
    c_h = np.concatenate([np.full(pad_n, c[0]), c])[-n_h:]
    v_h = np.concatenate([np.full(pad_n, v[0]), v])[-n_h:]

    idx_1h = pd.date_range("2026-06-01 09:15", periods=n_h, freq="1h", tz=mc.IST)
    df_1h_6mo = pd.DataFrame(
        {"Open": o_h, "High": h_h, "Low": l_h, "Close": c_h, "Volume": v_h},
        index=idx_1h,
    )

    sym = "RELIANCE.NS"
    mc._ensure_hydrated()
    with mc._CACHE_LOCK:
        saved = dict(mc._HISTORY_CACHE)
        saved_meta = dict(mc._HISTORY_META)
        mc._HISTORY_CACHE[(sym, "6mo", "1h")] = (9e12, df_1h_6mo)
        mc._HISTORY_META[(sym, "6mo", "1h")] = {"mono_ts": 9e12, "bars": len(df_1h_6mo)}

    try:
        out_1h = mc.prefetch_cached_histories(["RELIANCE"], period="3mo", interval="1h")
        assert sym in out_1h
        assert 200 <= len(out_1h[sym]) <= 460

        out_4h = mc.prefetch_cached_histories(["RELIANCE"], period="6mo", interval="4h")
        assert sym in out_4h and not out_4h[sym].empty
    finally:
        with mc._CACHE_LOCK:
            mc._HISTORY_CACHE.clear()
            mc._HISTORY_CACHE.update(saved)
            mc._HISTORY_META.clear()
            mc._HISTORY_META.update(saved_meta)

    # Empty non-None prefetched_map must NOT trigger per-symbol get_history fallback calls
    with patch("backend.routers.orderblocks.get_history", side_effect=AssertionError("unexpected fallback call")):
        assert _analyze_ob_symbol("RELIANCE", "1mo", "15m", False, {}, {}, prefetched_map={}) is None




