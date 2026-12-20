"""Task 13: Mandatory correlation_id/tag idempotency keys and verify-before-retry on Dhan auth refresh."""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import replace
from unittest.mock import patch

import httpx
import pytest


@pytest.fixture()
def idemp_env(tmp_path, monkeypatch):
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    monkeypatch.setenv("AQUAPRO_LIVE_ENABLED", "true")
    monkeypatch.setenv("ATLASPRO_DHAN_CLIENT_ID", "1000001234")
    monkeypatch.setenv("ATLASPRO_DHAN_ACCESS_TOKEN", "tok-initial")
    monkeypatch.setenv("KITE_API_KEY", "kite_key")
    monkeypatch.setenv("KITE_ACCESS_TOKEN", "kite_tok")

    from backend.db import ensure_db

    ensure_db()
    return tmp_path


def test_auto_generated_correlation_id(idemp_env, caplog):
    from backend.brokers.dhan import DhanClient
    from backend.brokers.kite import KiteClient

    captured_dhan: dict = {}
    captured_kite: dict = {}

    class FakeDhanHttp:
        async def request(self, method, url, json=None, headers=None, timeout=None):
            captured_dhan["json"] = json
            return httpx.Response(200, json={"orderId": "D-101", "orderStatus": "TRANSIT"})

    class FakeKiteHttp:
        async def post(self, url, data=None, headers=None, timeout=None):
            captured_kite["data"] = data
            return httpx.Response(200, json={"status": "success", "data": {"order_id": "K-101"}})

    caplog.set_level(logging.INFO)
    with (
        patch("backend.brokers.dhan.get_dhan_http_client", return_value=FakeDhanHttp()),
        patch("backend.brokers.kite.get_kite_http_client", return_value=FakeKiteHttp()),
    ):
        asyncio.run(
            DhanClient().place_order(
                symbol="RELIANCE",
                security_id="2885",
                transaction_type="BUY",
                quantity=2,
                price=1500.0,
            )
        )
        asyncio.run(
            KiteClient().place_order(
                tradingsymbol="RELIANCE",
                exchange="NSE",
                transaction_type="SELL",
                quantity=2,
                price=1500.0,
            )
        )

    dhan_corr = captured_dhan["json"]["correlationId"]
    parsed_uuid = uuid.UUID(dhan_corr)
    assert parsed_uuid.version == 4

    kite_tag = captured_kite["data"]["tag"]
    assert isinstance(kite_tag, str) and 1 <= len(kite_tag) <= 20

    assert any(dhan_corr in r.message for r in caplog.records if r.levelno == logging.INFO)
    assert any(kite_tag in r.message for r in caplog.records if r.levelno == logging.INFO)


def test_auth_refresh_does_not_duplicate(idemp_env):
    from backend.brokers.dhan import DhanClient
    from backend.brokers.dhan_auth import load_dhan_config

    post_calls: list[dict] = []
    get_calls: list[str] = []

    class FakeRefreshHttp:
        async def request(self, method, url, json=None, headers=None, timeout=None):
            if method == "POST" and url.endswith("/orders"):
                post_calls.append(dict(json or {}))
                if len(post_calls) == 1:
                    # Simulate order accepted upstream yet gateway returned 401 triggering token refresh
                    return httpx.Response(401, json={"errorMessage": "Invalid token"})
                raise AssertionError("Duplicate POST /orders must NOT be sent when GET /orders finds the order!")
            if method == "GET" and url.endswith("/orders"):
                get_calls.append(url)
                corr = post_calls[0]["correlationId"]
                return httpx.Response(
                    200,
                    json=[{"orderId": "ORD-EXISTING-77", "correlationId": corr, "orderStatus": "PENDING"}],
                )
            raise AssertionError(f"Unexpected HTTP call: {method} {url}")

    refreshed_cfg = replace(load_dhan_config(), access_token="tok-refreshed")

    with (
        patch("backend.brokers.dhan.get_dhan_http_client", return_value=FakeRefreshHttp()),
        patch("backend.brokers.dhan_auth.try_auto_refresh_totp", return_value=True),
        patch("backend.brokers.dhan.load_dhan_config", return_value=refreshed_cfg),
    ):
        res = asyncio.run(
            DhanClient().place_order(
                symbol="RELIANCE",
                security_id="2885",
                transaction_type="BUY",
                quantity=1,
                price=1500.0,
            )
        )

    assert len(post_calls) == 1
    assert len(get_calls) == 1
    assert res["orderId"] == "ORD-EXISTING-77"
