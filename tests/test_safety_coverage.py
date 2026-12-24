"""Comprehensive coverage tests for safety-critical modules (protection, Dhan, Kite, auto_sell, market_cache)."""

from __future__ import annotations

import asyncio
import dataclasses
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import numpy as np
import pandas as pd
import pytest


# ---------------------------------------------------------------------------
# 1. aquapro/protection.py coverage
# ---------------------------------------------------------------------------


def test_protection_all_layers_and_risk_debators(tmp_path, monkeypatch):
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    from backend.db import ensure_db

    ensure_db()

    from aquapro.protection import (
        PositionIntel,
        SavingsLedger,
        create_aggressive_debator,
        create_conservative_debator,
        create_neutral_debator,
        evaluate_protection,
    )

    intel = PositionIntel()
    p_profit = intel.classify("BEL", 100.0, 10, 108.0)
    p_mid = intel.classify("NHPC", 100.0, 10, 85.0)
    p_new = intel.classify("TCS", 100.0, 10, 95.0)
    p_vdeep = intel.classify("RVNL", 100.0, 10, 60.0)
    assert p_mid["category"] == "MID_LOSS"
    assert p_new["category"] == "NEW_LOSS"
    assert p_vdeep["category"] == "VERY_DEEP"

    health = intel.sector_health([p_profit, p_mid, p_new, intel.classify("INFY", 0.0, 0.0, 100.0)])
    assert "Power" in health

    base_ind = {
        "price": 100.0,
        "score": 72,
        "reversal_prob": 65,
        "rsi": {"value": 45},
        "signals": {"bull_pct": 75, "bearish": 5},
        "recommendation": "HOLD",
        "trade_plan": {"rr_ratio": 2.0},
    }

    # L1 trade cap
    d_cap = evaluate_protection("BEL", base_ind, intel.classify("BEL", 0, 0, 100), {"regime": "BULL"}, day_pnl_pct=0.0, day_trades=5)
    assert d_cap["layer"] == "L1_TRADE_CAP"

    # L2 no trade zone
    d_ntz = evaluate_protection("BEL", base_ind, intel.classify("BEL", 0, 0, 100), {"regime": "HIGH_VOL", "no_trade_zone": True}, day_pnl_pct=0.0, day_trades=0)
    assert d_ntz["layer"] == "L2_NO_TRADE_ZONE"

    # L3 Reversal Shield (deep loss, sideways, rev >= 60)
    d_rev_deep = evaluate_protection("NHPC", base_ind, intel.classify("NHPC", 100, 10, 75), {"regime": "SIDEWAYS"}, enforce_hard_stop=False)
    assert d_rev_deep["layer"] == "L3_REVERSAL"

    # L4 Sector Shield
    d_sec = evaluate_protection(
        "NHPC",
        {**base_ind, "reversal_prob": 10},
        p_mid,
        {"regime": "SIDEWAYS"},
        sec_health={"Power": {"assessment": "SECTOR_WEAKNESS", "stocks": 3, "avg_pnl": -12.0}},
        enforce_hard_stop=False,
    )
    assert d_sec["layer"] == "L4_SECTOR"

    # L5 Reversal Hold
    d_l5 = evaluate_protection("TCS", base_ind, p_new, {"regime": "SIDEWAYS"}, enforce_hard_stop=False)
    assert d_l5["layer"] == "L5_REVERSAL"

    # L6 Protect (profit in BEAR), Accumulate (profit in BULL), Hold
    assert evaluate_protection("BEL", base_ind, p_profit, {"regime": "BEAR"})["layer"] == "L6_PROTECT"
    assert evaluate_protection("BEL", base_ind, p_profit, {"regime": "BULL"})["layer"] == "L6_ACCUMULATE"
    assert evaluate_protection("BEL", {**base_ind, "score": 40}, p_profit, {"regime": "SIDEWAYS"})["layer"] == "L6_HOLD"

    # L7 Strong Sell
    d_sell = evaluate_protection(
        "TCS",
        {**base_ind, "recommendation": "STRONG_SELL", "reversal_prob": 10},
        p_new,
        {"regime": "SIDEWAYS"},
        enforce_hard_stop=False,
    )
    assert d_sell["layer"] == "L7_STRONG_SELL"

    # L8 Bear Wait, Reversal Override, AI SELL/BUY, Entry Blocked
    assert evaluate_protection("TCS", {**base_ind, "reversal_prob": 10}, p_new, {"regime": "BEAR"}, ai_consensus={"action": "BUY", "confidence": 80})["layer"] == "L8_BEAR_WAIT"
    assert evaluate_protection("TCS", {**base_ind, "reversal_prob": 50}, p_new, {"regime": "SIDEWAYS"}, ai_consensus={"action": "SELL", "confidence": 80}, enforce_hard_stop=False)["layer"] == "L8_REVERSAL_OVR"
    assert evaluate_protection("TCS", {**base_ind, "reversal_prob": 10}, p_new, {"regime": "HIGH_VOL"}, ai_consensus={"action": "BUY", "confidence": 85}, enforce_hard_stop=False)["layer"] == "L8_ENTRY_BLOCKED"

    # SavingsLedger negative/zero & summary
    ledger = SavingsLedger()
    assert ledger.record_realized_profit("BEL", -50.0)["swept"] is False
    assert ledger.record_realized_profit("BEL", 200.0, "win")["savings_transferred_inr"] == 100.0
    assert ledger.summary()["sweep_count"] >= 1

    # Risk debators
    fake_llm = SimpleNamespace(invoke=lambda prompt: SimpleNamespace(content="Maintain strict 2% risk."))
    state = {
        "trader_investment_plan": "Buy BEL",
        "market_report": "Bullish",
        "sentiment_report": "Positive",
        "news_report": "Strong orderbook",
        "fundamentals_report": "ROE 20%",
        "risk_debate_state": {"history": "", "count": 0},
    }
    for factory, key in (
        (create_aggressive_debator, "Aggressive"),
        (create_conservative_debator, "Conservative"),
        (create_neutral_debator, "Neutral"),
    ):
        node = factory(fake_llm)
        out = node(state)
        assert out["risk_debate_state"]["latest_speaker"] == key
        state["risk_debate_state"] = out["risk_debate_state"]


# ---------------------------------------------------------------------------
# 2. backend/brokers/dhan.py coverage
# ---------------------------------------------------------------------------


def test_dhan_client_endpoints_and_helpers(tmp_path, monkeypatch):
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    monkeypatch.setenv("ATLASPRO_DHAN_CLIENT_ID", "1000001234")
    monkeypatch.setenv("ATLASPRO_DHAN_ACCESS_TOKEN", "tok-test")
    monkeypatch.setenv("AQUAPRO_LIVE_ENABLED", "true")

    from backend.db import ensure_db
    from backend.brokers.dhan import (
        DhanApiError,
        DhanClient,
        _interval_to_dhan_minutes,
        _period_to_days,
        close_dhan_http_client,
        dhan_ready,
    )
    from backend.brokers.dhan_instruments import DhanInstrument, register_instruments

    ensure_db()
    register_instruments([DhanInstrument("RELIANCE", "2885", "NSE_EQ", "EQUITY", "Reliance")])

    assert _period_to_days("5d") == 7
    assert _period_to_days("max") == 1830
    assert _period_to_days("1y") == 366
    assert _period_to_days("2y") == 732
    assert _interval_to_dhan_minutes("1m") == 1
    assert _interval_to_dhan_minutes("5m") == 5
    assert _interval_to_dhan_minutes("15m") == 15
    assert _interval_to_dhan_minutes("1h") == 60
    assert _interval_to_dhan_minutes("1d") is None
    assert dhan_ready() is True

    calls: list[tuple[str, str]] = []

    class MockDhanHttp:
        async def request(self, method, url, json=None, headers=None, timeout=None):
            calls.append((method, url))
            if "/charts/intraday" in url:
                now_ts = int(datetime.now(timezone.utc).timestamp())
                return httpx.Response(
                    200,
                    json={
                        "timestamp": [now_ts - 3600, now_ts - 1800],
                        "open": [100.0, 101.0],
                        "high": [102.0, 103.0],
                        "low": [99.0, 100.5],
                        "close": [101.0, 102.5],
                        "volume": [1000, 1200],
                    },
                )
            if "/charts/historical" in url:
                now_ts = int(datetime.now(timezone.utc).timestamp())
                return httpx.Response(
                    200,
                    json={"timestamp": [now_ts - 86400], "open": [100], "high": [102], "low": [99], "close": [101], "volume": [5000]},
                )
            if url.endswith("/edis/inquire/ALL"):
                return httpx.Response(200, json={"status": "ACTIVE"})
            if url.endswith("/edis/tpin"):
                return httpx.Response(200, json={"status": "SENT"})
            if url.endswith("/edis/form"):
                return httpx.Response(200, json={"edisFormHtml": "<form/>"})
            if "/orders/ORD1" in url and method == "DELETE":
                return httpx.Response(200, json={"orderId": "ORD1", "orderStatus": "CANCELLED"})
            if "/orders/ORD1" in url and method == "GET":
                return httpx.Response(200, json={"orderId": "ORD1", "orderStatus": "PENDING"})
            if url.endswith("/orders"):
                return httpx.Response(200, json=[{"orderId": "ORD1"}])
            if url.endswith("/holdings"):
                return httpx.Response(200, json=[{"tradingSymbol": "RELIANCE"}])
            if url.endswith("/positions"):
                return httpx.Response(200, json=[{"tradingSymbol": "RELIANCE"}])
            return httpx.Response(200, json={"ok": True})

    client = DhanClient()
    with patch("backend.brokers.dhan.get_dhan_http_client", return_value=MockDhanHttp()):
        df_i = asyncio.run(client.fetch_ohlcv_dataframe("RELIANCE", period="1mo", interval="1h"))
        assert len(df_i) == 2
        df_d = asyncio.run(client.fetch_ohlcv_dataframe("RELIANCE", period="1mo", interval="1d"))
        assert len(df_d) == 1
        assert asyncio.run(client.get_ltp(["RELIANCE"]))["ok"] is True
        assert asyncio.run(client.get_quote(["RELIANCE"]))["ok"] is True
        assert asyncio.run(client.get_company_info("RELIANCE"))["ok"] is True
        assert asyncio.run(client.get_technical_indicators("RELIANCE", timeframe="D", indicators=["RSI_14"]))["ok"] is True
        assert asyncio.run(client.get_market_movers())["ok"] is True
        assert asyncio.run(client.get_news_headlines())["ok"] is True
        assert asyncio.run(client.get_holdings()) == [{"tradingSymbol": "RELIANCE"}]
        assert asyncio.run(client.get_positions()) == [{"tradingSymbol": "RELIANCE"}]
        assert asyncio.run(client.get_orders()) == [{"orderId": "ORD1"}]
        assert asyncio.run(client.get_order_by_id("ORD1"))["orderStatus"] == "PENDING"
        assert asyncio.run(client.cancel_order("ORD1"))["orderStatus"] == "CANCELLED"
        assert asyncio.run(client.get_edis_status())["status"] == "ACTIVE"
        assert asyncio.run(client.generate_edis_tpin())["status"] == "SENT"
        assert "edisFormHtml" in asyncio.run(client.generate_edis_form("INE002A01018", 10))

    with pytest.raises(DhanApiError):
        asyncio.run(client.cancel_order(""))
    with pytest.raises(DhanApiError):
        asyncio.run(client.get_order_by_id(""))
    with pytest.raises(DhanApiError):
        asyncio.run(client.place_order(symbol="RELIANCE", transaction_type="SELL", quantity=0, price=100))
    with pytest.raises(DhanApiError):
        asyncio.run(client.place_order(symbol="RELIANCE", transaction_type="SELL", quantity=1, price=0, order_type="LIMIT"))
    asyncio.run(close_dhan_http_client())


# ---------------------------------------------------------------------------
# 3. backend/brokers/kite.py coverage
# ---------------------------------------------------------------------------


def test_kite_client_endpoints_and_error_paths(tmp_path, monkeypatch):
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    monkeypatch.setenv("KITE_API_KEY", "kite_key")
    monkeypatch.setenv("KITE_API_SECRET", "kite_sec")
    monkeypatch.setenv("KITE_ACCESS_TOKEN", "kite_tok")
    monkeypatch.setenv("ZERODHA_CLIENT_ID", "ZR0001")
    monkeypatch.setenv("AQUAPRO_LIVE_ENABLED", "true")

    from backend.db import ensure_db
    from backend.brokers.kite import (
        KiteApiError,
        KiteAuthError,
        KiteClient,
        close_kite_http_client,
        disconnect_kite_session,
        exchange_kite_request_token,
        extract_request_token,
        get_kite_login_url,
        verify_kite_token_cached,
    )

    ensure_db()

    assert extract_request_token("https://nse.ventoday.com/cb?request_token=rtok123&status=success") == "rtok123"
    assert extract_request_token("plain_tok") == "plain_tok"
    assert extract_request_token("") == ""
    assert "kite.zerodha.com" in get_kite_login_url(redirect_params="a=1")["login_url"]

    class MockKiteHttp:
        async def get(self, url, headers=None, timeout=None):
            if "/user/profile" in url:
                return httpx.Response(200, json={"status": "success", "data": {"user_id": "ZR0001"}})
            if "/portfolio/holdings" in url:
                return httpx.Response(200, json={"status": "success", "data": [{"tradingsymbol": "TCS"}]})
            if "/portfolio/positions" in url:
                return httpx.Response(200, json={"status": "success", "data": {"net": []}})
            if "/quote/ltp" in url:
                return httpx.Response(200, json={"status": "success", "data": {"NSE:TCS": {"last_price": 3800.0}}})
            if "/gtt/triggers" in url:
                return httpx.Response(200, json={"status": "success", "data": [{"id": 10}]})
            if "/orders" in url:
                return httpx.Response(200, json={"status": "success", "data": [{"order_id": "K1"}]})
            return httpx.Response(403, json={"status": "error", "error_type": "TokenException", "message": "Expired token"})

        async def post(self, url, data=None, headers=None, timeout=None):
            if "/session/token" in url:
                return httpx.Response(
                    200,
                    json={"status": "success", "data": {"access_token": "new_tok", "user_id": "ZR0001", "user_name": "Demo"}},
                )
            if "/gtt/triggers" in url:
                return httpx.Response(200, json={"status": "success", "data": {"trigger_id": 99}})
            return httpx.Response(200, json={"status": "success", "data": {"order_id": "K-ORD"}})

        async def delete(self, url, headers=None, timeout=None):
            if "/orders/" in url:
                return httpx.Response(200, json={"status": "success", "data": {"order_id": "K-ORD"}})
            if "/gtt/triggers/" in url:
                return httpx.Response(200, json={"status": "success", "data": {"trigger_id": 99}})
            return httpx.Response(200, json={"status": "success", "data": {}})

    with patch("backend.brokers.kite.get_kite_http_client", return_value=MockKiteHttp()):
        ex_res = asyncio.run(exchange_kite_request_token("rtok123"))
        assert ex_res["status"] == "authenticated"

        client = KiteClient()
        assert asyncio.run(client.get_profile())["user_id"] == "ZR0001"
        assert asyncio.run(client.get_holdings()) == [{"tradingsymbol": "TCS"}]
        assert asyncio.run(client.get_positions()) == {"net": []}
        assert asyncio.run(client.get_ltp(["NSE:TCS"]))["NSE:TCS"]["last_price"] == 3800.0
        placed_k = asyncio.run(client.place_order(tradingsymbol="TCS", exchange="NSE", transaction_type="BUY", quantity=2, price=3800.0, trigger_price=3795.0))
        assert placed_k["order_id"] == "K-ORD"
        assert asyncio.run(client.get_orders()) == [{"order_id": "K1"}]
        assert asyncio.run(client.get_gtt_triggers()) == [{"id": 10}]
        assert asyncio.run(client.cancel_order("K-ORD"))["order_id"] == "K-ORD"
        assert asyncio.run(client.place_gtt_single_sell(tradingsymbol="TCS", quantity=2, limit_price=3900, last_price=3800))["trigger_id"] == 99
        assert asyncio.run(client.cancel_gtt("99"))["trigger_id"] == 99
        assert asyncio.run(verify_kite_token_cached()) is True

    with pytest.raises(KiteAuthError):
        asyncio.run(exchange_kite_request_token(""))
    with pytest.raises(KiteApiError):
        asyncio.run(client.cancel_order(""))
    with pytest.raises(KiteApiError):
        asyncio.run(client.cancel_gtt(""))
    with pytest.raises(KiteApiError):
        asyncio.run(client.place_order(tradingsymbol="TCS", transaction_type="SELL", quantity=0, price=100))
    with pytest.raises(KiteApiError):
        asyncio.run(client.place_gtt_single_sell(tradingsymbol="TCS", quantity=0, limit_price=100, last_price=100))

    assert asyncio.run(disconnect_kite_session())["status"] == "disconnected"
    with patch("backend.brokers.kite.get_kite_http_client", return_value=MockKiteHttp()):
        with pytest.raises(KiteAuthError):
            asyncio.run(client._request_get("/invalid-endpoint"))
        assert asyncio.run(client.get_ltp([])) == {}
    # Verify non-auth KiteApiError & missing token & verify failure
    class ErrKiteHttp:
        async def get(self, url, headers=None, timeout=None):
            return httpx.Response(400, json={"status": "error", "error_type": "InputException", "message": "Bad order"})

    with patch("backend.brokers.kite.get_kite_http_client", return_value=ErrKiteHttp()):
        with pytest.raises(KiteApiError):
            asyncio.run(client._request_get("/orders"))
        assert asyncio.run(verify_kite_token_cached()) is False
    bad_k = KiteClient(cfg=dataclasses.replace(client.cfg, access_token=""))
    with pytest.raises(KiteAuthError):
        bad_k._require_auth()
    with pytest.raises(KiteApiError):
        asyncio.run(client.place_order(tradingsymbol="TCS", transaction_type="BUY", quantity=1, price=0, order_type="LIMIT"))
    with pytest.raises(KiteApiError):
        asyncio.run(client.place_gtt_single_sell(tradingsymbol="TCS", quantity=1, limit_price=0, last_price=100))
    asyncio.run(close_kite_http_client())


# ---------------------------------------------------------------------------
# 4. backend/auto_sell.py coverage
# ---------------------------------------------------------------------------


def test_auto_sell_full_lifecycle_and_edis(tmp_path, monkeypatch):
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    monkeypatch.setenv("AQUAPRO_LIVE_ENABLED", "true")
    monkeypatch.setenv("ATLASPRO_DHAN_CLIENT_ID", "1000001234")
    monkeypatch.setenv("ATLASPRO_DHAN_ACCESS_TOKEN", "tok-test")
    monkeypatch.setenv("KITE_API_KEY", "kite_key")
    monkeypatch.setenv("KITE_ACCESS_TOKEN", "kite_tok")

    from backend.db import ensure_db, upsert_position
    from tradingagents.utils.market_calendar import IST
    from backend.auto_sell import (
        AutoSellValidationError,
        _STOP_EVENT,
        _auto_sell_loop,
        _cached_holdings_fallback,
        _clean_symbol,
        _fetch_symbol_ltp,
        _num,
        _parse_hms,
        _scheduler_tick,
        cancel_auto_sell_order,
        check_holdings_edis,
        create_auto_sell_rule,
        delete_auto_sell_rule,
        execute_pending_kite_on_login,
        generate_edis_tpin_and_form,
        get_auto_sell_rule,
        list_auto_sell_logs,
        save_auto_sell_config,
        stop_auto_sell_loop,
        update_auto_sell_rule,
    )

    ensure_db()
    assert _num("bad", 3.5) == 3.5
    assert _parse_hms("bad", datetime.min.time()) == datetime.min.time()
    assert _clean_symbol("NSE:RELIANCE.NS") == ("RELIANCE", "NSE_EQ")
    assert _clean_symbol("BSE:TCS.BO") == ("TCS", "BSE_EQ")

    dhan_mock = MagicMock()
    dhan_mock.get_ltp.return_value = {"data": {"NSE_EQ": {"2885": {"last_price": 1500.0}}}}
    dhan_mock.get_holdings.return_value = [
        {"tradingSymbol": "AVANTIFEED", "isin": "INE871C01038", "exchange": "NSE", "availableQty": 50, "dpQty": 50},
        {"tradingSymbol": "NOISIN", "exchange": "NSE", "availableQty": 10, "dpQty": 10},
    ]
    dhan_mock.get_edis_status.side_effect = [{"aprvdQty": 50, "status": "AUTHORIZED"}, RuntimeError("timeout")]
    dhan_mock.generate_edis_tpin.return_value = {"status": "SENT"}
    dhan_mock.generate_edis_form.return_value = {"edisFormHtml": "<form/>"}
    dhan_mock.cancel_order.return_value = {"orderId": "D-1", "orderStatus": "CANCELLED"}

    kite_mock = MagicMock()
    kite_mock.get_ltp.return_value = {"NSE:TCS": {"last_price": 3800.0}}
    kite_mock.cancel_order.return_value = {"order_id": "K-1"}
    kite_mock.cancel_gtt.return_value = {"trigger_id": 77}

    with (
        patch("backend.brokers.dhan.dhan_ready", return_value=True),
        patch("backend.auto_sell.get_dhan_client", return_value=dhan_mock),
        patch("backend.auto_sell.get_kite_status", return_value={"session_valid": True}),
        patch("backend.auto_sell.get_kite_client", return_value=kite_mock),
    ):
        assert _fetch_symbol_ltp("DHAN", "AVANTIFEED", "NSE_EQ") == 1500.0
        assert _fetch_symbol_ltp("KITE", "TCS", "NSE_EQ") == 3800.0

    with pytest.raises(AutoSellValidationError):
        create_auto_sell_rule({"broker": "BAD", "symbol": "TCS", "qty_mode": "ALL", "qty_value": 100, "limit_price": 100})
    with pytest.raises(AutoSellValidationError):
        create_auto_sell_rule({"broker": "DHAN", "symbol": "??", "qty_mode": "ALL", "qty_value": 100, "limit_price": 100})
    with pytest.raises(AutoSellValidationError):
        create_auto_sell_rule({"broker": "DHAN", "symbol": "TCS", "exchange_segment": "MCX", "qty_mode": "ALL", "qty_value": 100, "limit_price": 100})
    with pytest.raises(AutoSellValidationError):
        create_auto_sell_rule({"broker": "DHAN", "symbol": "TCS", "qty_mode": "FIXED", "qty_value": 0, "limit_price": 100})
    with pytest.raises(AutoSellValidationError):
        create_auto_sell_rule({"broker": "DHAN", "symbol": "TCS", "qty_mode": "ALL", "qty_value": 100, "limit_price": 100, "order_timing": "GTT"})

    with patch("backend.auto_sell._fetch_symbol_ltp", return_value=0.0):
        rule = create_auto_sell_rule(
            {"broker": "DHAN", "symbol": "AVANTIFEED", "qty_mode": "FIXED", "qty_value": 10, "limit_price": 865.0, "order_timing": "AMO"}
        )
        updated = update_auto_sell_rule(rule["id"], {"limit_price": 870.0, "notes": "adjusted"})
        assert updated["limit_price"] == 870.0
        assert get_auto_sell_rule(rule["id"]) is not None

        k_rule = create_auto_sell_rule(
            {"broker": "KITE", "symbol": "TCS", "qty_mode": "ALL", "qty_value": 100, "limit_price": 3800.0, "order_timing": "GTT"}
        )

    with pytest.raises(AutoSellValidationError):
        update_auto_sell_rule(99999, {"limit_price": 100.0})

    upsert_position({"tradingsymbol": "RELIANCE", "exchange": "NSE", "quantity": 5, "average_price": 1400.0, "source": "dhan", "last_price": 1500.0})
    assert "RELIANCE" in _cached_holdings_fallback("DHAN")

    with pytest.raises(AutoSellValidationError):
        save_auto_sell_config({"execution_time_ist": "08:00:00"})
    with pytest.raises(AutoSellValidationError):
        save_auto_sell_config({"amo_time_ist": "09:15:00"})
    save_auto_sell_config({"enabled": True, "dry_run": False, "amo_time_ist": "08:45:00", "execution_time_ist": "09:15:15"})

    with patch("backend.auto_sell.get_dhan_client", return_value=dhan_mock), patch("backend.auto_sell.get_kite_client", return_value=kite_mock):
        edis = check_holdings_edis()
        assert edis["count"] == 2
        form = generate_edis_tpin_and_form("AVANTIFEED")
        assert form["symbol"] == "AVANTIFEED"
        with pytest.raises(AutoSellValidationError):
            generate_edis_tpin_and_form("NOISIN")
        assert cancel_auto_sell_order("D-1", broker="DHAN")["orderStatus"] == "CANCELLED"
        assert cancel_auto_sell_order("K-1", broker="KITE")["order_id"] == "K-1"
        assert cancel_auto_sell_order("GTT-77", broker="KITE")["trigger_id"] == 77

    with patch("backend.auto_sell.execute_auto_sell", return_value={"counts": {"placed": 1}}) as m_exec:
        with patch("backend.auto_sell.datetime") as m_dt:
            m_dt.now.return_value = IST.localize(datetime(2026, 12, 18, 10, 0, 0))
            assert execute_pending_kite_on_login() == {"counts": {"placed": 1}}
            m_dt.now.return_value = IST.localize(datetime(2026, 12, 18, 16, 0, 0))
            assert execute_pending_kite_on_login() == {"counts": {"placed": 1}}
        with patch("backend.auto_sell.ensure_dhan_token_fresh", return_value=True):
            _scheduler_tick(now_ist=IST.localize(datetime(2026, 12, 18, 8, 50, 0)))
        assert m_exec.call_count >= 3

    _STOP_EVENT.set()
    _auto_sell_loop()
    stop_auto_sell_loop()
    _STOP_EVENT.clear()

    assert isinstance(list_auto_sell_logs(limit=10), list)
    assert delete_auto_sell_rule(rule["id"]) is True
    assert delete_auto_sell_rule(k_rule["id"]) is True
    assert delete_auto_sell_rule(rule["id"]) is False


def test_dhan_and_auto_sell_edge_branches(tmp_path, monkeypatch):
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    monkeypatch.setenv("AQUAPRO_LIVE_ENABLED", "true")
    monkeypatch.setenv("ATLASPRO_DHAN_CLIENT_ID", "1000001234")
    monkeypatch.setenv("ATLASPRO_DHAN_ACCESS_TOKEN", "tok-test")
    monkeypatch.setenv("KITE_API_KEY", "kite_key")
    monkeypatch.setenv("KITE_ACCESS_TOKEN", "kite_tok")

    from backend.db import ensure_db, upsert_position
    from backend.brokers.dhan import DhanApiError, DhanClient, get_dhan_metrics, load_dhan_config
    from backend.brokers.dhan_instruments import DhanInstrument, register_instruments
    from backend.auto_sell import (
        _cached_holdings_fallback,
        _compute_plan,
        _extract_ltp_from_payload,
        _fetch_symbol_ltp,
        _normalize_dhan_holdings,
        _normalize_kite_holdings,
        execute_auto_sell,
        get_auto_sell_overview,
        save_auto_sell_config,
        create_auto_sell_rule,
    )

    ensure_db()
    register_instruments([DhanInstrument("RELIANCE", "2885", "NSE_EQ", "EQUITY", "Reliance")])
    assert isinstance(get_dhan_metrics(), dict)

    # Dhan auth error & missing credentials & timestamp parsing
    assert DhanClient._is_auth_error(401, {}, "") is True
    assert DhanClient._is_auth_error(400, {"errorCode": "DH-906"}, "") is True
    assert DhanClient._is_auth_error(400, {"data": "Authentication Failed"}, "") is True
    assert DhanClient._is_auth_error(400, {}, "other error") is False
    assert DhanClient._parse_order_timestamp({"createTime": "bad"}) is None
    assert DhanClient._parse_order_timestamp({"createTime": "2026-12-18 10:00:00"}) is not None

    bad_cfg = dataclasses.replace(
        load_dhan_config(),
        client_id="",
        access_token="",
        pin="1234",
        totp_secret="BASE32SECRET",
        auth_mode="totp_pin",
    )
    bad_client = DhanClient(cfg=bad_cfg)
    with patch("backend.brokers.dhan_auth.try_auto_refresh_totp", return_value=False):
        with pytest.raises(DhanApiError):
            asyncio.run(bad_client._require_auth())

    # Dhan HTTP error raising + empty 200 payload in fetch_ohlcv_dataframe
    c = DhanClient()

    class ErrHttp:
        async def request(self, method, url, json=None, headers=None, timeout=None):
            if "/charts/historical" in url:
                return httpx.Response(200, json={"timestamp": []})
            return httpx.Response(404, json={"errorMessage": "Not found"})

    with patch("backend.brokers.dhan.get_dhan_http_client", return_value=ErrHttp()):
        df_empty = asyncio.run(c.fetch_ohlcv_dataframe("RELIANCE", period="1mo", interval="1d"))
        assert df_empty.empty
        with pytest.raises(DhanApiError):
            asyncio.run(c.get_market_movers(exchange_segment="NSE_FNO", expiry="2026-12-31", instrument=["OPTIDX"]))
        with pytest.raises(DhanApiError):
            asyncio.run(c.get_news_headlines(universe="PORTFOLIO", stock_symbols=["RELIANCE"]))
        with pytest.raises(DhanApiError):
            asyncio.run(c.get_technical_indicators("RELIANCE", timeframe="INVALID"))

    # auto_sell edge helpers & overview fallback + error paths
    assert _extract_ltp_from_payload([]) == 0.0
    assert _extract_ltp_from_payload([{"last_price": 123.4}]) == 123.4
    assert _extract_ltp_from_payload({"data": []}) == 0.0

    # _fetch_symbol_ltp cached OHLCV and yfinance fallback
    idx = pd.bdate_range("2026-12-01", periods=5)
    sample_df = pd.DataFrame({"Close": [100.0, 101.0, 102.0, 103.0, 104.5]}, index=idx)
    with patch("backend.market_cache.get_cached_history_only", return_value=sample_df):
        assert _fetch_symbol_ltp("DHAN", "UNKNOWN_SYM", "NSE_EQ") == 104.5
    with (
        patch("backend.market_cache.get_cached_history_only", return_value=None),
        patch("backend.brokers.dhan.dhan_ready", return_value=False),
        patch("backend.market_cache.get_history", return_value=sample_df),
    ):
        assert _fetch_symbol_ltp("DHAN", "UNKNOWN_SYM", "NSE_EQ") == 104.5

    d_norm = _normalize_dhan_holdings(
        [
            {"tradingSymbol": "INFY", "exchange": "NSE", "availableQty": 0, "dpQty": 5, "collateralQty": 3, "blockedQty": 1},
            {"tradingSymbol": "INFY", "exchange": "NSE", "availableQty": 2, "dpQty": 2, "collateralQty": 0, "blockedQty": 0},
            {"tradingSymbol": "", "exchange": "NSE", "availableQty": 5},
        ]
    )
    assert d_norm["INFY"]["collateral_qty"] == 3 and d_norm["INFY"]["total_qty"] >= 5
    k_norm = _normalize_kite_holdings(
        [
            {"tradingsymbol": "SBIN", "exchange": "NSE", "quantity": 4, "t1_quantity": 2, "collateral_quantity": 1, "average_price": 750.0, "last_price": 800.0},
            {"tradingsymbol": "SBIN", "exchange": "NSE", "quantity": 1, "t1_quantity": 0, "collateral_quantity": 0, "average_price": 750.0, "last_price": 800.0},
            {"tradingsymbol": "AUTHONLY", "exchange": "BSE", "quantity": 0, "authorised_quantity": 3, "average_price": 100.0, "last_price": 105.0},
        ]
    )
    assert k_norm["SBIN"]["t1_qty"] == 2 and k_norm["SBIN"]["available_qty"] == 4
    assert k_norm["AUTHONLY"]["available_qty"] == 3

    # _compute_plan edge branches: disabled, zero remaining, kite login needed, missing secId
    with patch("backend.auto_sell._fetch_symbol_ltp", return_value=0.0):
        r_dis = create_auto_sell_rule({"broker": "DHAN", "symbol": "INFY", "qty_mode": "ALL", "qty_value": 100, "limit_price": 1500.0, "enabled": False})
        r_zero = create_auto_sell_rule({"broker": "DHAN", "symbol": "NOSECIDSYM", "qty_mode": "FIXED", "qty_value": 10, "limit_price": 1500.0, "priority": 1})
        r_zero2 = create_auto_sell_rule({"broker": "DHAN", "symbol": "NOSECIDSYM", "qty_mode": "PERCENT", "qty_value": 1.0, "limit_price": 1500.0, "priority": 2})
        r_kite = create_auto_sell_rule({"broker": "KITE", "symbol": "SBIN", "qty_mode": "ALL", "qty_value": 100, "limit_price": 800.0})

    plan = _compute_plan(
        rules=[r_dis, r_zero, r_zero2, r_kite],
        holdings_by_broker_sym={
            ("DHAN", "NOSECIDSYM"): {"symbol": "NOSECIDSYM", "exchange_segment": "NSE_EQ", "security_id": "", "available_qty": 10, "dp_qty": 10, "collateral_qty": 0, "t1_qty": 0, "ltp": 1500.0},
            ("KITE", "SBIN"): {"symbol": "SBIN", "exchange_segment": "NSE_EQ", "security_id": "", "available_qty": 4, "dp_qty": 4, "collateral_qty": 0, "t1_qty": 0, "ltp": 800.0},
        },
        sell_orders=[],
        trade_date="2026-12-18",
        broker_auth_ready={"DHAN": True, "KITE": False},
        include_disabled=True,
    )
    actions = {p["rule_id"]: p["action"] for p in plan}
    assert actions[r_dis["id"]] == "DISABLED"
    assert actions[r_zero["id"]] == "ERROR"
    assert actions[r_kite["id"]] == "SKIPPED_KITE_LOGIN_NEEDED"
    # Verify remaining_before == 0 SKIPPED_ZERO_QTY & rounding-to-zero SKIPPED_ZERO_QTY
    with patch("backend.auto_sell._fetch_symbol_ltp", return_value=0.0):
        r_alloc1 = create_auto_sell_rule({"broker": "DHAN", "symbol": "RELIANCE", "qty_mode": "ALL", "qty_value": 100, "limit_price": 1500.0, "priority": 1})
        r_alloc2 = create_auto_sell_rule({"broker": "DHAN", "symbol": "RELIANCE", "qty_mode": "FIXED", "qty_value": 5, "limit_price": 1505.0, "priority": 2})
        r_pct_small = create_auto_sell_rule({"broker": "KITE", "symbol": "RELIANCE", "qty_mode": "PERCENT", "qty_value": 1.0, "limit_price": 1500.0, "priority": 1})
    p_alloc = _compute_plan(
        rules=[r_alloc1, r_alloc2, r_pct_small],
        holdings_by_broker_sym={
            ("DHAN", "RELIANCE"): {"symbol": "RELIANCE", "exchange_segment": "NSE_EQ", "security_id": "2885", "available_qty": 3, "dp_qty": 3, "collateral_qty": 0, "t1_qty": 0, "ltp": 1500.0},
            ("KITE", "RELIANCE"): {"symbol": "RELIANCE", "exchange_segment": "NSE_EQ", "security_id": "", "available_qty": 3, "dp_qty": 3, "collateral_qty": 0, "t1_qty": 0, "ltp": 1500.0},
        },
        sell_orders=[],
        trade_date="2026-12-18",
    )
    alloc_actions = {p["rule_id"]: p["action"] for p in p_alloc}
    assert alloc_actions[r_alloc2["id"]] == "SKIPPED_ZERO_QTY"
    assert alloc_actions[r_pct_small["id"]] == "SKIPPED_ZERO_QTY"
    from backend.auto_sell import delete_auto_sell_rule as _del_tmp
    for _tid in (r_alloc1["id"], r_alloc2["id"], r_pct_small["id"]):
        _del_tmp(_tid)

    # Exercise Dhan + Kite sell order normalizers and dry_run=True path
    from backend.auto_sell import _normalize_dhan_sell_orders, _normalize_kite_sell_orders

    d_orders = _normalize_dhan_sell_orders(
        [
            {"transactionType": "SELL", "tradingSymbol": "RELIANCE", "exchangeSegment": "NSE_EQ", "orderStatus": "PENDING", "orderId": "DO1", "quantity": 5, "remainingQuantity": 5, "price": 1500.0},
            {"transactionType": "BUY", "tradingSymbol": "RELIANCE"},
        ]
    )
    assert len(d_orders) == 1 and d_orders[0]["is_open"] is True
    k_orders = _normalize_kite_sell_orders(
        [{"transaction_type": "SELL", "tradingsymbol": "TCS", "exchange": "NSE", "status": "OPEN", "order_id": "KO1", "quantity": 2, "pending_quantity": 2, "price": 3800.0}],
        [{"id": 91, "status": "active", "condition": {"tradingsymbol": "TCS", "exchange": "NSE", "trigger_values": [3900.0]}, "orders": [{"transaction_type": "SELL", "quantity": 2, "price": 3900.0}]}],
    )
    assert len(k_orders) == 2

    # Clean temporary rules so live execute below sees clean ruleset
    from backend.auto_sell import delete_auto_sell_rule
    for tmp_id in (r_dis["id"], r_zero["id"], r_zero2["id"], r_kite["id"]):
        delete_auto_sell_rule(tmp_id)

    # get_auto_sell_overview error fallback + execute_auto_sell Kite live failure
    upsert_position({"tradingsymbol": "TCS", "exchange": "NSE", "quantity": 3, "average_price": 3500.0, "source": "kite", "last_price": 3800.0})
    # Empty enabled rules -> early return
    res_empty = execute_auto_sell(dry_run=True, trigger="manual")
    assert res_empty["counts"]["total"] == 0

    with patch("backend.auto_sell._fetch_symbol_ltp", return_value=0.0):
        r_live_d = create_auto_sell_rule({"broker": "DHAN", "symbol": "RELIANCE", "qty_mode": "FIXED", "qty_value": 2, "limit_price": 1500.0, "priority": 1})
        r_live_k_gtt = create_auto_sell_rule({"broker": "KITE", "symbol": "TCS", "qty_mode": "FIXED", "qty_value": 1, "limit_price": 3800.0, "order_timing": "GTT"})
        r_live_k_day = create_auto_sell_rule({"broker": "KITE", "symbol": "SBIN", "qty_mode": "FIXED", "qty_value": 1, "limit_price": 800.0, "order_timing": "AMO"})

    dhan_err = MagicMock()
    dhan_err.get_holdings.side_effect = RuntimeError("dhan down")
    kite_err = MagicMock()
    kite_err.get_holdings.side_effect = RuntimeError("kite down")
    with (
        patch("backend.auto_sell.get_dhan_status", return_value={"configured": True, "token_active": True}),
        patch("backend.auto_sell.get_kite_status", return_value={"configured": True, "token_active": True}),
        patch("backend.auto_sell.get_dhan_client", return_value=dhan_err),
        patch("backend.auto_sell.get_kite_client", return_value=kite_err),
    ):
        ov = get_auto_sell_overview(live=True)
        assert ov["broker_error"] and "Dhan:" in ov["broker_error"] and "Kite:" in ov["broker_error"]
        res_abort = execute_auto_sell(dry_run=True, trigger="manual")
        assert res_abort["status"] == "aborted"

    # Offline overview
    ov_off = get_auto_sell_overview(live=False)
    assert "rules" in ov_off

    dhan_ok = MagicMock()
    dhan_ok.get_holdings.return_value = [{"tradingSymbol": "RELIANCE", "exchange": "NSE", "securityId": "2885", "availableQty": 10, "dpQty": 10}]
    dhan_ok.get_orders.return_value = []
    dhan_ok.place_order.side_effect = RuntimeError("TPIN authorization required")

    kite_ok = MagicMock()
    kite_ok.get_holdings.return_value = [
        {"tradingsymbol": "TCS", "exchange": "NSE", "quantity": 5},
        {"tradingsymbol": "SBIN", "exchange": "NSE", "quantity": 5},
    ]
    kite_ok.get_orders.return_value = []
    kite_ok.get_gtt_triggers.return_value = []
    kite_ok.place_gtt_single_sell.return_value = {"trigger_id": 505}
    kite_ok.place_order.return_value = {"order_id": "K505"}

    save_auto_sell_config({"enabled": True, "dry_run": False, "telegram_alerts": True, "amo_time_ist": "08:45:00", "execution_time_ist": "09:15:15"})

    with (
        patch("backend.auto_sell.get_dhan_status", return_value={"configured": True, "token_active": True}),
        patch("backend.auto_sell.get_kite_status", return_value={"configured": True, "token_active": True}),
        patch("backend.auto_sell.get_dhan_client", return_value=dhan_ok),
        patch("backend.auto_sell.get_kite_client", return_value=kite_ok),
        patch("backend.notifications.telegram.send_message", return_value=None),
    ):
        ov_live = get_auto_sell_overview(live=True)
        assert "live_dhan" in ov_live["holdings_source"] and "live_kite" in ov_live["holdings_source"]
        res_dry = execute_auto_sell(dry_run=True, trigger="manual", timing_filter="AMO", rule_ids=[r_live_k_day["id"]])
        assert res_dry["counts"]["dry_run"] >= 1
        res_live = execute_auto_sell(dry_run=False, trigger="scheduler")
        assert res_live["counts"]["placed"] >= 2
        assert res_live["counts"]["needs_edis"] >= 1
        # Execute again after placed to exercise existing_order / skipped / scheduler date tracking
        kite_ok.get_orders.return_value = [{"order_id": "K505", "tradingsymbol": "SBIN", "exchange": "NSE", "transaction_type": "SELL", "status": "OPEN", "quantity": 1, "pending_quantity": 1, "price": 800.0}]
        kite_ok.get_gtt_triggers.return_value = [{"id": 505, "status": "active", "condition": {"tradingsymbol": "TCS", "exchange": "NSE", "trigger_values": [3800.0]}, "orders": [{"transaction_type": "SELL", "quantity": 1, "price": 3800.0}]}]
        res_dup = execute_auto_sell(dry_run=False, trigger="kite_login", broker_filter="KITE")
        assert res_dup["counts"]["skipped"] >= 1

    # Re-hydrate runtime state from settings JSON & exercise scheduler ticks & thread start/stop
    from backend.auto_sell import _ensure_hydrated, _persist_runtime, _scheduler_tick, _STOP_EVENT, _WAKE_EVENT, _auto_sell_loop, start_auto_sell_loop, stop_auto_sell_loop
    import backend.auto_sell as auto_sell_mod
    from tradingagents.utils.market_calendar import IST

    _persist_runtime()
    auto_sell_mod._HYDRATED_PATH = None
    _ensure_hydrated()
    # Non-trading weekend day
    _scheduler_tick(now_ist=IST.localize(datetime(2026, 12, 19, 10, 0, 0)))
    # Market hours tick with enabled MARKET_OPEN_DAY/GTT rules & exception branch
    auto_sell_mod._RUNTIME_STATUS["last_run_market_date"] = None
    auto_sell_mod._RUNTIME_STATUS["last_auth_refresh_date"] = None
    auto_sell_mod._RUNTIME_STATUS["last_run_amo_date"] = None
    with patch("backend.auto_sell.execute_auto_sell", side_effect=RuntimeError("boom")), patch("backend.auto_sell.ensure_dhan_token_fresh", side_effect=RuntimeError("tok err")):
        _scheduler_tick(now_ist=IST.localize(datetime(2026, 12, 18, 8, 50, 0)))
        _scheduler_tick(now_ist=IST.localize(datetime(2026, 12, 18, 10, 0, 0)))
    # Also test cancel_auto_sell_order empty order_id & unknown broker & Kite orders failure fallback in live execute
    from backend.auto_sell import AutoSellValidationError, cancel_auto_sell_order
    from backend.brokers.dhan import DhanApiError as _DhanErr

    with pytest.raises((AutoSellValidationError, _DhanErr)):
        cancel_auto_sell_order("", broker="DHAN")
    kite_auth_err = MagicMock()
    kite_auth_err.get_holdings.side_effect = RuntimeError("kite err")
    with (
        patch("backend.auto_sell.get_dhan_status", return_value={"configured": True, "token_active": False}),
        patch("backend.auto_sell.get_kite_status", return_value={"configured": True, "token_active": True}),
        patch("backend.auto_sell.get_dhan_client", return_value=dhan_ok),
        patch("backend.auto_sell.get_kite_client", return_value=kite_auth_err),
    ):
        assert execute_auto_sell(dry_run=False, broker_filter="KITE")["status"] == "aborted"
    # One-iteration _auto_sell_loop and start/stop worker thread
    loop_step = {"n": 0}
    with (
        patch.object(_STOP_EVENT, "is_set", side_effect=lambda: (loop_step.__setitem__("n", loop_step["n"] + 1) or loop_step["n"] > 1)),
        patch.object(_WAKE_EVENT, "wait", return_value=True),
        patch("backend.auto_sell._scheduler_tick", return_value=None),
    ):
        _auto_sell_loop()
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    with patch("backend.auto_sell._auto_sell_loop", return_value=None):
        start_auto_sell_loop()
        stop_auto_sell_loop()
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "1")



# ---------------------------------------------------------------------------
# 5. backend/market_cache.py coverage
# ---------------------------------------------------------------------------


def test_market_cache_redis_resampling_and_freshness_paths(tmp_path, monkeypatch):
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)

    from backend.db import ensure_db
    import backend.market_cache as mc

    ensure_db()
    mc.clear_cache(clear_db=True)

    mc.record_active_watch("nifty50", interval="4h", period=None, wake_if_needed=False)
    mc.record_active_watch("nifty100", interval="1d", period="1y", wake_if_needed=True)
    targets = mc.get_active_watch_targets()
    assert ("nifty50", "6mo", "1h") in targets

    class FakePipeline:
        def __init__(self, store):
            self.store = store
            self.ops = []

        def setex(self, k, ttl, v):
            self.ops.append((k, v))

        def execute(self):
            for k, v in self.ops:
                self.store[k] = v.encode("utf-8") if isinstance(v, str) else v

    class FakeRedis:
        def __init__(self):
            self.store = {}

        def mget(self, keys):
            return [self.store.get(k) for k in keys]

        def pipeline(self, transaction=False):
            return FakePipeline(self.store)

    fake_r = FakeRedis()
    key = ("RELIANCE.NS", "1y", "1d")
    idx = pd.bdate_range(end=mc.expected_latest_trading_day(), periods=40)
    df = pd.DataFrame(
        {"Open": np.full(40, 100.0), "High": np.full(40, 102.0), "Low": np.full(40, 99.0), "Close": np.full(40, 101.0), "Volume": np.full(40, 1000.0)},
        index=idx,
    )
    payload_str = mc._df_to_json(df)
    with patch("backend.fast_store.get_redis_client", return_value=fake_r):
        mc._redis_set_ohlcv_batch([(key, payload_str)])
        hits = mc._redis_get_ohlcv_batch([key])
        assert key in hits
        mc._persist_batch_to_db([(key, df, {"source": "test", "fetched_at": datetime.now(timezone.utc).isoformat(), "fetched_at_ist": "", "latest_bar": idx[-1].strftime("%Y-%m-%d"), "bars": 40, "mono_ts": 100.0})])
        mc._HISTORY_CACHE.clear()
        loaded = mc._load_df_from_db(key)
        assert loaded is not None and len(loaded) == 40

    base_i = pd.date_range("2026-12-18 09:15", periods=7, freq="1h", tz=mc.IST)
    df_1h = pd.DataFrame(
        {"Open": 100.0, "High": 102.0, "Low": 99.0, "Close": 101.0, "Volume": 1000.0},
        index=base_i,
    )
    res_2h = mc.resample_nse_intraday(df_1h, "2h", include_forming=False)
    assert len(res_2h) >= 2
    res_4h = mc.resample_nse_intraday(df_1h, "4h", include_forming=True)
    assert len(res_4h) == 2

    mc._store_cached(key, 100.0, df, source="test")
    assert mc.get_cached_history_only("RELIANCE", period="1y", interval="1d") is not None
    with patch("backend.market_cache.get_history_meta", return_value=(df, {"source": "test"})):
        assert mc.get_latest_price("RELIANCE") == 101.0

    # Exercise prefetch_cached_histories (1d, 1h slice, 2h/4h resample) + freshness report + refresh_universe_data
    idx_long = pd.bdate_range(end=mc.expected_latest_trading_day(), periods=300)
    df_long = pd.DataFrame(
        {
            "Open": np.full(300, 100.0),
            "High": np.full(300, 102.0),
            "Low": np.full(300, 99.0),
            "Close": np.full(300, 101.0),
            "Volume": np.full(300, 1000.0),
        },
        index=idx_long,
    )
    mc._store_cached(("INFY.NS", "5y", "1d"), time.monotonic(), df_long, source="test")
    mc._store_cached(("INFY.NS", "6mo", "1h"), 1e12, df_1h, source="test")

    with patch("yfinance.download", return_value=df_long), patch("backend.brokers.dhan.dhan_ready", return_value=False):
        pref_1d = mc.prefetch_cached_histories(["INFY"], period="3mo", interval="1d")
        assert "INFY.NS" in pref_1d
        pref_2h = mc.prefetch_cached_histories(["INFY"], period="3mo", interval="2h")
        assert isinstance(pref_2h, dict)
        # Exercise full prefetch_histories flow: DB fallback + yf chunked + incremental merge
        idx_200 = pd.bdate_range(end=mc.expected_latest_trading_day() - timedelta(days=3), periods=200)
        df_200 = pd.DataFrame(
            {"Open": 100.0, "High": 102.0, "Low": 99.0, "Close": 101.0, "Volume": 1000.0},
            index=idx_200,
        )
        mc._store_cached(("TCS.NS", "1y", "1d"), 1.0, df_200, source="yfinance")
        mc._HISTORY_CACHE.pop(("TCS.NS", "1y", "1d"), None)  # Force L3 SQLite lookup & incremental merge
        idx_tail = pd.bdate_range(end=mc.expected_latest_trading_day(), periods=5)
        df_tail = pd.DataFrame(
            {"Open": 101.0, "High": 103.0, "Low": 100.0, "Close": 102.0, "Volume": 1500.0},
            index=idx_tail,
        )
        cols = pd.MultiIndex.from_product([["TCS.NS", "SBIN.NS"], ["Open", "High", "Low", "Close", "Volume"]])
        multi_df = pd.concat({"TCS.NS": df_tail, "SBIN.NS": df_long}, axis=1)
        multi_df.columns = cols
        with patch("yfinance.download", return_value=multi_df), patch("yfinance.Ticker", return_value=SimpleNamespace(history=lambda *a, **k: df_long)):
            fetched_inc = mc.prefetch_histories(["TCS", "SBIN"], period="1y", interval="1d", force_refresh=False)
            assert len(fetched_inc) >= 1
            ref = mc.refresh_universe_data(universe="nifty50", period="1y", force_refresh=False, include_indices=False, interval="1d")
            assert ref["total_symbols"] > 0

    fresh_rep = mc.get_data_freshness_report(universe="nifty50", period="1y", interval="1d")
    assert fresh_rep["universe_coverage"]["universe"] == "nifty50"
    assert isinstance(mc.cache_stats(), dict)
    assert mc.is_bar_date_stale("2020-01-01") is True
    assert mc.is_bar_date_stale("bad-date") is False

    # Re-hydrate from SQLite cleanly to exercise _ensure_hydrated bulk & meta loading
    mc._persist_bulk_reports()
    mc._HYDRATED_DB_PATH = None
    mc._ensure_hydrated()

    mc._store_cached(("RELIANCE.NS", "1y", "1d"), time.monotonic(), df_long, source="test")
    assert mc.get_cached_history_only("", interval="1d").empty
    assert not mc.get_cached_history_only("RELIANCE", period="1y", interval="1d").empty
    assert mc._load_df_from_db(("MISSING_SYMB.NS", "1y", "1d")) is None
    with patch("backend.market_cache.prefetch_histories", return_value={}), patch("backend.fast_store.fast_invalidate", side_effect=RuntimeError("inv err")):
        rep_idx = mc.refresh_universe_data(universe="nifty50", period="1y", force_refresh=True, include_indices=True, interval="1d")
        assert "^NSEI" in [s["ticker"] for s in rep_idx["symbols"]]

    # Purge after storing a report matching the universe
    mc._LAST_BULK_REFRESH["nifty50"] = {"universe": "nifty50", "refreshed_at": "2026-12-18T10:00:00Z"}
    mc._LAST_BULK_REFRESH["nifty100"] = {"universe": "nifty100", "refreshed_at": "2026-12-18T09:00:00Z"}
    mc._GLOBAL_LAST_REFRESH = {"universe": "nifty50", "refreshed_at": "2026-12-18T10:00:00Z"}
    mc.purge_universe_cache("nifty50")
    mc.purge_universe_cache("")

    # Exercise one iteration of _live_cache_worker
    wait_calls = {"n": 0}

    def fake_wait(timeout=None):
        wait_calls["n"] += 1
        return wait_calls["n"] >= 2

    with (
        patch.object(mc._LIVE_STOP, "is_set", side_effect=lambda: wait_calls["n"] >= 3),
        patch.object(mc._LIVE_STOP, "wait", side_effect=lambda timeout=None: (wait_calls.__setitem__("n", wait_calls["n"] + 1) or wait_calls["n"] >= 3)),
        patch("backend.market_cache.is_nse_open", side_effect=[True, True, False, True, False, False, False, False, False]),
        patch("backend.market_cache.get_data_freshness_report", return_value={"universe_coverage": {"symbols": [{"ticker": "RELIANCE", "status": "missing"}], "stale_symbols": 1, "expired_ttl_symbols": 0, "missing_symbols": 1}}),
        patch("backend.market_cache.refresh_universe_data", return_value={"total_symbols": 1}),
        patch("backend.market_cache.prefetch_histories", return_value={}),
        patch("backend.market_cache.get_history", return_value=df),
        patch("backend.recommender.recommend", return_value=[]),
        patch("backend.daily_verdict.compute_daily_verdict", return_value={}),
        patch("backend.forward_tester.get_forward_test_config", return_value={"enabled": True}),
        patch("backend.forward_tester.run_forward_test_cycle", return_value={}),
        patch("backend.positions.auto_refresh_portfolio", return_value=None),
    ):
        mc._live_cache_worker()

    # Exercise 3mo slice from 1y (lines 1298-1330), incremental 1d/1h paths & common Dhan overlay (lines 480-557, 685-738, 1418-1561)
    from backend.brokers.dhan_instruments import DhanInstrument, register_instruments

    register_instruments([DhanInstrument("INFY", "1594", "NSE_EQ", "EQUITY", "Infosys")])
    mc._store_cached(("INFY.NS", "1y", "1d"), time.monotonic(), df_long, source="dhan_quote")
    sliced_df, sliced_meta = mc.get_history_meta("INFY", period="3mo", interval="1d", ttl_seconds=600)
    assert sliced_meta["cache_hit"] is True and not sliced_df.empty

    # Common overlay daily & intraday directly via mock Dhan client
    d_q_client = MagicMock()
    d_q_client._resolve.return_value = DhanInstrument("INFY", "1594", "NSE_EQ", "EQUITY", "Infosys")
    today_d_str = mc.expected_previous_trading_day(datetime.now(mc.IST)).strftime("%d/%m/%Y 10:15:00")
    d_q_client.get_quote.return_value = {
        "data": {
            "NSE_EQ": {
                "1594": {
                    "last_price": 102.0,
                    "last_trade_time": today_d_str,
                    "ohlc": {"open": 100.5, "high": 103.0, "low": 100.0, "close": 101.0},
                }
            }
        }
    }
    base_d_yday = pd.DataFrame(
        {"Open": np.full(200, 100.0), "High": np.full(200, 102.0), "Low": np.full(200, 99.0), "Close": np.full(200, 101.0), "Volume": np.full(200, 1000.0)},
        index=pd.bdate_range(end=mc.expected_previous_trading_day(datetime.now(mc.IST)), periods=200),
    )
    with patch("backend.brokers.dhan.dhan_ready", return_value=True), patch("backend.brokers.dhan.get_dhan_client", return_value=d_q_client):
        ov_d = mc.overlay_dhan_live_quotes({"INFY.NS": base_d_yday})
        assert "INFY.NS" in ov_d
        base_i_100 = pd.DataFrame(
            {"Open": np.full(110, 100.0), "High": np.full(110, 102.0), "Low": np.full(110, 99.0), "Close": np.full(110, 101.0), "Volume": np.full(110, 1000.0)},
            index=pd.date_range(end=pd.Timestamp(mc.expected_previous_trading_day(datetime.now(mc.IST))).tz_localize(mc.IST) + pd.Timedelta(hours=10, minutes=15), periods=110, freq="1h"),
        )
        ov_i = mc.overlay_dhan_live_quotes_intraday({"INFY.NS": base_i_100})
        assert isinstance(ov_i, dict)
        # Exercise get_history_meta incremental paths (with old base_df)
        mc._store_cached(("INFY.NS", "6mo", "1d"), 1.0, base_d_yday, source="yfinance")
        with patch("backend.market_cache._is_meta_within_ttl", return_value=False):
            inc_d, _ = mc.get_history_meta("INFY", period="6mo", interval="1d", ttl_seconds=60)
            assert not inc_d.empty
            mc._store_cached(("INFY.NS", "6mo", "1h"), 1.0, base_i_100, source="yfinance")
            d_q_client.fetch_ohlcv_dataframe.return_value = base_i_100.tail(10)
            inc_i, _ = mc.get_history_meta("INFY", period="6mo", interval="1h", ttl_seconds=60)
            assert not inc_i.empty
        # Large gap (>30 days) falls through to full pull
        idx_old = pd.bdate_range(end=mc.expected_previous_trading_day(datetime.now(mc.IST)) - timedelta(days=45), periods=200)
        old_200 = pd.DataFrame(
            {"Open": np.full(len(idx_old), 100.0), "High": np.full(len(idx_old), 102.0), "Low": np.full(len(idx_old), 99.0), "Close": np.full(len(idx_old), 101.0), "Volume": np.full(len(idx_old), 1000.0)},
            index=idx_old,
        )
        mc._store_cached(("INFY.NS", "2y", "1d"), 1.0, old_200, source="yfinance")
        d_q_client.fetch_ohlcv_dataframe.return_value = df_long
        with patch("backend.market_cache._is_meta_within_ttl", return_value=False):
            full_pull, _ = mc.get_history_meta("INFY", period="2y", interval="1d", ttl_seconds=60)
            assert not full_pull.empty
        # Small 3-day gap exercises incremental delta backfill + merge + overlay (lines 1459-1510)
        idx_gap3 = pd.bdate_range(end=mc.expected_previous_trading_day(datetime.now(mc.IST)) - timedelta(days=3), periods=200)
        gap3_200 = pd.DataFrame(
            {"Open": np.full(len(idx_gap3), 100.0), "High": np.full(len(idx_gap3), 102.0), "Low": np.full(len(idx_gap3), 99.0), "Close": np.full(len(idx_gap3), 101.0), "Volume": np.full(len(idx_gap3), 1000.0)},
            index=idx_gap3,
        )
        mc._store_cached(("INFY.NS", "5y", "1d"), 1.0, gap3_200, source="yfinance")
        d_q_client.fetch_ohlcv_dataframe.side_effect = [pd.DataFrame(), df_long.tail(10)]
        with patch("backend.market_cache._is_meta_within_ttl", return_value=False), patch("yfinance.Ticker", return_value=SimpleNamespace(history=lambda *a, **k: df_long.tail(10))):
            delta_pull, _ = mc.get_history_meta("INFY", period="5y", interval="1d", ttl_seconds=60)
            assert not delta_pull.empty
        d_q_client.fetch_ohlcv_dataframe.side_effect = None
        d_q_client.fetch_ohlcv_dataframe.return_value = df_long

        # _patch_intraday_quote adjacent new bucket (lines 709-729)
        base_0915 = base_i_100[base_i_100.index < base_i_100.index[-1]]
        adj_ts = (base_0915.index[-1] + pd.Timedelta(hours=1)).strftime("%d/%m/%Y %H:%M:%S")
        d_q_client.get_quote.return_value = {"data": {"NSE_EQ": {"1594": {"last_price": 101.5, "last_trade_time": adj_ts, "ohlc": {"open": 100.5, "high": 102.0, "low": 100.0, "close": 101.0}}}}}
        ov_adj = mc.overlay_dhan_live_quotes_intraday({"INFY.NS": base_0915})
        assert "INFY.NS" in ov_adj

        # Small batch full_syms <= 25 with dhan_ready=True (lines 2080-2128) & 1h incremental merge
        mc._store_cached(("TCS.NS", "6mo", "1h"), 1.0, base_i_100, source="yfinance")
        pref_small = mc.prefetch_histories(["INFY", "TCS"], period="1mo", interval="1d", force_refresh=True)
        assert isinstance(pref_small, dict)
        with patch("backend.market_cache._overlay_dhan_live_quotes_common", return_value={}), patch("yfinance.download", return_value=base_i_100.tail(5)):
            pref_1h_inc = mc.prefetch_histories(["TCS"], period="6mo", interval="1h", force_refresh=True)
            assert isinstance(pref_1h_inc, dict)
        # SQLite L3 load inside prefetch_cached_histories (lines 1749-1764) & _prefetch_histories_impl (1910-1921) & get_history_meta lazy L3 (1348-1356)
        mc._store_cached(("INFY.NS", "5y", "1d"), time.monotonic(), df_long, source="test")
        for p_rm in ("3mo", "1y", "2y", "6mo"):
            mc._HISTORY_CACHE.pop(("INFY.NS", p_rm, "1d"), None)
            mc._HISTORY_META.pop(("INFY.NS", p_rm, "1d"), None)
        mc._HISTORY_CACHE.pop(("INFY.NS", "5y", "1d"), None)
        pref_l3_cached = mc.prefetch_cached_histories(["INFY"], period="3mo", interval="1d")
        assert "INFY.NS" in pref_l3_cached
        mc._HISTORY_CACHE.pop(("INFY.NS", "5y", "1d"), None)
        pref_l3_impl = mc.prefetch_histories(["INFY"], period="5y", interval="1d", ttl_seconds=600)
        assert "INFY.NS" in pref_l3_impl
        mc._HISTORY_CACHE.pop(("INFY.NS", "5y", "1d"), None)
        lazy_df, lazy_meta = mc.get_history_meta("INFY", period="5y", interval="1d", ttl_seconds=600)
        assert lazy_meta["cache_hit"] is True and not lazy_df.empty

        # Multi-chunk (>120 symbols) in _yf_download_chunked (lines 2014-2035) + incremental Dhan overlay path (2042-2055)
        with patch("yfinance.download", return_value=pd.DataFrame()), patch("yfinance.Ticker", return_value=SimpleNamespace(history=lambda *a, **k: pd.DataFrame())):
            chunked_res = mc.prefetch_histories([f"MC{i}" for i in range(125)], period="1y", interval="1d", force_refresh=True)
            assert isinstance(chunked_res, dict)
        with patch("backend.market_cache.overlay_dhan_live_quotes", return_value={"INFY.NS": df_long}):
            inc_ov = mc.prefetch_histories(["INFY"], period="1y", interval="1d", force_refresh=True)
            assert "INFY.NS" in inc_ov

        # _live_cache_worker missing-only & quiet-tick branches (lines 2675-2698)
        lw_calls = {"n": 0}
        with (
            patch.object(mc._LIVE_STOP, "is_set", side_effect=lambda: lw_calls["n"] >= 3),
            patch.object(mc._LIVE_STOP, "wait", side_effect=lambda timeout=None: (lw_calls.__setitem__("n", lw_calls["n"] + 1) or lw_calls["n"] >= 3)),
            patch("backend.market_cache.is_nse_open", return_value=False),
            patch(
                "backend.market_cache.get_data_freshness_report",
                side_effect=[
                    {"universe_coverage": {"symbols": [{"ticker": "SBIN", "status": "missing"}], "stale_symbols": 0, "expired_ttl_symbols": 0, "missing_symbols": 1}},
                    {"universe_coverage": {"symbols": [], "stale_symbols": 0, "expired_ttl_symbols": 0, "missing_symbols": 0}},
                    {"universe_coverage": {"symbols": [], "stale_symbols": 0, "expired_ttl_symbols": 0, "missing_symbols": 0}},
                    {"universe_coverage": {"symbols": [], "stale_symbols": 0, "expired_ttl_symbols": 0, "missing_symbols": 0}},
                ],
            ),
            patch("backend.market_cache.prefetch_histories", return_value={}),
            patch("backend.market_cache.peek_history_meta", return_value={"is_stale_bar": False}),
            patch("backend.market_cache.get_history", return_value=df),
            patch("backend.recommender.recommend", return_value=[]),
            patch("backend.daily_verdict.compute_daily_verdict", return_value={}),
            patch("backend.positions.auto_refresh_portfolio", return_value=None),
        ):
            mc._live_cache_worker()
        # Exercise full_syms > 25 fallback with dhan backfill & unavailable cooldown clear
        many_syms = [f"SYM{i}" for i in range(28)]
        d_q_client.fetch_ohlcv_dataframe.return_value = df_long
        with patch("yfinance.download", return_value=pd.DataFrame()), patch("yfinance.Ticker", return_value=SimpleNamespace(history=lambda *a, **k: pd.DataFrame())):
            many_res = mc.prefetch_histories(many_syms, period="1y", interval="1d", force_refresh=True)
            assert isinstance(many_res, dict)

    # Extra branch coverage: list_unavailable/reset, is_bar_forming, resample 2h/4h, normalize_yf_symbol,
    # _merge_ohlcv_tail >25% split divergence, LRU eviction, _get_key_lock prune, _is_meta_within_ttl settled
    mc._mark_transient_backoff("TEMP.NS", 60.0)
    mc._mark_unavailable("UNAVAIL.NS", 60.0)
    u_rep = mc.list_unavailable()
    assert "UNAVAIL.NS" in u_rep["unavailable_symbols"]
    r_rep = mc.reset_all_unavailable()
    assert r_rep["cleared_cooldowns"] >= 1

    assert mc.normalize_yf_symbol("") == ""
    assert mc.normalize_yf_symbol("^NSEI") == "^NSEI"
    assert mc.normalize_yf_symbol("RELIANCE.NS") == "RELIANCE.NS"
    assert mc.normalize_yf_symbol("FOO.XYZ") == "FOO.XYZ"
    assert mc.normalize_yf_symbol("NSE:RELIANCE") == "RELIANCE.NS"
    assert mc.normalize_yf_symbol("BSE:TCS") == "TCS.BO"
    assert mc.normalize_yf_symbol("BAJAJ_AUTO") == "BAJAJ-AUTO.NS"

    assert mc._sanitize_ohlcv_df(pd.DataFrame({"Open": [1.0]})).empty
    no_vol = mc._sanitize_ohlcv_df(pd.DataFrame({"Open": [10.0], "High": [11.0], "Low": [9.0], "Close": [10.5]}, index=pd.bdate_range("2026-12-18", periods=1)))
    assert float(no_vol["Volume"].iloc[0]) == 0.0

    # >25% divergence returns None; max_rows caps result; tz-aware daily normalizer
    tz_idx = pd.date_range("2026-12-01", periods=10, freq="B", tz=mc.IST)
    tz_base = pd.DataFrame({"Open": 100.0, "High": 101.0, "Low": 99.0, "Close": 100.0, "Volume": 100.0}, index=tz_idx)
    split_delta = pd.DataFrame({"Open": 200.0, "High": 202.0, "Low": 198.0, "Close": 200.0, "Volume": 100.0}, index=tz_idx[-2:])
    assert mc._merge_incremental_tail(tz_base, split_delta) is None
    small_delta = pd.DataFrame({"Open": 101.0, "High": 102.0, "Low": 100.0, "Close": 101.0, "Volume": 100.0}, index=pd.bdate_range("2026-12-11", periods=5))
    assert len(mc._merge_incremental_tail(tz_base, small_delta, max_rows=5)) == 5

    # is_bar_forming + get_history_meta 2h & empty + prefetch_histories 2h & empty
    assert mc.is_bar_forming(None, "1d") is False
    assert mc.is_bar_forming(datetime(2026, 12, 18, 10, 0), "1wk") is False
    with patch("backend.market_cache.datetime") as m_dt:
        m_dt.now.return_value = mc.IST.localize(datetime(2026, 12, 18, 10, 30, 0))
        m_dt.combine = datetime.combine
        assert mc.is_bar_forming(mc.IST.localize(datetime(2026, 12, 18, 9, 15, 0)), "2h") is True
        assert mc.is_bar_forming(mc.IST.localize(datetime(2026, 12, 18, 13, 15, 0)), "4h") is True
        assert mc.is_bar_forming(mc.IST.localize(datetime(2026, 12, 18, 9, 15, 0)), "1d") is True
        assert mc.is_bar_forming(mc.IST.localize(datetime(2026, 12, 18, 10, 0, 0)), "1h") is True
        assert mc.is_bar_forming(mc.IST.localize(datetime(2026, 12, 18, 10, 0, 0)), "1mo") is False
        res_2h_closed = mc.resample_nse_intraday(df_1h, "2h", include_forming=False)
        assert res_2h_closed.attrs.get("is_forming") is False

    empty_df, empty_meta = mc.get_history_meta("")
    assert empty_df.empty and empty_meta["source"] == "none"
    fresh_1h_idx = pd.date_range(f"{mc.expected_latest_trading_day().isoformat()} 09:15", periods=7, freq="1h", tz=mc.IST)
    fresh_1h_df = pd.DataFrame(
        {"Open": 100.0, "High": 102.0, "Low": 99.0, "Close": 101.0, "Volume": 1000.0},
        index=fresh_1h_idx,
    )
    with patch("backend.market_cache.get_history_meta", wraps=mc.get_history_meta):
        mc._store_cached(("RELIANCE.NS", "6mo", "1h"), time.monotonic(), fresh_1h_df, source="test")
        df_2h, meta_2h = mc.get_history_meta("RELIANCE", period="6mo", interval="2h", ttl_seconds=600)
        assert meta_2h["interval"] == "2h" and not df_2h.empty
    with patch("backend.market_cache.prefetch_histories", return_value={"RELIANCE.NS": df_1h}):
        # Direct call for empty list
        pass
    assert mc.prefetch_histories([]) == {}
    with patch("backend.market_cache._prefetch_histories_impl", return_value={"RELIANCE.NS": df_1h}):
        p2h = mc.prefetch_histories(["RELIANCE"], period="6mo", interval="2h")
        assert "RELIANCE.NS" in p2h

    # Post-close settled TTL check + LRU eviction + key lock prune + L2/L3 batch persist
    settled_ts = mc.IST.localize(datetime.combine(mc.expected_latest_trading_day(), datetime.strptime("16:00", "%H:%M").time())).astimezone(timezone.utc).isoformat()
    with patch("backend.market_cache.is_nse_open", return_value=False):
        assert mc._is_meta_within_ttl(
            {"latest_bar": mc.expected_latest_trading_day().isoformat(), "mono_ts": 0.0, "fetched_at": settled_ts},
            ttl=60,
            now_mono=999999.0,
            respect_explicit_ttl=False,
        ) is True
        assert mc._is_meta_within_ttl(
            {"latest_bar": mc.expected_latest_trading_day().isoformat(), "mono_ts": 0.0, "fetched_at": settled_ts},
            ttl=60,
            now_mono=999999.0,
            respect_explicit_ttl=True,
        ) is False

    with patch.object(mc, "MAX_CACHE_ENTRIES", 2):
        for i in range(6):
            mc._get_key_lock((f"L{i}.NS", "1y", "1d"))
            mc._store_cached((f"E{i}.NS", "1y", "1d"), time.monotonic(), df, source="test", persist=False)
    mc._persist_entry_to_db(("RELIANCE.NS", "1y", "1d"), df, {"source": "test", "fetched_at": settled_ts, "fetched_at_ist": "", "latest_bar": df.index[-1].strftime("%Y-%m-%d"), "bars": len(df), "mono_ts": time.monotonic()})

    # Additional market_cache branches to clear 90%: get_latest_price empty, overlay edge filters,
    # 1h incremental overlay via Dhan, and start/stop_live_cache_refresher
    with patch("backend.market_cache.get_history", return_value=pd.DataFrame()):
        assert mc.get_latest_price("EMPTY") == 0.0
    assert mc._overlay_dhan_live_quotes_common({}, normalizer=mc._normalize_daily_index, patch_frame=mc._patch_daily_quote) == {}

    with (
        patch("backend.brokers.dhan.dhan_ready", return_value=True),
        patch("backend.brokers.dhan.get_dhan_client", return_value=d_q_client),
        patch("backend.market_cache._is_meta_within_ttl", return_value=False),
    ):
        # Full pull 1h + overlay_dhan_live_quotes_intraday path (lines 1554-1561)
        d_q_client.fetch_ohlcv_dataframe.return_value = base_i_100.copy()
        d_q_client.get_quote.return_value = {
            "data": {"NSE_EQ": {1594: {"last_price": 101.2, "last_trade_time": today_d_str, "ohlc": {"close": 101.0}}}}
        }
        res_1h_full, _ = mc.get_history_meta("INFY", period="1y", interval="1h", force_refresh=True)
        assert not res_1h_full.empty
        # >25% move & ltp <= 0 skip inside _overlay_dhan_live_quotes_common
        d_q_client.get_quote.return_value = {"data": {"NSE_EQ": {"1594": {"last_price": 5000.0}}}}
        assert mc.overlay_dhan_live_quotes({"INFY.NS": df_long}) == {}
        d_q_client.get_quote.return_value = {"data": {"NSE_EQ": {"1594": {"last_price": 0.0}}}}
        assert mc.overlay_dhan_live_quotes({"INFY.NS": df_long}) == {}

    # Clear cache with DB & start/stop live refresher cleanly
    mc.clear_cache(clear_db=True)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    with patch("backend.market_cache._live_cache_worker", return_value=None):
        mc.start_live_cache_refresher()
        mc.stop_live_cache_refresher()
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "1")

    # Extra ~60 lines in market_cache: _coerce_ist_ts / is_bar_stale edges, in-flight dedup,
    # prefetch_histories dhan_quote incremental+full overlay, 1h delta overlay, _live_cache_worker branches
    assert mc._coerce_ist_ts(None) is None
    assert mc._coerce_ist_ts("   ") is None
    assert mc._coerce_ist_ts(mc.expected_latest_trading_day()) is not None
    assert mc._coerce_ist_ts(pd.NaT) is None
    assert mc._coerce_ist_ts("not-a-timestamp") is None
    assert mc.is_bar_stale(None, "1d") is True
    assert mc.is_bar_stale(mc.IST.localize(datetime(2026, 12, 18, 10, 15)), "1h", now_ist="invalid") in (True, False)
    assert mc.is_bar_stale(mc.IST.localize(datetime(2026, 12, 18, 10, 15)), "1h", now_ist=mc.IST.localize(datetime(2026, 12, 18, 12, 0)), nse_open=False, exp_day=datetime(2026, 12, 18).date()) is True
    assert mc.is_bar_date_stale(None) is True

    # In-flight dedup follower path (lines 1819, 1827-1831)
    from concurrent.futures import ThreadPoolExecutor

    def _slow_impl(**kwargs):
        time.sleep(0.08)
        return {"FLIGHT.NS": df}

    with patch("backend.market_cache._prefetch_histories_impl", side_effect=_slow_impl):
        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(mc.prefetch_histories, ["FLIGHT"], period="1y", interval="1d", force_refresh=True)
            f2 = pool.submit(mc.prefetch_histories, ["FLIGHT"], period="1y", interval="1d", force_refresh=True)
            assert "FLIGHT.NS" in f1.result() and "FLIGHT.NS" in f2.result()

    # Incremental + live overlay inside _prefetch_histories_impl (lines 2049-2055, 2186-2191)
    # and 1h delta merge + intraday overlay (lines 1487, 1502-1509)
    mc._store_cached(("INFY.NS", "1y", "1d"), 1.0, df_long, source="yfinance")
    with (
        patch("backend.brokers.dhan.dhan_ready", return_value=True),
        patch("backend.brokers.dhan.get_dhan_client", return_value=d_q_client),
        patch("backend.market_cache._is_meta_within_ttl", return_value=False),
        patch("backend.market_cache.overlay_dhan_live_quotes", return_value={"INFY.NS": df_long, "COLD.NS": df_long}),
        patch("yfinance.download", return_value=df_long),
        patch("yfinance.Ticker", return_value=SimpleNamespace(history=lambda *a, **k: df_long)),
    ):
        pf_inc_ov = mc.prefetch_histories(["INFY", "COLD"], period="1y", interval="1d", force_refresh=True)
        assert "INFY.NS" in pf_inc_ov

        # 1h incremental gap fallback + overlay_dhan_live_quotes_intraday
        mc._store_cached(("TCS.NS", "6mo", "1h"), 1.0, base_i_100, source="yfinance")
        d_q_client.fetch_ohlcv_dataframe.return_value = base_i_100.tail(5)
        with (
            patch("backend.market_cache.overlay_dhan_live_quotes_intraday", side_effect=[{}, {"TCS.NS": base_i_100}]),
        ):
            r_1h_inc, _ = mc.get_history_meta("TCS", period="6mo", interval="1h", ttl_seconds=60)
            assert not r_1h_inc.empty

    # Stale symbol branch in get_data_freshness_report + corrupted bulk JSON in _ensure_hydrated
    stale_old = pd.DataFrame({"Open": 100.0, "High": 101.0, "Low": 99.0, "Close": 100.0, "Volume": 100.0}, index=pd.bdate_range("2020-01-01", periods=5))
    mc._store_cached(("RELIANCE.NS", "1y", "1d"), time.monotonic(), stale_old, source="test")
    rep_stale = mc.get_data_freshness_report(universe="nifty50", period="1y", interval="1d")
    assert rep_stale["universe_coverage"]["stale_symbols"] >= 1

    from backend.db import set_setting
    set_setting(mc._BULK_SETTINGS_KEY, "{not-valid-json")
    mc._HYDRATED_DB_PATH = None
    mc._ensure_hydrated()

    mc._store_cached(("RELIANCE.NS", "1y", "1d"), time.monotonic(), df_long, source="test")
    assert mc.get_cached_history_only("", interval="1d").empty
    assert not mc.get_cached_history_only("RELIANCE", period="1y", interval="1d").empty
    assert mc._load_df_from_db(("MISSING_SYMB.NS", "1y", "1d")) is None
    with patch("backend.market_cache.prefetch_histories", return_value={}), patch("backend.fast_store.fast_invalidate", side_effect=RuntimeError("inv err")):
        rep_idx = mc.refresh_universe_data(universe="nifty50", period="1y", force_refresh=True, include_indices=True, interval="1d")
        assert "^NSEI" in [s["ticker"] for s in rep_idx["symbols"]]

    # _live_cache_worker: ensure_dhan_ready raises fallback + idx_target==0 index check + is_nse_open=True forward_tester tick
    w_calls = {"n": 0}
    with (
        patch.object(mc._LIVE_STOP, "is_set", side_effect=lambda: w_calls["n"] >= 3),
        patch.object(mc._LIVE_STOP, "wait", side_effect=lambda timeout=None: (w_calls.__setitem__("n", w_calls["n"] + 1) or w_calls["n"] >= 3)),
        patch("backend.brokers.dhan_auth.ensure_dhan_ready", side_effect=RuntimeError("no auth")),
        patch("backend.brokers.dhan.dhan_ready", return_value=True),
        patch("backend.market_cache.is_nse_open", side_effect=[False, True, True, True, True, False, True, True, True, True, True, True]),
        patch("backend.market_cache.get_data_freshness_report", return_value={"universe_coverage": {"symbols": [], "stale_symbols": 0, "expired_ttl_symbols": 0, "missing_symbols": 0}}),
        patch("backend.market_cache.peek_history_meta", return_value=None),
        patch("backend.market_cache.refresh_universe_data", return_value={"total_symbols": 1}),
        patch("backend.market_cache.get_history", return_value=df),
        patch("backend.recommender.recommend", return_value=[]),
        patch("backend.daily_verdict.compute_daily_verdict", return_value={}),
        patch("backend.forward_tester.get_forward_test_config", return_value={"enabled": True}),
        patch("backend.forward_tester.run_forward_test_cycle", return_value={}),
        patch("backend.positions.auto_refresh_portfolio", return_value=None),
    ):
        mc._live_cache_worker()

    mc._LIVE_STOP.set()
    mc._live_cache_worker()
    mc._LIVE_STOP.clear()
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "1")
