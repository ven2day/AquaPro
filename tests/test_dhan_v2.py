"""Unit and API tests for DhanHQ v2 integration in AquaPro."""

from __future__ import annotations

import asyncio
import struct
import tempfile
from unittest.mock import MagicMock, patch

import pytest


@pytest.fixture()
def dhan_env(monkeypatch):
    with tempfile.TemporaryDirectory() as tmp:
        monkeypatch.setenv("AQUAPRO_HOME", tmp)
        monkeypatch.setenv("TRADINGAGENTS_HOME", tmp)
        monkeypatch.setenv("ATLASPRO_DHAN_CLIENT_ID", "1000001234")
        monkeypatch.setenv("ATLASPRO_DHAN_ACCESS_TOKEN", "jwt-secret-token-9999")
        monkeypatch.setenv("ATLASPRO_DHAN_PIN", "123456")
        monkeypatch.setenv("ATLASPRO_DHAN_TOTP_SECRET", "JBSWY3DPEHPK3PXP")
        monkeypatch.setenv("ATLASPRO_DHAN_API_KEY", "app-key-1234")
        monkeypatch.setenv("ATLASPRO_DHAN_API_SECRET", "app-secret-5678")

        from backend.db import ensure_db
        from backend.market_cache import clear_cache
        from backend.brokers.dhan_instruments import DhanInstrument, register_instruments

        clear_cache()
        ensure_db()
        register_instruments([
            DhanInstrument("RELIANCE", "2885", "NSE_EQ", "EQUITY", "Reliance Industries"),
            DhanInstrument("NHPC", "17400", "NSE_EQ", "EQUITY", "NHPC Limited"),
            DhanInstrument("TCS", "11536", "NSE_EQ", "EQUITY", "Tata Consultancy Services"),
        ])
        yield tmp


def test_dhan_config_and_masked_status(dhan_env):
    from backend.brokers.dhan_config import get_dhan_status, load_dhan_config

    cfg = load_dhan_config()
    assert cfg.client_id == "1000001234"
    assert cfg.max_requests_per_second == 4.0
    assert cfg.intraday_window_days == 90

    st = get_dhan_status()
    assert st["token_active"] is True
    assert "jwt-secret-token-9999" not in str(st)
    assert "123456" not in str(st)
    assert "app-secret-5678" not in str(st)


def test_dhan_totp_and_auth_flows(dhan_env):
    from backend.brokers.dhan_auth import (
        consume_consent_token,
        generate_consent_url,
        generate_token_with_totp,
        generate_totp,
        renew_access_token,
    )

    # RFC 6238 known vector for JBSWY3DPEHPK3PXP at t=0 -> 6-digit numeric string
    code = generate_totp("JBSWY3DPEHPK3PXP", for_time=59)
    assert len(code) == 6 and code.isdigit()

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"accessToken": "new-totp-jwt-token", "dhanClientName": "Trader"}
    with patch("backend.brokers.dhan_auth.requests.post", return_value=mock_resp) as mpost:
        res = generate_token_with_totp()
        assert res["status"] == "authenticated"
        assert mpost.call_args.kwargs["params"]["dhanClientId"] == "1000001234"

    consent_resp = MagicMock()
    consent_resp.status_code = 200
    consent_resp.json.return_value = {"status": "success", "consentAppId": "cid-abc"}
    with patch("backend.brokers.dhan_auth.requests.post", return_value=consent_resp):
        c = generate_consent_url()
        assert "consentAppId=cid-abc" in c["login_url"]

    consume_resp = MagicMock()
    consume_resp.status_code = 200
    consume_resp.json.return_value = {"accessToken": "consent-jwt", "dhanClientId": "1000001234"}
    with patch("backend.brokers.dhan_auth.requests.get", return_value=consume_resp):
        out = consume_consent_token("tok-1")
        assert out["mode"] == "api_key_consent"

    renew_resp = MagicMock()
    renew_resp.status_code = 200
    renew_resp.json.return_value = {"accessToken": "renewed-jwt"}
    with patch("backend.brokers.dhan_auth.requests.get", return_value=renew_resp):
        rn = renew_access_token()
        assert rn["status"] == "renewed"


def test_dhan_renew_falls_back_to_totp_and_proactive_rotation(dhan_env, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from backend.brokers.dhan_auth import ensure_dhan_token_fresh, renew_access_token
    from backend.brokers.dhan_config import SETTING_KEYS, load_dhan_config
    from backend.db import set_setting

    # 1. When /RenewToken rejects an expired token with 401, renew_access_token falls back to TOTP+PIN
    expired_resp = MagicMock()
    expired_resp.status_code = 401
    expired_resp.json.return_value = {"errorMessage": "Token expired"}

    totp_resp = MagicMock()
    totp_resp.status_code = 200
    totp_resp.json.return_value = {"accessToken": "totp-fallback-jwt", "dhanClientName": "Trader"}

    monkeypatch.delenv("ATLASPRO_DHAN_ACCESS_TOKEN", raising=False)
    set_setting(SETTING_KEYS["access_token"], "old-expired-jwt")

    with (
        patch("backend.brokers.dhan_auth.requests.get", return_value=expired_resp),
        patch("backend.brokers.dhan_auth.requests.post", return_value=totp_resp),
    ):
        rn = renew_access_token()
        assert rn["status"] == "renewed"
        assert rn["mode"] == "totp_pin_fallback"
        assert load_dhan_config().access_token == "totp-fallback-jwt"

    # 2. When token is >= 18h old, ensure_dhan_token_fresh proactively rotates it
    stale_ts = (datetime.now(timezone.utc) - timedelta(hours=19)).isoformat(timespec="seconds")
    set_setting(SETTING_KEYS["token_updated_at"], stale_ts)
    rotated_resp = MagicMock()
    rotated_resp.status_code = 200
    rotated_resp.json.return_value = {"accessToken": "proactively-rotated-jwt"}

    with patch("backend.brokers.dhan_auth.requests.get", return_value=rotated_resp):
        assert ensure_dhan_token_fresh(max_age_hours=18.0, force_in_test=True) is True
        assert load_dhan_config().access_token == "proactively-rotated-jwt"


def test_dhan_five_data_apis_and_market_cache_preference(dhan_env):
    from backend.brokers.dhan import ALL_24_DHAN_INDICATORS, DhanClient
    from backend.market_cache import get_history

    client = DhanClient()

    def fake_request(method, endpoint, payload=None):
        if endpoint == "/charts/historical":
            return {
                "timestamp": [1767225600 + i * 86400 for i in range(60)],
                "open": [100 + i * 0.2 for i in range(60)],
                "high": [102 + i * 0.2 for i in range(60)],
                "low": [99 + i * 0.2 for i in range(60)],
                "close": [101 + i * 0.2 for i in range(60)],
                "volume": [100000 for _ in range(60)],
            }
        if endpoint == "/data/companyinfo":
            return {"CO": {"name": "Reliance"}, "RATIOS": {"pe": 25.1}, "SHP": {"promoters": 50.3}}
        if endpoint == "/data/technical":
            assert len(payload["indicators"]) == 24
            return {"RSI_14": {"value": 58.2}, "SMA": [{"period": 20, "value": 110.0}]}
        if endpoint == "/data/marketmovers":
            return {"data": [{"symbol": "RELIANCE", "changePct": 3.4}]}
        if endpoint == "/data/newsheadline":
            return {"data": {"latestNews": [{"headline": "Reliance rallies", "sentiment": "POSITIVE"}]}}
        return {}

    with patch.object(DhanClient, "request", side_effect=fake_request):
        # Market cache should resolve OHLCV via Dhan v2 without calling yfinance
        with patch("backend.market_cache.yf.Ticker", side_effect=AssertionError("yfinance should not be called")):
            df = get_history("RELIANCE", period="3mo")
            assert len(df) == 60
            assert "Close" in df.columns

        ci = asyncio.run(client.get_company_info("RELIANCE"))
        assert ci["RATIOS"]["pe"] == 25.1

        ti = asyncio.run(client.get_technical_indicators("RELIANCE"))
        assert ti["RSI_14"]["value"] == 58.2
        assert len(ALL_24_DHAN_INDICATORS) == 24

        mv = asyncio.run(client.get_market_movers())
        assert mv["data"][0]["symbol"] == "RELIANCE"

        nw = asyncio.run(client.get_news_headlines(stock_symbols=["RELIANCE"]))
        assert nw["data"]["latestNews"][0]["sentiment"] == "POSITIVE"


def test_cas_binary_packet_parser():
    from backend.brokers.dhan_feeds import parse_cas_message

    header = struct.pack("<BHBI", 9, 128, 1, 2885)
    core = struct.pack("<fii", 2950.5, 12000, 9500)
    depth_bytes = b"".join(
        struct.pack("<iihhff", 100 + i, 90 + i, 5, 4, 2950.0 - i, 2951.0 + i)
        for i in range(5)
    )
    tail = struct.pack("<if", 2500, 2945.0)
    pkt = header + core + depth_bytes + tail
    assert len(pkt) == 128

    parsed = parse_cas_message(pkt)
    assert len(parsed) == 1
    assert parsed[0]["type"] == "CAS"
    assert parsed[0]["exchange_segment"] == "NSE_EQ"
    assert parsed[0]["security_id"] == "2885"
    assert parsed[0]["iep"] == pytest.approx(2950.5, abs=0.01)
    assert parsed[0]["imbalance_quantity"] == 2500
    assert len(parsed[0]["depth"]) == 5

    from backend.brokers.dhan_feeds import CASFeedManager

    mgr = CASFeedManager()
    st0 = mgr.status()
    assert st0["subscribed_symbols"] == []
    assert st0["packets_received"] == 0


def test_dhan_sync_positions_and_api_routes(dhan_env, monkeypatch):
    from backend.positions import save_manual_position, sync_positions_from_dhan
    from tests._support import csrf_headers, fresh_test_client, login

    save_manual_position({"tradingsymbol": "NHPC", "exchange": "NSE", "quantity": 10, "average_price": 80})

    with patch(
        "backend.brokers.dhan.DhanClient.get_holdings",
        return_value=[{"tradingSymbol": "TCS", "exchange": "NSE_EQ", "totalQty": 5, "avgCostPrice": 3800, "lastTradedPrice": 4000}],
    ):
        sync_res = sync_positions_from_dhan()
        assert sync_res["synced_count"] == 1
        assert sync_res["summary"]["manual_count"] == 1

    import backend.app  # noqa: F401 - ensure load_dotenv runs before test env override
    monkeypatch.setenv("ATLASPRO_DHAN_CLIENT_ID", "1000001234")
    monkeypatch.setenv("ATLASPRO_DHAN_ACCESS_TOKEN", "jwt-secret-token-9999")
    monkeypatch.delenv("TRADINGAGENTS_AUTH_PASSWORD", raising=False)
    monkeypatch.delenv("TRADINGAGENTS_LOCAL_AUTH_SECRET", raising=False)
    monkeypatch.setenv("TRADINGAGENTS_ENV", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_MODE", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_SECRET", "test-auth-secret-not-for-production")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_USERNAME", "test-user")

    with fresh_test_client() as client:
        login(client)
        headers = csrf_headers(client)
        st = client.get("/api/dhan/status", headers=headers)
        assert st.status_code == 200
        assert st.json()["token_active"] is True

        with patch("backend.brokers.dhan.DhanClient.get_market_movers", return_value={"data": [{"symbol": "TCS"}]}):
            mv = client.post("/api/dhan/market-movers", json={"category": "PRICE_GAINERS"}, headers=headers)
            assert mv.status_code == 200
            assert mv.json()["data"][0]["symbol"] == "TCS"


def test_dhan_multi_stream_intelligence_and_cas_btst_in_recommender(dhan_env):
    import numpy as np
    import pandas as pd

    from backend.dhan_intelligence import clear_dhan_intelligence_cache
    from backend.recommender import recommend

    clear_dhan_intelligence_cache()

    dates = pd.date_range("2026-01-01", periods=120, freq="B")
    closes = np.linspace(2800.0, 2940.0, 120)
    closes[-1] = 2960.0  # Bullish day +0.7%
    df = pd.DataFrame(
        {
            "Open": closes - 5.0,
            "High": closes + 12.0,
            "Low": closes - 10.0,
            "Close": closes,
            "Volume": np.full(120, 1_000_000.0),
        },
        index=dates,
    )

    fake_client = MagicMock()

    def fake_movers(**kwargs):
        cat = kwargs.get("category")
        if cat == "PRICE_GAINERS":
            return {"data": [{"symbol": "RELIANCE", "changePct": 2.4}]}
        if cat == "VOLUME_SHOCKERS":
            return {"data": [{"symbol": "RELIANCE", "changePct": 2.4}]}
        if cat == "OI_GAINERS":
            return {"data": [{"symbol": "RELIANCE", "oiChangePct": 8.5}]}
        if cat == "PRICE_LOSERS":
            return {"data": [{"symbol": "NHPC", "changePct": -3.1}]}
        return {"data": []}

    fake_client.get_market_movers.side_effect = fake_movers
    fake_client.get_news_headlines.return_value = {
        "data": [
            {"symbol": "RELIANCE", "headline": "Reliance wins major green energy order", "sentiment": "POSITIVE"},
            {"symbol": "NHPC", "headline": "NHPC project faces regulatory penalty probe", "sentiment": "NEGATIVE"},
        ]
    }
    fake_client.get_technical_indicators.side_effect = lambda sym, timeframe="D": (
        {
            "SMA_5": 2920.0,
            "SMA_10": 2910.0,
            "SMA_20": 2900.0,
            "SMA_50": 2880.0,
            "EMA_5": 2925.0,
            "EMA_10": 2915.0,
            "EMA_20": 2905.0,
            "EMA_50": 2885.0,
            "RSI_14": 61.5,
            "MACD_HIST": 4.2,
            "ROC": 2.1,
            "UO": 59.0,
            "ADX_14": 31.0,
            "PIVOT_CLASSIC": {"P": 2945.0, "R1": 2998.0, "R2": 3040.0, "S1": 2912.0},
        }
        if sym == "RELIANCE"
        else {}
    )
    fake_client.get_company_info.side_effect = lambda sym, metrics=None: (
        {
            "CO": {"sector": "Energy"},
            "RATIOS": {"roe": 16.8, "pe": 24.5, "debtToEquity": 0.42},
            "SHP": {"promoters": 50.3, "fii": 22.1, "dii": 16.4},
        }
        if sym == "RELIANCE"
        else {"CO": {"sector": "Utilities"}, "RATIOS": {"roe": -4.2, "debtToEquity": 3.1}}
    )

    fake_cas_status = {
        "running": True,
        "connected": True,
        "snapshots": [
            {
                "symbol": "RELIANCE",
                "iep": 2972.0,
                "reference_price": 2955.0,
                "total_buy_quantity": 24000,
                "total_sell_quantity": 11000,
                "imbalance_quantity": 13000,
            }
        ],
    }

    with (
        patch("backend.recommender.UNIVERSES", {"nifty100": ["RELIANCE", "NHPC"]}),
        patch("backend.recommender.get_history", return_value=df),
        patch("backend.brokers.dhan.dhan_ready", return_value=True),
        patch("backend.brokers.dhan.get_dhan_client", return_value=fake_client),
        patch("backend.brokers.dhan_feeds.CASFeedManager.status", return_value=fake_cas_status),
    ):
        rec = recommend(
            universe="nifty100",
            min_signals=2,
            apply_market_bias=False,
            apply_event_filter=False,
            apply_concentration_check=False,
            apply_dhan_intel=True,
        )

    assert rec["dhan_intelligence"]["enabled"] is True
    assert rec["dhan_intelligence"]["movers_matched"] >= 1
    assert rec["dhan_intelligence"]["news_catalysts"] >= 1
    assert rec["dhan_intelligence"]["cas_live_matched"] == 1

    strong_buys = {r["ticker"]: r for r in rec["strong_buys"] + rec["buys"]}
    assert "RELIANCE" in strong_buys
    rel = strong_buys["RELIANCE"]
    sig_types = [s["type"] for s in rel["signals"]]
    assert any("Dhan Mover" in t for t in sig_types)
    assert "Dhan F&O Long Buildup" in sig_types
    assert "Dhan News Catalyst (Bullish)" in sig_types
    assert "Dhan 24-Tech Consensus (Bullish)" in sig_types
    assert "Dhan Fundamental Quality" in sig_types
    assert "CAS Auction Imbalance (BTST Bullish)" in sig_types
    assert "dhan_catalyst" in rel["strategy_tags"]
    assert "cas_auction" in rel["strategy_tags"]

    intel = rel["dhan_intel"]
    assert intel["btst_signal"] == "BULLISH_BTST"
    assert intel["predicted_next_open"] > 2972.0
    assert intel["pivot_r1"] == 2998.0
    assert intel["institutional_holding_pct"] == pytest.approx(88.8, abs=0.2)
