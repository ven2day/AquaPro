"""Unit and API tests for AquaPro unified modules."""

from __future__ import annotations

import os
import tempfile
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient


def _sample_ohlcv(n: int = 80, trend: str = "up") -> pd.DataFrame:
    from backend.market_cache import expected_latest_trading_day

    dates = pd.bdate_range(end=expected_latest_trading_day(), periods=n)
    base = 100.0
    closes = []
    for i in range(n):
        if trend == "up":
            closes.append(base + i * 0.6 + np.sin(i / 4) * 1.5)
        elif trend == "down":
            closes.append(base + 50 - i * 0.6)
        else:
            closes.append(base + np.sin(i / 3) * 2.0)
    closes = np.array(closes, dtype=float)
    return pd.DataFrame(
        {
            "Open": closes * 0.995,
            "High": closes * 1.015,
            "Low": closes * 0.985,
            "Close": closes,
            "Volume": np.full(n, 150000.0),
        },
        index=dates,
    )


@pytest.fixture()
def isolated_home(monkeypatch):
    with tempfile.TemporaryDirectory() as tmp:
        monkeypatch.setenv("AQUAPRO_HOME", tmp)
        monkeypatch.setenv("TRADINGAGENTS_HOME", tmp)
        from backend.db import ensure_db
        from backend.market_cache import clear_cache
        clear_cache()
        ensure_db()
        yield tmp


def test_market_cache_hits_once(isolated_home):
    from backend.market_cache import get_history, normalize_yf_symbol

    assert normalize_yf_symbol("reliance") == "RELIANCE.NS"
    assert normalize_yf_symbol("NSE:TCS") == "TCS.NS"
    assert normalize_yf_symbol("BSE:500325") == "500325.BO"

    df = _sample_ohlcv(60)
    calls = {"count": 0}

    class FakeTicker:
        def __init__(self, sym):
            self.sym = sym

        def history(self, period="6mo", interval="1d"):
            calls["count"] += 1
            return df

    with patch("backend.market_cache.yf.Ticker", side_effect=FakeTicker):
        r1 = get_history("NHPC", period="6mo")
        r2 = get_history("NHPC.NS", period="6mo")
        assert len(r1) == 60
        assert len(r2) == 60
        assert calls["count"] == 1


def test_technical_engine_computes_all_indicators():
    from aquapro.indicators import TechnicalEngine

    df = _sample_ohlcv(80, trend="up")
    res = TechnicalEngine().compute(df, symbol="NHPC")

    assert res["symbol"] == "NHPC"
    assert res["bars"] == 80
    assert res["price"] > 0
    assert 0 <= res["score"] <= 100
    assert 0 <= res["reversal_prob"] <= 100
    for key in (
        "sma20", "sma50", "ema9", "ema21", "ema50", "ema200",
        "macd", "psar", "adx", "rsi", "stoch", "cci", "willr",
        "bb", "atr", "keltner", "supertrend", "obv", "vwap",
        "vol_sma", "fibonacci", "pivots", "ichimoku", "sr", "trade_plan",
    ):
        assert key in res
    assert res["trade_plan"]["sl_2atr"] < res["trade_plan"]["entry"] < res["trade_plan"]["target_1"]


def test_protection_8_layers_and_savings(isolated_home):
    from aquapro.protection import PositionIntel, SavingsLedger, evaluate_protection

    intel = PositionIntel()
    deep_pos = intel.classify("NHPC", avg_buy=100.0, qty=10, current_price=72.0)
    assert deep_pos["category"] == "DEEP_LOSS"

    ind = {
        "score": 45,
        "reversal_prob": 20,
        "rsi": {"value": 31},
        "signals": {"bull_pct": 40, "bearish": 5},
        "recommendation": "SELL",
        "trade_plan": {"rr_ratio": 1.0},
    }
    # L1 circuit breaker blocks new entries
    flat_pos = intel.classify("NHPC", avg_buy=0.0, qty=0, current_price=72.0)
    d1 = evaluate_protection("NHPC", ind, flat_pos, {"regime": "BEAR"}, day_pnl_pct=-3.5)
    assert d1["layer"] == "L1_CIRCUIT_BREAKER"
    assert d1["action"] == "WAIT"

    # L3 deep loss bear protection (when hard stop explicitly disabled)
    d3 = evaluate_protection("NHPC", ind, deep_pos, {"regime": "BEAR", "nifty_change": -0.5}, enforce_hard_stop=False)
    assert d3["layer"] == "L3_DEEP_BEAR"
    assert d3["action"] == "HOLD"

    # L6 profit target + 50/50 savings sweep
    win_pos = intel.classify("BEL", avg_buy=100.0, qty=10, current_price=115.0)
    d6 = evaluate_protection("BEL", ind, win_pos, {"regime": "BULL", "nifty_change": 0.4})
    assert d6["layer"] == "L6_TARGET"
    assert d6["action"] == "SELL"

    ledger = SavingsLedger()
    sweep = ledger.record_realized_profit("BEL", 1500.0, "Booked target")
    assert sweep["savings_transferred_inr"] == 750.0
    assert sweep["trading_reinvested_inr"] == 750.0
    assert ledger.summary()["total_saved_inr"] == 750.0


def test_ai_council_learning(isolated_home, monkeypatch):
    from aquapro.ai_council import AICouncil

    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    council = AICouncil()
    # Fallback when no keys set
    res = council.get_consensus("TCS", {"score": 78, "recommendation": "STRONG_BUY"}, {}, {"regime": "BULL"})
    assert res["action"] == "BUY"

    # Weight update (Gemini-only council members)
    votes = {"gemini_flash": {"action": "BUY", "confidence": 80}, "gemini_pro": {"action": "SELL", "confidence": 60}}
    updated = council.record_outcome(votes, was_profitable=True)
    assert updated["gemini_flash"]["weight"] == pytest.approx(1.05, abs=1e-3)
    assert updated["gemini_pro"]["weight"] == pytest.approx(0.95, abs=1e-3)


def test_trading_floor_accounts_candles_and_tick(isolated_home):
    from aquapro.trading_floor import FloorAccount, run_floor_tick
    from backend.db import get_db

    FloorAccount.ensure_defaults()
    # Simulate legacy non-Gemini rows left in SQLite from earlier installs
    with get_db() as conn:
        conn.execute("UPDATE aquapro_floor_accounts SET model_name = 'gpt-4o-mini' WHERE name = 'george'")
        conn.execute("UPDATE aquapro_floor_accounts SET model_name = 'claude-haiku-4-5-20251001' WHERE name = 'ray'")
        conn.execute("UPDATE aquapro_floor_accounts SET model_name = 'llama-3.3-70b-versatile' WHERE name = 'cathie'")

    migrated = FloorAccount.list_all()
    assert all(a.model_name.startswith("gemini-") for a in migrated)

    warren = FloorAccount.get("warren")
    assert warren.balance == 100_000.0

    fill = warren.buy_shares("RELIANCE", 5, "Value entry", price_override=1000.0)
    assert fill["status"] == "filled"
    assert warren.holdings["RELIANCE.NS"] == 5

    sell = warren.sell_shares("RELIANCE", 2, "Partial trim", price_override=1100.0)
    assert sell["status"] == "filled"
    assert warren.holdings["RELIANCE.NS"] == 3

    candles = warren.get_portfolio_candles("15min")
    assert len(candles) >= 1
    assert candles[0]["volume"] >= 7

    df = _sample_ohlcv(80, trend="up")
    with patch("aquapro.indicators.get_history", return_value=df), patch(
        "aquapro.trading_floor.get_latest_price", return_value=145.0
    ), patch("backend.market_regime.get_current_regime", return_value={"regime": "BULL", "nifty_change": 0.6}):
        tick_res = run_floor_tick(market_open=False, candidate_symbols=["NHPC", "BEL"])
        assert tick_res["market_open"] is False
        assert len(tick_res["accounts"]) == 4


def test_aquapro_fastapi_endpoints(isolated_home, monkeypatch):
    import backend.app  # noqa: F401 - ensure load_dotenv runs before test env override
    from tests._support import csrf_headers, fresh_test_client, login

    monkeypatch.delenv("TRADINGAGENTS_AUTH_PASSWORD", raising=False)
    monkeypatch.delenv("TRADINGAGENTS_LOCAL_AUTH_SECRET", raising=False)
    monkeypatch.setenv("TRADINGAGENTS_ENV", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_MODE", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_SECRET", "test-auth-secret-not-for-production")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_USERNAME", "test-user")

    df = _sample_ohlcv(80, trend="up")
    with fresh_test_client() as client:
        h = client.get("/api/health", headers={"Host": "localhost:8000"})
        assert h.status_code == 200
        assert h.json()["service"] == "aquapro"

        login(client)
        headers = csrf_headers(client)

        with patch("aquapro.indicators.get_history", return_value=df), patch(
            "backend.market_regime.get_current_regime", return_value={"regime": "BULL", "nifty_change": 0.4}
        ):
            t = client.get("/api/aquapro/technicals/NHPC", headers=headers)
            assert t.status_code == 200
            assert t.json()["symbol"] == "NHPC"

            p = client.post(
                "/api/aquapro/protection/evaluate",
                json={"symbol": "NHPC", "avg_buy": 100, "quantity": 10},
                headers=headers,
            )
            assert p.status_code == 200
            assert "decision" in p.json()


def test_mcp_server_registers_tools():
    from aquapro.mcp_server import mcp

    tools = mcp._tool_manager.list_tools() if hasattr(mcp, "_tool_manager") else []
    assert len(tools) >= 10


def test_backend_architecture_hardening_and_wal(isolated_home, monkeypatch):
    for key in (
        "TRADINGAGENTS_ENV",
        "TRADINGAGENTS_AUTH_MODE",
        "TRADINGAGENTS_AUTH_SECRET",
        "TRADINGAGENTS_AUTH_USERNAME",
        "TRADINGAGENTS_AUTH_PASSWORD",
        "TRADINGAGENTS_LOCAL_AUTH_SECRET",
        "FRONTEND_URL",
        "TRADINGAGENTS_FRONTEND_URL",
    ):
        monkeypatch.delenv(key, raising=False)
    from backend.db import ensure_db, get_db
    from backend.market_cache import cache_stats, clear_cache, get_history
    from tests._support import fresh_test_client

    ensure_db()
    with get_db() as conn:
        jm = conn.execute("PRAGMA journal_mode").fetchone()[0]
        assert jm.lower() == "wal"
        fk = conn.execute("PRAGMA foreign_keys").fetchone()[0]
        assert fk == 1
        indexes = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()
        }
        for idx in (
            "idx_backtest_trades_backtest_id",
            "idx_paper_trades_status_dt",
            "idx_aquapro_floor_logs_acc_dt",
        ):
            assert idx in indexes

    clear_cache()
    df = _sample_ohlcv(60)
    with patch("backend.market_cache.yf.Ticker") as mock_t:
        mock_t.return_value.history.return_value = df
        get_history("INFY", period="3mo")
        get_history("INFY", period="3mo")
    st = cache_stats()
    assert st["hits"] >= 1
    assert st["misses"] >= 1
    assert st["max_entries"] >= 3072

    with fresh_test_client() as client:
        res = client.get("/api/health?deep=true", headers={"Host": "localhost:8000", "X-Request-ID": "arch-check-1"})
        assert res.status_code == 200
        assert res.headers.get("x-request-id") == "arch-check-1"
        assert res.headers.get("x-content-type-options") == "nosniff"
        assert res.headers.get("x-frame-options") == "SAMEORIGIN"
        assert "x-process-time-ms" in res.headers
        body = res.json()
        assert body["status"] == "ok"
        assert body["database"]["ok"] is True
        assert body["database"]["journal_mode"].lower() == "wal"
        assert "cache" in body


def test_google_provider_test_falls_back_from_retired_model_404(isolated_home):
    from backend.settings_manager import test_api_key

    calls: list[str] = []

    class FakeModels:
        def generate_content(self, model: str, contents: str):
            calls.append(model)
            if model in ("gemini-2.5-flash", "gemini-3.5-flash-lite"):
                raise RuntimeError("404 NOT_FOUND: model no longer available to new users")
            return {"ok": True}

    class FakeClient:
        def __init__(self, api_key: str):
            self.models = FakeModels()

    with patch("google.genai.Client", FakeClient):
        res = test_api_key("google", key="AQ.test-key-value-12345")

    assert res["ok"] is True
    assert res["model"] == "gemini-3.8-flash"
    assert calls[0] == "gemini-3.5-flash-lite"


def test_horizon_split_auto_scanner_and_next_day_paper_queue(isolated_home, monkeypatch):
    from backend.auto_scanner import (
        list_scan_alerts,
        list_staged_paper_orders,
        run_auto_scan_cycle,
    )
    from backend.db import ensure_db, list_paper_trades
    from tests._support import csrf_headers, fresh_test_client, login

    ensure_db()
    # Strong uptrend breakout bar for RELIANCE and pullback/trend for INFY
    df_up = _sample_ohlcv(220, trend="up")
    df_up.iloc[-1, df_up.columns.get_loc("Volume")] = df_up["Volume"].iloc[-20:-1].mean() * 2.5
    df_up.iloc[-1, df_up.columns.get_loc("High")] = df_up["High"].iloc[-21:-1].max() * 1.02
    df_up.iloc[-1, df_up.columns.get_loc("Close")] = df_up["High"].iloc[-1] * 0.995

    with (
        patch("backend.recommender.UNIVERSES", {"nifty50": ["RELIANCE"], "nifty100": ["RELIANCE"], "bse250": ["RELIANCE"]}),
        patch("backend.recommender.get_history", return_value=df_up),
    ):
        cycle = run_auto_scan_cycle(universe="nifty50", min_signals=1, notify_telegram=False)

    assert cycle["ai_cost_inr"] == 0
    assert cycle["alerts_saved"] >= 1
    assert cycle["long_term_count"] >= 1  # 220 bars -> 200 SMA & Golden Stack -> Long-Term populated
    alerts = list_scan_alerts()
    assert any(a["ticker"] == "RELIANCE" for a in alerts)
    assert any(a["horizon"] == "LONG_TERM" and a["ticker"] == "RELIANCE" for a in alerts)
    with patch("backend.scanner.UNIVERSES", {"nifty50": ["TCS"], "nifty100": ["TCS"], "bse250": ["TCS"]}):
        assert list_scan_alerts(universe="nifty50") == []
    with patch("backend.scanner.UNIVERSES", {"nifty50": ["RELIANCE"], "nifty100": ["RELIANCE"], "bse250": ["RELIANCE"]}):
        assert any(a["ticker"] == "RELIANCE" for a in list_scan_alerts(universe="nifty50"))

    monkeypatch.delenv("TRADINGAGENTS_AUTH_PASSWORD", raising=False)
    monkeypatch.delenv("TRADINGAGENTS_LOCAL_AUTH_SECRET", raising=False)
    monkeypatch.setenv("TRADINGAGENTS_ENV", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_MODE", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_SECRET", "test-auth-secret-not-for-production")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_USERNAME", "test-user")

    with fresh_test_client() as client:
        login(client)
        headers = csrf_headers(client)

        last_low = float(df_up["Low"].iloc[-1])
        stage_res = client.post(
            "/api/auto-scanner/orders",
            json={
                "ticker": "RELIANCE",
                "horizon": "SHORT_TERM",
                "order_type": "LIMIT",
                "limit_price": round(last_low * 1.05, 2),
                "quantity": 10,
                "stop_loss": round(last_low * 0.95, 2),
                "target_price": round(last_low * 1.15, 2),
            },
            headers=headers,
        )
        assert stage_res.status_code == 200
        assert stage_res.json()["ok"] is True

        with patch("backend.auto_scanner.get_history", return_value=df_up):
            proc = client.post("/api/auto-scanner/orders/process?force_fill=true", headers=headers)
            assert proc.status_code == 200
            proc_body = proc.json()
            assert len(proc_body["filled"]) == 1
            assert proc_body["filled"][0]["ticker"] == "RELIANCE"

        filled_orders = list_staged_paper_orders(status="filled")
        assert len(filled_orders) == 1
        trades = list_paper_trades()
        assert any(t["ticker"] == "RELIANCE" and t["source"] == "next_day_queue" for t in trades)

        st = client.get("/api/auto-scanner/status", headers=headers)
        assert st.status_code == 200
        assert st.json()["ai_credits_used"] == 0


def test_market_cache_freshness_timestamps_and_refresh_all(isolated_home, monkeypatch):
    from backend.market_cache import (
        clear_cache,
        get_data_freshness_report,
        get_history_meta,
        refresh_universe_data,
    )
    from tests._support import csrf_headers, fresh_test_client, login

    clear_cache()
    df = _sample_ohlcv(70, trend="up")
    calls = {"count": 0}

    class FakeTicker:
        def __init__(self, sym):
            self.sym = sym

        def history(self, period="6mo", interval="1d"):
            calls["count"] += 1
            return df

    with patch("backend.market_cache.yf.Ticker", side_effect=FakeTicker):
        _, meta1 = get_history_meta("RELIANCE", period="6mo", force_refresh=False)
        assert meta1["fetched_at"] is not None
        assert meta1["latest_bar"] is not None
        assert meta1["source"] == "yfinance"
        assert calls["count"] == 1

        # Normal cached read does not refetch
        _, meta_hit = get_history_meta("RELIANCE", period="6mo", force_refresh=False)
        assert meta_hit["cache_hit"] is True
        assert calls["count"] == 1

        # force_refresh=True bypasses cache and updates timestamp
        _, meta2 = get_history_meta("RELIANCE", period="6mo", force_refresh=True)
        assert meta2["cache_hit"] is False
        assert calls["count"] == 2

    monkeypatch.delenv("TRADINGAGENTS_AUTH_PASSWORD", raising=False)
    monkeypatch.delenv("TRADINGAGENTS_LOCAL_AUTH_SECRET", raising=False)
    monkeypatch.setenv("TRADINGAGENTS_ENV", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_MODE", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_SECRET", "test-auth-secret-not-for-production")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_USERNAME", "test-user")

    with (
        patch("backend.scanner.UNIVERSES", {"nifty50": ["RELIANCE", "TCS"], "nifty100": ["RELIANCE", "TCS"], "bse250": ["RELIANCE", "TCS"]}),
        patch("backend.market_cache.yf.download", side_effect=RuntimeError("skip batch")),
        patch("backend.market_cache.yf.Ticker", side_effect=FakeTicker),
    ):
        report = refresh_universe_data(universe="nifty50", period="1y", force_refresh=True, include_indices=False)
        assert report["total_symbols"] == 2
        assert report["refreshed_ok"] == 2
        assert report["failed_count"] == 0
        assert report["refreshed_at_ist"]

        cov = get_data_freshness_report(universe="nifty50", period="1y")["universe_coverage"]
        assert cov["cached_symbols"] == 2
        assert all(row["fetched_at"] for row in cov["symbols"])

        with fresh_test_client() as client:
            login(client)
            headers = csrf_headers(client)

            f_res = client.get("/api/market-data/freshness?universe=nifty50", headers=headers)
            assert f_res.status_code == 200
            f_body = f_res.json()
            assert f_body["expected_trading_date"]
            assert f_body["universe_coverage"]["cached_symbols"] == 2

            r_res = client.post("/api/market-data/refresh-all?universe=nifty50&force_refresh=true", headers=headers)
            assert r_res.status_code == 200
            r_body = r_res.json()
            assert r_body["refreshed_ok"] == 4  # 2 equities + ^NSEI + ^NSEBANK indices
            assert r_body["refreshed_at"]


def test_market_cache_and_auto_scanner_survive_restart(isolated_home):
    import backend.auto_scanner as auto_mod
    import backend.market_cache as mc

    df = _sample_ohlcv(220, trend="up")

    class FakeTicker:
        def __init__(self, sym):
            self.sym = sym

        def history(self, period="1y", interval="1d"):
            return df

    with patch("backend.market_cache.yf.Ticker", side_effect=FakeTicker):
        _, meta = mc.get_history_meta("RELIANCE", period="1y", force_refresh=True)
        assert meta["latest_bar"]

    # Run a scan cycle to increment persistent runtime state
    with (
        patch("backend.recommender.UNIVERSES", {"nifty50": ["RELIANCE"], "nifty100": ["RELIANCE"], "bse250": ["RELIANCE"]}),
        patch("backend.recommender.get_history", return_value=df),
    ):
        auto_mod.run_auto_scan_cycle(universe="nifty50", min_signals=1, notify_telegram=False)

    # Simulate backend process restart by clearing in-memory state only (NOT SQLite!)
    with mc._CACHE_LOCK:
        mc._HISTORY_CACHE.clear()
        mc._HISTORY_META.clear()
        mc._HYDRATED_DB_PATH = None
    auto_mod._RUNTIME_STATUS["cycles_completed"] = 0
    auto_mod._RUNTIME_STATUS["last_scan_at"] = None
    auto_mod._HYDRATED_RUNTIME_PATH = None

    # Hydrate without network access and confirm everything survived restart
    with patch("backend.market_cache.yf.Ticker", side_effect=AssertionError("should read from SQLite cache")):
        peeked = mc.peek_history_meta("RELIANCE", period="1y")
        assert peeked is not None
        assert peeked["bars"] == 220
        assert peeked["fetched_at"] == meta["fetched_at"]

        status = auto_mod.get_auto_scanner_status()
        assert status["runtime"]["cycles_completed"] >= 1
        assert status["runtime"]["last_scan_at"] is not None


def test_custom_csv_universe_available_everywhere(isolated_home, monkeypatch):
    from tests._support import csrf_headers, fresh_test_client, login

    monkeypatch.delenv("TRADINGAGENTS_AUTH_PASSWORD", raising=False)
    monkeypatch.delenv("TRADINGAGENTS_LOCAL_AUTH_SECRET", raising=False)
    monkeypatch.setenv("TRADINGAGENTS_ENV", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_MODE", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_SECRET", "test-auth-secret-not-for-production")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_USERNAME", "test-user")

    df = _sample_ohlcv(220, trend="up")

    class FakeTicker:
        def __init__(self, sym):
            self.sym = sym

        def history(self, period="1y", interval="1d"):
            return df

    csv_payload = "Symbol,Company\nRELIANCE.NS,Reliance Industries\nTCS,Tata Consultancy\nRELIANCE,Duplicate\n"

    with fresh_test_client() as client:
        login(client)
        headers = csrf_headers(client)

        create_res = client.post(
            "/api/universes/custom",
            json={"name": "My Core Basket", "csv_text": csv_payload},
            headers=headers,
        )
        assert create_res.status_code == 200
        created = create_res.json()
        slug = created["slug"]
        assert created["symbols"] == ["RELIANCE", "TCS"]
        assert created["count"] == 2

        list_res = client.get("/api/universes/", headers=headers)
        assert list_res.status_code == 200
        list_body = list_res.json()
        assert slug in list_body
        assert "bse250" not in list_body
        assert all(item["slug"] != "bse250" for item in list_body["items"])
        custom_entry = next(item for item in list_body["items"] if item["slug"] == slug)
        assert custom_entry["is_custom"] is True
        assert custom_entry["symbols"] == ["RELIANCE", "TCS"]

        # Validate CSV detects wrong/unrecognized symbols before saving edits
        from backend.brokers.dhan_instruments import DhanInstrument

        with patch(
            "backend.brokers.dhan_instruments.resolve_instrument",
            side_effect=lambda s: DhanInstrument("RELIANCE", "2885", "NSE_EQ", "EQUITY", "Reliance Industries") if s == "RELIANCE" else None,
        ):
            val_res = client.post(
                "/api/universes/validate",
                json={"csv_text": "RELIANCE\nBADTICKER123"},
                headers=headers,
            )
            assert val_res.status_code == 200
            val_body = val_res.json()
            assert val_body["valid_count"] == 1
            assert val_body["invalid"] == ["BADTICKER123"]

        # Edit existing custom universe in-place via slug
        upd_res = client.post(
            "/api/universes/custom",
            json={"name": "My Core Basket Renamed", "csv_text": "RELIANCE\nINFY", "slug": slug},
            headers=headers,
        )
        assert upd_res.status_code == 200
        assert upd_res.json()["slug"] == slug
        assert upd_res.json()["symbols"] == ["RELIANCE", "INFY"]

        # Revert to RELIANCE, TCS for downstream freshness/recommender assertions
        client.post(
            "/api/universes/custom",
            json={"name": "My Core Basket", "csv_text": "RELIANCE\nTCS", "slug": slug},
            headers=headers,
        )

        # Auto-scanner accepts the custom universe
        cfg_res = client.put(
            "/api/auto-scanner/config",
            json={"universe": slug},
            headers=headers,
        )
        assert cfg_res.status_code == 200
        assert cfg_res.json()["config"]["universe"] == slug

        with (
            patch("backend.market_cache.yf.download", side_effect=RuntimeError("skip batch")),
            patch("backend.market_cache.yf.Ticker", side_effect=FakeTicker),
        ):
            ref_res = client.post(f"/api/market-data/refresh-all?universe={slug}&force_refresh=true", headers=headers)
            assert ref_res.status_code == 200
            assert ref_res.json()["refreshed_ok"] == 4  # 2 stocks + 2 indices

            fr_res = client.get(f"/api/market-data/freshness?universe={slug}", headers=headers)
            assert fr_res.status_code == 200
            assert fr_res.json()["universe_coverage"]["total_symbols"] == 2
            assert fr_res.json()["universe_coverage"]["cached_symbols"] == 2

            rec_res = client.get(f"/api/recommend/?universe={slug}&min_signals=1", headers=headers)
            assert rec_res.status_code == 200
            assert rec_res.json()["universe"] == slug
            assert rec_res.json()["total_analyzed"] == 2

        import json
        from backend.db import get_setting
        from backend.fast_store import fast_get, fast_set
        from backend.market_cache import _LAST_BULK_REFRESH
        from backend.universe_store import canonicalize_universe_slug

        fast_set(f"swing:top_setups:{slug}:12", {"universe": slug, "bullish_setups": []}, ttl_seconds=600)
        assert slug in _LAST_BULK_REFRESH

        del_res = client.delete(f"/api/universes/custom/{slug}", headers=headers)
        assert del_res.status_code == 200
        assert del_res.json()["ok"] is True

        assert fast_get(f"swing:top_setups:{slug}:12") is None
        assert slug not in _LAST_BULK_REFRESH
        raw_bulk = get_setting("market_bulk_refresh_report") or "{}"
        assert slug not in (json.loads(raw_bulk).get("by_universe") or {})
        raw_cfg = get_setting("auto_scan_config") or "{}"
        assert (json.loads(raw_cfg).get("universe") or "") != slug
        assert canonicalize_universe_slug(slug, default_key="nifty100") == "nifty100"


def test_fast_store_cache_and_nan_safety(isolated_home):
    import json
    from backend.fast_store import fast_get, fast_invalidate, fast_set
    from backend.recommender import _sanitize_json_safe

    fast_set("bench:key", {"ok": True, "score": 4.2}, ttl_seconds=120)
    assert fast_get("bench:key") == {"ok": True, "score": 4.2}

    fast_invalidate("bench:")
    assert fast_get("bench:key") is None

    dirty = {"a": float("nan"), "b": [1.5, float("inf")], "nested": {"x": -float("inf"), "y": 2.0}}
    clean = _sanitize_json_safe(dirty)
    assert clean == {"a": None, "b": [1.5, None], "nested": {"x": None, "y": 2.0}}
    json.dumps(clean, allow_nan=False)


def test_incremental_tail_merge_and_split_guard(isolated_home):
    import pandas as pd
    import backend.market_cache as mc

    base_df = _sample_ohlcv(220, trend="up")
    anchor = mc.expected_previous_trading_day()
    base_df.index = pd.bdate_range(end=anchor, periods=len(base_df))
    requested_periods: list[str] = []

    class FakeTickerNormal:
        def __init__(self, sym):
            self.sym = sym

        def history(self, period="1y", interval="1d"):
            requested_periods.append(period)
            if period == "5d":
                tail = base_df.iloc[-3:].copy()
                # Append one brand-new trading day + update last close cleanly (< 25% move)
                next_dt = pd.Timestamp(tail.index[-1]) + pd.Timedelta(days=1)
                new_row = tail.iloc[[-1]].copy()
                new_row.index = pd.DatetimeIndex([next_dt])
                new_row["Close"] = float(tail["Close"].iloc[-1]) * 1.02
                return pd.concat([tail, new_row])
            return base_df.copy()

    # Cold pull hits full "1y"
    with patch("backend.market_cache.yf.Ticker", side_effect=FakeTickerNormal):
        df1, meta1 = mc.get_history_meta("RELIANCE", period="1y", force_refresh=True)
        assert len(df1) == 220
        assert requested_periods == ["1y"]

        # Warm force_refresh hits ONLY incremental "5d" and appends the new day
        df2, meta2 = mc.get_history_meta("RELIANCE", period="1y", force_refresh=True)
        assert requested_periods == ["1y", "5d"]
        assert meta2["source"] == "yfinance_incremental"
        assert len(df2) == 221
        assert float(df2["Close"].iloc[-1]) == pytest.approx(float(base_df["Close"].iloc[-1]) * 1.02, rel=1e-4)

    # Split/bonus jump (> 25% divergence on overlap) forces automatic full "1y" re-pull
    split_periods: list[str] = []
    halved_full = base_df.copy()
    for col in ("Open", "High", "Low", "Close"):
        halved_full[col] = halved_full[col] * 0.5

    class FakeTickerSplit:
        def __init__(self, sym):
            self.sym = sym

        def history(self, period="1y", interval="1d"):
            split_periods.append(period)
            if period == "5d":
                tail = halved_full.iloc[-3:].copy()
                return tail
            return halved_full.copy()

    with patch("backend.market_cache.yf.Ticker", side_effect=FakeTickerSplit):
        df3, meta3 = mc.get_history_meta("RELIANCE", period="1y", force_refresh=True)
        assert split_periods == ["5d", "1y"]
        assert meta3["source"] == "yfinance"
        assert float(df3["Close"].iloc[0]) == pytest.approx(float(halved_full["Close"].iloc[0]), rel=1e-4)

    # Dhan batch quote overlay patches today's candle cleanly
    class FakeDhan:
        def _resolve(self, sym):
            class Inst:
                exchange_segment = "NSE_EQ"
                security_id = "2885"
            return Inst()

        def get_quote(self, syms):
            return {
                "status": "success",
                "data": {
                    "NSE_EQ": {
                        "2885": {
                            "last_price": float(halved_full["Close"].iloc[-1]) * 1.01,
                            "last_trade_time": f"{pd.Timestamp(df3.index[-1]).strftime('%d/%m/%Y')} 15:30:00",
                            "volume": 999999,
                            "ohlc": {
                                "open": float(halved_full["Close"].iloc[-1]),
                                "high": float(halved_full["Close"].iloc[-1]) * 1.015,
                                "low": float(halved_full["Close"].iloc[-1]) * 0.995,
                                "close": float(halved_full["Close"].iloc[-1]),
                            },
                        }
                    }
                },
            }

    with (
        patch("backend.brokers.dhan.dhan_ready", return_value=True),
        patch("backend.brokers.dhan.get_dhan_client", return_value=FakeDhan()),
    ):
        patched = mc.overlay_dhan_live_quotes({"RELIANCE.NS": df3})
        assert "RELIANCE.NS" in patched
        assert float(patched["RELIANCE.NS"]["Close"].iloc[-1]) == pytest.approx(
            float(halved_full["Close"].iloc[-1]) * 1.01,
            rel=1e-4,
        )


def test_dhan_instrument_master_underlying_symbol_and_alias(isolated_home):
    from pathlib import Path
    from backend.brokers import dhan_instruments as di

    csv_file = Path(isolated_home) / "NSE_EQ.csv"
    csv_file.write_text(
        "EXCH_ID,SEGMENT,SECURITY_ID,ISIN,INSTRUMENT,UNDERLYING_SECURITY_ID,UNDERLYING_SYMBOL,SYMBOL_NAME,DISPLAY_NAME,INSTRUMENT_TYPE,SERIES\n"
        "NSE,E,2885,INE002A01018,EQUITY,2885,RELIANCE,RELIANCE INDUSTRIES LTD,Reliance Industries,ES,EQ\n"
        "NSE,E,999999,INE002A08001,EQUITY,999999,RELIANCE,RELIANCE BOND 9%,Reliance Bond,DEB,N1\n"
        "NSE,E,3456,INE155A01022,EQUITY,3456,TMPV,TATA MOTORS PASS VEH LTD,Tata Motors Pass Veh,ES,EQ\n"
        "NSE,E,18652,INE726G01019,EQUITY,18652,ICICILIFE,ICICI LIFE INSURANCE LTD,ICICI Pru Life,ES,EQ\n",
        encoding="utf-8",
    )
    parsed = di._parse_segment_csv(str(csv_file), "NSE_EQ")
    assert parsed["RELIANCE"].security_id == "2885"
    assert parsed["TMPV"].security_id == "3456"
    assert parsed["ICICILIFE"].security_id == "18652"

    with patch.dict(di._SEGMENT_MAP, {"NSE_EQ": parsed}, clear=False):
        with patch.dict(di._SEGMENT_LOADED_AT, {"NSE_EQ": 9999999999.0}, clear=False):
            rel = di.resolve_instrument("RELIANCE.NS")
            assert rel is not None and rel.security_id == "2885"
            tata = di.resolve_instrument("TATAMOTORS.NS")
            assert tata is not None and tata.security_id == "3456"
            icici = di.resolve_instrument("ICICIPRULI.NS")
            assert icici is not None and icici.security_id == "18652"
            nifty = di.resolve_instrument("^NSEI")
            assert nifty is not None and nifty.exchange_segment == "IDX_I" and nifty.security_id == "13"


def test_forward_tester_paper_lifecycle_and_api(isolated_home, monkeypatch):
    import pandas as pd
    import backend.forward_tester as ft
    from backend.db import list_paper_trades
    from tests._support import csrf_headers, fresh_test_client, login

    monkeypatch.delenv("TRADINGAGENTS_AUTH_PASSWORD", raising=False)
    monkeypatch.delenv("TRADINGAGENTS_LOCAL_AUTH_SECRET", raising=False)
    monkeypatch.setenv("TRADINGAGENTS_ENV", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_MODE", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_SECRET", "test-auth-secret-not-for-production")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_USERNAME", "test-user")

    # Build 25 daily bars where bar -1 triggers both volume spike & breakout cleanly
    base = _sample_ohlcv(25, trend="up")
    prev_high = float(base["High"].iloc[:-1].max())
    avg_vol = float(base["Volume"].iloc[:-1].mean())
    base.iloc[-1, base.columns.get_loc("High")] = prev_high * 1.03
    base.iloc[-1, base.columns.get_loc("Close")] = prev_high * 1.02
    base.iloc[-1, base.columns.get_loc("Volume")] = avg_vol * 2.5

    # Next-day frame hits target (+6%) on bar after entry_date
    next_day = base.copy()
    next_dt = pd.Timestamp(base.index[-1]) + pd.Timedelta(days=1)
    hit_row = base.iloc[[-1]].copy()
    hit_row.index = pd.DatetimeIndex([next_dt])
    hit_row["Open"] = float(base["Close"].iloc[-1]) * 1.01
    hit_row["High"] = float(base["Close"].iloc[-1]) * 1.06
    hit_row["Low"] = float(base["Close"].iloc[-1]) * 1.005
    hit_row["Close"] = float(base["Close"].iloc[-1]) * 1.055
    next_day = pd.concat([base, hit_row])

    with fresh_test_client() as client:
        login(client)
        headers = csrf_headers(client)

        cfg_res = client.put(
            "/api/performance/forward/config",
            json={
                "enabled": True,
                "universe": "nifty50",
                "strategies": ["breakout", "volume"],
                "hold_days": 3,
                "stop_loss_pct": 3.0,
                "target_pct": 5.0,
                "slippage_pct": 0.15,
                "include_statutory_costs": False,
                "max_open_trades": 2,
                "capital_per_trade": 20000.0,
            },
            headers=headers,
        )
        assert cfg_res.status_code == 200
        assert cfg_res.json()["config"]["strict_paper_only"] is True

        # Day T: opens up to max_open_trades=2 virtual paper trades & mirrors to paper_trades
        with (
            patch("backend.forward_tester.UNIVERSES", {"nifty50": ["RELIANCE"], "nifty100": ["RELIANCE"]}),
            patch("backend.forward_tester.prefetch_histories", return_value={"RELIANCE.NS": base}),
        ):
            r1 = client.post("/api/performance/forward/run?universe=nifty50", headers=headers)
            assert r1.status_code == 200
            b1 = r1.json()
            assert b1["opened_count"] == 2
            assert b1["ai_cost_inr"] == 0

            # Repeat same day -> deduplicated cleanly (0 newly opened)
            r1_dup = client.post("/api/performance/forward/run?universe=nifty50", headers=headers)
            assert r1_dup.status_code == 200
            assert r1_dup.json()["opened_count"] == 0

        papers = list_paper_trades()
        assert len(papers) == 2
        assert all(p["source"] == "forward_test" for p in papers)

        # Day T+1: advances open trades -> TARGET hit -> net_pnl_pct reflects 5.0 - 0.15 = 4.85%
        with (
            patch("backend.forward_tester.UNIVERSES", {"nifty50": ["RELIANCE"], "nifty100": ["RELIANCE"]}),
            patch("backend.forward_tester.prefetch_histories", return_value={"RELIANCE.NS": next_day}),
        ):
            r2 = client.post("/api/performance/forward/run?universe=nifty50", headers=headers)
            assert r2.status_code == 200
            assert r2.json()["closed_count"] == 2

        st = client.get("/api/performance/forward/status", headers=headers).json()
        assert st["overall"]["closed_trades"] == 2
        assert st["overall"]["win_rate"] == 100.0
        assert st["scorecard"]["breakout"]["avg_net_return"] == pytest.approx(4.85, abs=0.05)
        closed_rows = [tr for tr in st["trades"] if tr["status"] == "closed"]
        assert len(closed_rows) == 2
        assert all(tr["exit_reason"] == "TARGET" for tr in closed_rows)

        rst = client.delete("/api/performance/forward/reset", headers=headers)
        assert rst.status_code == 200
        assert rst.json()["deleted"] >= 2


def test_cash_equity_playbooks_and_qualification_gate(isolated_home):
    import numpy as np
    import pandas as pd
    import backend.forward_tester as ft
    from backend.db import get_db

    # 1. Verify Donchian Breakout (20d + 50d SMA trend)
    idx = pd.bdate_range("2026-01-01", periods=60)
    closes_don = np.linspace(100.0, 120.0, 60)
    closes_don[-2] = 118.0
    closes_don[-1] = 126.0
    highs_don = closes_don + 1.0
    lows_don = closes_don - 1.0
    df_don = pd.DataFrame(
        {"Open": closes_don - 0.5, "High": highs_don, "Low": lows_don, "Close": closes_don, "Volume": np.full(60, 100_000.0)},
        index=idx,
    )
    sigs_don = ft.detect_signals_from_frame("INFY", df_don, ["donchian"])
    assert len(sigs_don) == 1 and sigs_don[0]["direction"] == "LONG"

    # 2. Verify Bollinger Reversion (oversold drop to lower band + RSI <= 35)
    closes_bb = np.concatenate([np.full(30, 200.0), np.linspace(199.0, 180.0, 10), [168.0]])
    df_bb = pd.DataFrame(
        {
            "Open": np.concatenate([closes_bb[:-1], [167.0]]),
            "High": closes_bb + 1.5,
            "Low": closes_bb - 1.5,
            "Close": closes_bb,
            "Volume": np.full(len(closes_bb), 80_000.0),
        },
        index=pd.bdate_range("2026-01-01", periods=len(closes_bb)),
    )
    sigs_bb = ft.detect_signals_from_frame("TCS", df_bb, ["bollinger_reversion"])
    assert len(sigs_bb) == 1 and sigs_bb[0]["direction"] == "LONG"

    # 3. Verify Golden Cross (20-SMA crosses above 50-SMA cleanly)
    closes_gc = np.concatenate([np.full(45, 100.0), np.full(14, 99.0), [140.0]])
    df_gc = pd.DataFrame(
        {"Open": closes_gc - 0.5, "High": closes_gc + 1.0, "Low": closes_gc - 1.0, "Close": closes_gc, "Volume": np.full(60, 120_000.0)},
        index=idx,
    )
    sigs_gc = ft.detect_signals_from_frame("HDFCBANK", df_gc, ["golden_cross"])
    assert len(sigs_gc) == 1 and sigs_gc[0]["direction"] == "LONG"

    # 4. Verify 30-trade Live Qualification Gate + NIFTY benchmark delta
    ft.ensure_db()
    with get_db() as conn:
        for i in range(32):
            net_pct = 2.5 if i % 4 != 0 else -1.2
            conn.execute(
                """
                INSERT INTO forward_test_trades (
                    strategy, universe, ticker, direction, signal_date, entry_date, exit_date,
                    entry_price, current_price, exit_price, stop_loss_price, target_price,
                    quantity, hold_days_target, trading_days_held, slippage_pct,
                    gross_pnl_pct, net_pnl_pct, net_pnl_inr, exit_reason, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "donchian", "nifty50", f"STK{i}", "LONG", "2026-10-01", "2026-10-01", "2026-10-05",
                    100.0, 102.5, 102.5, 97.0, 105.0, 200, 3, 2, 0.15,
                    net_pct + 0.15, net_pct, net_pct * 200.0, "TARGET" if net_pct > 0 else "SL", "closed",
                ),
            )
    nifty_df = pd.DataFrame(
        {"Open": [24000.0, 24500.0], "High": [24100.0, 24600.0], "Low": [23900.0, 24400.0], "Close": [24000.0, 24600.0], "Volume": [1.0, 1.0]},
        index=pd.bdate_range("2026-10-01", periods=2),
    )
    with patch("backend.market_cache.get_cached_history_only", return_value=nifty_df):
        status = ft.get_forward_test_status()
    assert status["benchmark"]["benchmark_return_pct"] == 2.5
    assert status["scorecard"]["donchian"]["qualified_for_live"] is True
    assert status["scorecard"]["gap"]["qualified_for_live"] is False
    assert status["overall"]["qualified_strategies_count"] == 1
    assert "NIFTY_50" in status["race_series"]["series"]
    assert "donchian" in status["race_series"]["series"]
    assert len(ft.SWING_STRATEGIES) == 14 and len(ft.INTRADAY_STRATEGIES) == 4

    # 5. Verify 3-Lock Live Safety Gate + Hard ₹ Cap + Kill Switch
    with pytest.raises(ValueError, match="Lock 1 blocked"):
        ft.arm_strategy_for_live("gap", armed=True, hard_cap_inr=10000.0)

    # Disallowed before Lock 2 & Lock 3
    with patch("backend.market_cache.get_cached_history_only", return_value=nifty_df):
        ok0, reason0, _ = ft.evaluate_live_execution_guardrails("donchian", 5000.0)
        assert not ok0 and reason0 == "lock3_master_locked"

        # Arm Lock 2 on qualified strategy + unlock Lock 3 (still sandbox by default!)
        ft.arm_strategy_for_live("donchian", armed=True, broker="DHAN", hard_cap_inr=8000.0, sandbox_only=True)
        ok1, reason1, _ = ft.evaluate_live_execution_guardrails("donchian", 5000.0)
        assert not ok1 and reason1 == "lock3_master_locked"

        ft.set_master_live_lock(master_live_unlocked=True, sandbox_only=True, hard_global_cap_inr=15000.0)
        ok2, mode2, _ = ft.evaluate_live_execution_guardrails("donchian", 5000.0)
        assert ok2 and mode2 == "sandbox"

        # Hard ₹ cap enforcement
        ok_cap, cap_reason, _ = ft.evaluate_live_execution_guardrails("donchian", 9500.0)
        assert not ok_cap and cap_reason == "strategy_hard_cap_exceeded"

        # Emergency Kill Switch freezes Lock 3 cleanly
        ft.engage_kill_switch(True)
        ok_kill, kill_reason, _ = ft.evaluate_live_execution_guardrails("donchian", 5000.0)
        assert not ok_kill and kill_reason == "kill_switch_engaged"


def test_my_strategies_plugin_loader_and_intraday_signals(isolated_home, tmp_path):
    import numpy as np
    import pandas as pd
    import backend.forward_tester as ft
    from backend.strategy_plugins import evaluate_custom_strategy, load_custom_strategies

    # 1. Valid custom plugin + faulty plugin isolation
    p_ok = tmp_path / "custom_momentum.py"
    p_ok.write_text(
        'STRATEGY_META = {"id": "custom_alpha", "name": "Custom Alpha Edge", "style": "swing", "hold_days": 4}\n'
        'def generate_signal(ticker, hist):\n'
        '    return {"direction": "LONG", "strength": 3.2, "signal_type": "Custom Alpha Trigger"}\n'
    )
    p_bad = tmp_path / "broken_plugin.py"
    p_bad.write_text("raise RuntimeError('syntax/runtime error')\n")

    res = load_custom_strategies(plugins_dir=tmp_path)
    assert "custom_alpha" in res["plugins"]
    assert len(res["errors"]) == 1 and res["errors"][0]["file"] == "broken_plugin.py"

    df_d = _sample_ohlcv(30, trend="up")
    ev = evaluate_custom_strategy(res["plugins"]["custom_alpha"], "TCS", df_d, "2026-12-18", 3500.0)
    assert ev is not None and ev["strategy"] == "custom_alpha" and ev["direction"] == "LONG"

    # 2. Intraday ORB & VWAP Bounce checks on synthetic 15m bars
    idx15 = pd.date_range("2026-12-18 09:15", periods=6, freq="15min")
    df15 = pd.DataFrame(
        {
            "Open": [100.0, 100.5, 101.0, 101.2, 100.8, 101.5],
            "High": [101.2, 101.5, 101.4, 101.6, 101.9, 103.5],
            "Low": [99.8, 100.1, 100.7, 100.9, 100.5, 101.4],
            "Close": [100.5, 101.1, 101.0, 101.3, 101.4, 103.2],
            "Volume": [10000.0, 12000.0, 11000.0, 13000.0, 14000.0, 32000.0],
        },
        index=idx15,
    )
    sigs_15 = ft.detect_intraday_signals_from_frame("INFY", df15, ["orb_breakout", "intraday_momentum"])
    assert any(s["strategy"] == "orb_breakout" and s["direction"] == "LONG" for s in sigs_15)


def test_ai_ops_per_call_cost_and_30usd_budget_limit(isolated_home, monkeypatch):
    import backend.ai_ops as ai_ops
    from tests._support import csrf_headers, fresh_test_client, login

    monkeypatch.delenv("TRADINGAGENTS_AUTH_PASSWORD", raising=False)
    monkeypatch.delenv("TRADINGAGENTS_LOCAL_AUTH_SECRET", raising=False)
    monkeypatch.setenv("TRADINGAGENTS_ENV", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_MODE", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_SECRET", "test-auth-secret-not-for-production")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_USERNAME", "test-user")

    with fresh_test_client() as client:
        login(client)
        headers = csrf_headers(client)

        s0 = client.get("/api/settings/ai-ops", headers=headers)
        assert s0.status_code == 200
        b0 = s0.json()["budget"]
        assert b0["limit_usd"] == 30.0
        assert b0["remaining_usd"] == 30.0
        assert b0["status"] == "ok"

        # Log individual calls cleanly with ai_ops_scope context
        class FakeMsg:
            usage_metadata = {"input_tokens": 100000, "output_tokens": 20000}
            response_metadata = {"model_name": "gemini-3.8-flash"}

        with ai_ops.ai_ops_scope("deep_analysis", "RELIANCE.NS"):
            logged = ai_ops.record_ai_call_from_message("gemini-3.8-flash", FakeMsg(), latency_ms=420.5)
            assert logged is not None
            # 100k * 0.75/1M + 20k * 3.75/1M = 0.075 + 0.075 = 0.15 USD
            assert logged["cost_usd"] == pytest.approx(0.15, abs=1e-5)
            assert logged["operation"] == "deep_analysis"
            assert logged["ticker"] == "RELIANCE.NS"

        s1 = client.get("/api/settings/ai-ops", headers=headers).json()
        assert s1["budget"]["spent_usd"] == pytest.approx(0.15, abs=1e-4)
        assert s1["budget"]["remaining_usd"] == pytest.approx(29.85, abs=1e-4)
        assert s1["by_model"][0]["model"] == "gemini-3.8-flash"
        assert s1["recent_calls"][0]["cost_usd"] == pytest.approx(0.15, abs=1e-5)

        # Lower budget cap to $0.10 to verify hard-stop BudgetExceededError enforcement
        upd = client.put(
            "/api/settings/ai-ops/budget",
            json={"budget_limit_usd": 0.10, "hard_stop_on_limit": True},
            headers=headers,
        )
        assert upd.status_code == 200
        assert upd.json()["budget"]["status"] == "exhausted"

        with pytest.raises(ai_ops.BudgetExceededError):
            ai_ops.check_budget_available("gemini-3.8-flash")

        # Reset restores clean $30 budget limit
        rst = client.delete("/api/settings/ai-ops/reset?new_limit_usd=30", headers=headers)
        assert rst.status_code == 200
        assert rst.json()["budget"]["limit_usd"] == 30.0
        assert rst.json()["budget"]["remaining_usd"] == 30.0


def test_df_to_json_vectorized_equivalence():
    import json as _json
    import numpy as np
    import pandas as pd
    from backend.market_cache import _df_to_json

    def _legacy_df_to_json(df: pd.DataFrame) -> str:
        rows = []
        for idx, row in df.iterrows():
            ts = idx.isoformat() if hasattr(idx, "isoformat") else str(idx)
            rows.append([
                ts,
                None if pd.isna(row.get("Open")) else float(row["Open"]),
                None if pd.isna(row.get("High")) else float(row["High"]),
                None if pd.isna(row.get("Low")) else float(row["Low"]),
                None if pd.isna(row.get("Close")) else float(row["Close"]),
                0.0 if pd.isna(row.get("Volume")) else float(row["Volume"]),
            ])
        return _json.dumps(rows, separators=(",", ":"))

    idx = pd.date_range("2026-01-05 09:15", periods=5, freq="1h", tz="Asia/Kolkata")
    df = pd.DataFrame(
        {
            "Open": [100.0, np.nan, 102.5, 103, None],
            "High": [105.0, 106.0, np.nan, 104.0, 107.25],
            "Low": [99.5, 100.1, 101.0, np.nan, 102.0],
            "Close": [104.2, 101.5, 102.0, 103.5, np.nan],
            "Volume": [12345, np.nan, 0, 5000.0, None],
        },
        index=idx,
    )
    assert _df_to_json(df) == _legacy_df_to_json(df)

    # Also verify missing columns (e.g. missing Volume & High) and empty frame
    df_partial = df[["Open", "Close"]].copy()
    assert _df_to_json(df_partial) == _legacy_df_to_json(df_partial)
    assert _df_to_json(df.iloc[0:0]) == _legacy_df_to_json(df.iloc[0:0])


def test_large_universe_cache_and_400_dhan_quote_batching():
    from types import SimpleNamespace
    import pandas as pd
    from backend.market_cache import MAX_CACHE_ENTRIES, normalize_yf_symbol, overlay_dhan_live_quotes
    from backend.sector_catalog import NSE_CSV_SECTORS, TICKER_ALIASES

    assert MAX_CACHE_ENTRIES >= 3072
    assert TICKER_ALIASES.get("SUDEEPHRM") == "SUDEEPPHRM"
    assert "SUDEEPPHRM" in NSE_CSV_SECTORS["sector_pharma"]["symbols"]
    assert "SUDEEPHRM" not in NSE_CSV_SECTORS["sector_pharma"]["symbols"]
    assert normalize_yf_symbol("SUDEEPHRM") == "SUDEEPPHRM.NS"

    idx = pd.date_range("2026-12-09", periods=2, freq="B")
    frames = {
        f"STK{i:03d}.NS": pd.DataFrame(
            {"Open": [100.0, 100.0], "High": [102.0, 102.0], "Low": [99.0, 99.0], "Close": [100.0, 100.0], "Volume": [1000.0, 1000.0]},
            index=idx,
        )
        for i in range(150)
    }

    batch_sizes = []

    class FakeDhan:
        def _resolve(self, sym):
            num = sym.split(".")[0].replace("STK", "")
            return SimpleNamespace(exchange_segment="NSE_EQ", security_id=str(1000 + int(num)))

        def get_quote(self, syms):
            batch_sizes.append(len(syms))
            nse_eq = {
                str(1000 + int(s.split(".")[0].replace("STK", ""))): {
                    "last_price": 103.5,
                    "last_trade_time": "11/12/2026 15:59:56",
                    "ohlc": {"open": 100.5, "high": 104.0, "low": 100.0, "close": 103.5},
                    "volume": 5000,
                }
                for s in syms
            }
            return {"data": {"NSE_EQ": nse_eq}}

    with (
        patch("backend.brokers.dhan.dhan_ready", return_value=True),
        patch("backend.brokers.dhan.get_dhan_client", return_value=FakeDhan()),
    ):
        updated = overlay_dhan_live_quotes(frames)

    assert len(updated) == 150
    assert batch_sizes == [150]


def test_swing_movers_endpoint(isolated_home, monkeypatch):
    import numpy as np
    import pandas as pd
    from backend.market_cache import _store_cached, expected_latest_trading_day
    import time
    from tests._support import csrf_headers, fresh_test_client, login

    monkeypatch.delenv("TRADINGAGENTS_AUTH_PASSWORD", raising=False)
    monkeypatch.delenv("TRADINGAGENTS_LOCAL_AUTH_SECRET", raising=False)
    monkeypatch.setenv("TRADINGAGENTS_ENV", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_MODE", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_SECRET", "test-auth-secret-not-for-production")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_USERNAME", "test-user")

    idx = pd.bdate_range(end=expected_latest_trading_day(), periods=100)
    wild_close = 100.0 + np.cumsum(np.where(np.arange(100) % 2 == 0, 4.5, -4.0))
    wild_df = pd.DataFrame(
        {
            "Open": wild_close * 0.99,
            "High": wild_close * 1.04,
            "Low": wild_close * 0.96,
            "Close": wild_close,
            "Volume": np.full(100, 1_500_000.0),
        },
        index=idx,
    )
    calm_close = 400.0 + np.linspace(0, 5, 100)
    calm_df = pd.DataFrame(
        {
            "Open": calm_close * 0.999,
            "High": calm_close * 1.004,
            "Low": calm_close * 0.996,
            "Close": calm_close,
            "Volume": np.full(100, 2_000_000.0),
        },
        index=idx,
    )
    now_m = time.monotonic()
    _store_cached(("STLTECH.NS", "1y", "1d"), now_m, wild_df, source="test")
    _store_cached(("ITC.NS", "1y", "1d"), now_m, calm_df, source="test")

    with fresh_test_client() as client:
        login(client)
        headers = csrf_headers(client)

        with patch(
            "backend.universe_store.resolve_universe_tickers",
            return_value=["STLTECH", "ITC"],
        ), patch(
            "backend.universe_store.canonicalize_universe_slug",
            return_value="all_csv_sectors",
        ):
            res = client.get("/api/universes/swing-movers?universe=all_csv_sectors&limit=10", headers=headers)
            assert res.status_code == 200
            payload = res.json()
            assert payload["total_universe_analyzed"] == 2
            assert payload["items"][0]["symbol"] == "STLTECH"
            assert payload["items"][0]["med_range_pct"] > payload["items"][1]["med_range_pct"]
            assert payload["items"][0]["pct_days_2pct"] > 50.0
            assert "STLTECH" in payload["csv_presets"]["top_50_csv"]


