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


def test_task8_dhan_rate_limiter_50_concurrent_not_serialized(tmp_path, monkeypatch):
    import time

    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    monkeypatch.setenv("ATLASPRO_DHAN_CLIENT_ID", "1000001234")
    monkeypatch.setenv("ATLASPRO_DHAN_ACCESS_TOKEN", "tok-test-123")
    monkeypatch.setenv("ATLASPRO_DHAN_MAX_REQUESTS_PER_SECOND", "50.0")
    monkeypatch.setenv("ATLASPRO_DHAN_MAX_CONCURRENT_REQUESTS", "10")  # capped to DHAN_PUBLISHED_MAX_CONCURRENT (5)

    from backend.db import ensure_db

    ensure_db()
    register_instruments([DhanInstrument("RELIANCE", "2885", "NSE_EQ", "EQUITY", "Reliance")])

    dhan_mod.metrics["rate_limit_waits"] = 0
    in_flight = 0
    max_observed_concurrent = 0

    async def _run():
        async def _handler(request: httpx.Request) -> httpx.Response:
            nonlocal in_flight, max_observed_concurrent
            in_flight += 1
            if in_flight > max_observed_concurrent:
                max_observed_concurrent = in_flight
            await asyncio.sleep(0.01)
            in_flight -= 1
            return httpx.Response(
                200,
                json={
                    "timestamp": [1767225600, 1767312000],
                    "open": [100.0, 101.0],
                    "high": [102.0, 103.0],
                    "low": [99.0, 100.0],
                    "close": [101.0, 102.0],
                    "volume": [1000, 2000],
                },
            )

        mock_client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
        dhan_mod._HTTP_HOLDER.set_for_testing(mock_client)
        try:
            dc = dhan_mod.DhanClient()
            t0 = time.perf_counter()
            frames = await asyncio.gather(
                *[dc.fetch_ohlcv_dataframe("RELIANCE", period="1mo", interval="1d") for _ in range(50)]
            )
            elapsed = time.perf_counter() - t0
            assert len(frames) == 50
            assert all(not df.empty for df in frames)
            # 50 calls at 50 req/s => ~1.0s (certainly < 1.8s, vs serialized ~50*(0.02+0.01)=1.5s+ lock contention)
            assert elapsed < 1.8, f"Expected ~1.0s for 50 calls @ 50 rps, got {elapsed:.3f}s"
            assert dhan_mod.metrics["rate_limit_waits"] >= 40
            assert max_observed_concurrent <= dhan_mod.DHAN_PUBLISHED_MAX_CONCURRENT
        finally:
            await dhan_mod.close_dhan_http_client()

    asyncio.run(_run())


def test_kite_client_inherits_base_broker_and_retries_transient_errors(tmp_path, monkeypatch):
    from backend.brokers._base import BaseBroker
    from backend.brokers import dhan as dhan_mod
    from backend.brokers import kite as kite_mod
    from backend.brokers.kite_config import KiteConfig

    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))

    assert issubclass(kite_mod.KiteClient, BaseBroker)
    assert issubclass(dhan_mod.DhanClient, BaseBroker)

    calls = {"count": 0}

    async def _run():
        async def _handler(request: httpx.Request) -> httpx.Response:
            calls["count"] += 1
            if calls["count"] < 2:
                return httpx.Response(503, json={"status": "error", "message": "Service unavailable"})
            return httpx.Response(200, json={"status": "success", "data": {"user_id": "AB1234"}})

        mock_client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
        kite_mod._KITE_HTTP_HOLDER.set_for_testing(mock_client)
        try:
            kc = kite_mod.KiteClient(
                KiteConfig(
                    api_key="k_test",
                    api_secret="s_test",
                    api_base_url="https://api.kite.trade",
                    login_base_url="https://kite.zerodha.com/connect/login",
                    user_id="AB1234",
                    user_name="Test User",
                    access_token="tok_test",
                    token_date="2026-12-20",
                    timeout_seconds=2.0,
                )
            )
            prof = await kc.get_profile()
            assert prof["user_id"] == "AB1234"
            assert calls["count"] == 2
        finally:
            await kite_mod.close_kite_http_client()

    asyncio.run(_run())
