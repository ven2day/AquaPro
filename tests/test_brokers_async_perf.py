"""Async httpx connection pooling & rate limiter tests for brokers (Tasks 7-8)."""

from __future__ import annotations

import asyncio
import httpx

from backend.brokers import dhan as dhan_mod
from backend.brokers import kite as kite_mod
from backend.brokers.dhan_instruments import DhanInstrument, register_instruments


def test_task7_shared_httpx_async_client_reused_and_closed(tmp_path, monkeypatch):
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    monkeypatch.setenv("ATLASPRO_DHAN_CLIENT_ID", "1000001234")
    monkeypatch.setenv("ATLASPRO_DHAN_ACCESS_TOKEN", "tok-test-123")
    monkeypatch.setenv("KITE_API_KEY", "kite-key-123")
    monkeypatch.setenv("KITE_ACCESS_TOKEN", "kite-tok-123")

    from backend.db import ensure_db

    ensure_db()
    register_instruments([DhanInstrument("RELIANCE", "2885", "NSE_EQ", "EQUITY", "Reliance")])

    async def _run():
        await dhan_mod.close_dhan_http_client()
        await kite_mod.close_kite_http_client()

        d1 = dhan_mod.get_dhan_http_client()
        d2 = dhan_mod.get_dhan_http_client()
        assert isinstance(d1, httpx.AsyncClient)
        assert d1 is d2
        assert d1._transport._pool._max_connections == 50  # type: ignore[attr-defined]
        assert d1._transport._pool._max_keepalive_connections == 20  # type: ignore[attr-defined]

        k1 = kite_mod.get_kite_http_client()
        k2 = kite_mod.get_kite_http_client()
        assert isinstance(k1, httpx.AsyncClient)
        assert k1 is k2

        await dhan_mod.close_dhan_http_client()
        await kite_mod.close_kite_http_client()
        assert d1.is_closed
        assert k1.is_closed

        calls = 0

        def _handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(200, json={"data": {"NSE_EQ": {"2885": {"last_price": 1250.0}}}})

        mock_client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
        dhan_mod._HTTP_HOLDER.set_for_testing(mock_client)
        try:
            dc = dhan_mod.DhanClient()
            r1 = await dc.get_quote(["RELIANCE"])
            r2 = await dc.get_quote(["RELIANCE"])
            assert r1["data"]["NSE_EQ"]["2885"]["last_price"] == 1250.0
            assert r2["data"]["NSE_EQ"]["2885"]["last_price"] == 1250.0
            assert calls == 2
        finally:
            await dhan_mod.close_dhan_http_client()
            assert mock_client.is_closed

    asyncio.run(_run())
