"""Task 5: Scope 6h unavailable cooldown strictly to confirmed empty broker payloads."""

from __future__ import annotations

import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pandas as pd
import pytest

from backend.brokers.dhan_instruments import DhanInstrument, register_instruments
from tests._support import csrf_headers, fresh_test_client, login


@pytest.fixture()
def isolated_env(monkeypatch):
    with tempfile.TemporaryDirectory() as tmp:
        monkeypatch.setenv("AQUAPRO_HOME", tmp)
        monkeypatch.setenv("TRADINGAGENTS_HOME", tmp)
        from backend.db import ensure_db
        from backend.market_cache import clear_cache

        clear_cache(clear_db=True)
        ensure_db()
        register_instruments([DhanInstrument("RELIANCE", "2885", "NSE_EQ", "EQUITY", "Reliance Industries")])
        yield tmp


def _make_dhan_client():
    from dataclasses import replace

    from backend.brokers.dhan import DhanClient
    from backend.brokers.dhan_auth import load_dhan_config

    cfg = replace(
        load_dhan_config(),
        client_id="cid",
        access_token="tok",
        max_attempts=1,
    )
    return DhanClient(cfg=cfg)


def test_429_triggers_short_backoff_not_6h(isolated_env):
    import backend.market_cache as mc
    from backend.fast_store import fast_get

    client = _make_dhan_client()

    class Mock429AsyncClient:
        async def request(self, *args, **kwargs):
            return httpx.Response(429, json={"errorMessage": "Too Many Requests"})

    empty_yf = SimpleNamespace(history=lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("offline")))
    before = time.monotonic()

    with (
        patch("backend.brokers.dhan.dhan_ready", return_value=True),
        patch("backend.brokers.dhan.get_dhan_client", return_value=client),
        patch("backend.brokers.dhan.get_dhan_http_client", return_value=Mock429AsyncClient()),
        patch("backend.market_cache.yf.Ticker", return_value=empty_yf),
    ):
        df, meta = mc.get_history_meta("RELIANCE", period="1y", interval="1d", force_refresh=True)

    assert df.empty
    assert "RELIANCE.NS" not in mc._UNAVAILABLE_COOLDOWN
    assert fast_get("unavail:RELIANCE.NS") is None
    assert "RELIANCE.NS" in mc._TRANSIENT_BACKOFF
    ttl_left = mc._TRANSIENT_BACKOFF["RELIANCE.NS"] - before
    assert 250.0 <= ttl_left <= 305.0


def test_empty_200_triggers_6h(isolated_env):
    import backend.market_cache as mc
    from backend.fast_store import fast_get

    client = _make_dhan_client()

    class Mock200EmptyAsyncClient:
        async def request(self, *args, **kwargs):
            return httpx.Response(200, json={"data": []})

    empty_yf = SimpleNamespace(history=lambda *a, **kw: pd.DataFrame())
    before = time.monotonic()

    with (
        patch("backend.brokers.dhan.dhan_ready", return_value=True),
        patch("backend.brokers.dhan.get_dhan_client", return_value=client),
        patch("backend.brokers.dhan.get_dhan_http_client", return_value=Mock200EmptyAsyncClient()),
        patch("backend.market_cache.yf.Ticker", return_value=empty_yf),
    ):
        df, meta = mc.get_history_meta("RELIANCE", period="1y", interval="1d", force_refresh=True)

    assert df.empty
    assert "RELIANCE.NS" in mc._UNAVAILABLE_COOLDOWN
    ttl_left = mc._UNAVAILABLE_COOLDOWN["RELIANCE.NS"] - before
    assert 21500.0 <= ttl_left <= 21605.0
    assert fast_get("unavail:RELIANCE.NS") is True


def test_reset_endpoint_clears(isolated_env, monkeypatch):
    import backend.market_cache as mc
    from backend.fast_store import fast_get

    monkeypatch.delenv("TRADINGAGENTS_AUTH_PASSWORD", raising=False)
    monkeypatch.delenv("TRADINGAGENTS_LOCAL_AUTH_SECRET", raising=False)
    monkeypatch.setenv("TRADINGAGENTS_ENV", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_MODE", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_SECRET", "test-auth-secret-not-for-production")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_USERNAME", "test-user")

    mc._mark_unavailable("RELIANCE.NS", 21600.0)
    mc._mark_transient_backoff("TCS.NS", 300.0)
    assert fast_get("unavail:RELIANCE.NS") is True

    with fresh_test_client() as client:
        # Unauthenticated calls must be rejected
        assert client.get("/api/admin/unavailable-list").status_code == 401
        assert client.post("/api/admin/reset-unavailable").status_code == 401

        login(client)
        headers = csrf_headers(client)

        listed = client.get("/api/admin/unavailable-list", headers=headers)
        assert listed.status_code == 200
        body = listed.json()
        assert "RELIANCE.NS" in body["unavailable_symbols"]
        assert "TCS.NS" in body["transient_backoff_ttl_seconds"]

        reset = client.post("/api/admin/reset-unavailable", headers=headers)
        assert reset.status_code == 200
        assert reset.json()["status"] == "ok"

        after = client.get("/api/admin/unavailable-list", headers=headers).json()
        assert after["unavailable_symbols"] == []
        assert after["transient_backoff_ttl_seconds"] == {}

    assert fast_get("unavail:RELIANCE.NS") is None
    assert "RELIANCE.NS" not in mc._UNAVAILABLE_COOLDOWN
    assert "TCS.NS" not in mc._TRANSIENT_BACKOFF
