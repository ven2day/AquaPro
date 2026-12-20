"""Tests for Task 0 global live-trading kill switch (AQUAPRO_LIVE_ENABLED)."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


@pytest.fixture()
def isolated_kill_env(tmp_path, monkeypatch):
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    monkeypatch.delenv("AQUAPRO_LIVE_ENABLED", raising=False)
    monkeypatch.setenv("ATLASPRO_DHAN_CLIENT_ID", "1000001234")
    monkeypatch.setenv("ATLASPRO_DHAN_ACCESS_TOKEN", "tok-test")
    monkeypatch.setenv("KITE_API_KEY", "kite_key")
    monkeypatch.setenv("KITE_ACCESS_TOKEN", "kite_tok")

    from backend.db import ensure_db

    ensure_db()
    return tmp_path


def test_default_off_blocks_dhan_place_order(isolated_kill_env):
    from backend.brokers.dhan import DhanClient

    client = DhanClient()
    with pytest.raises(RuntimeError, match="AQUAPRO_LIVE_ENABLED is false"):
        asyncio.run(client.place_order(symbol="RELIANCE", security_id="2885", transaction_type="SELL", quantity=1, price=1500.0))


def test_default_off_blocks_kite_place_order_and_gtt(isolated_kill_env):
    from backend.brokers.kite import KiteClient

    client = KiteClient()
    with pytest.raises(RuntimeError, match="AQUAPRO_LIVE_ENABLED is false"):
        asyncio.run(client.place_order(tradingsymbol="RELIANCE", transaction_type="SELL", quantity=1, price=1500.0))
    with pytest.raises(RuntimeError, match="AQUAPRO_LIVE_ENABLED is false"):
        asyncio.run(
            client.place_gtt_single_sell(tradingsymbol="RELIANCE", quantity=1, limit_price=1500.0, last_price=1450.0)
        )


def test_default_off_blocks_auto_sell_execute_live(isolated_kill_env):
    from backend.auto_sell import create_auto_sell_rule, execute_auto_sell, save_auto_sell_config

    save_auto_sell_config({"dry_run": False})
    create_auto_sell_rule(
        {"broker": "DHAN", "symbol": "RELIANCE", "qty_mode": "ALL", "qty_value": 100, "limit_price": 1500.0}
    )

    mock_client = MagicMock()
    mock_client.get_holdings.return_value = [
        {"tradingSymbol": "RELIANCE", "securityId": "2885", "exchange": "NSE", "availableQty": 5, "dpQty": 5}
    ]
    mock_client.get_orders.return_value = []

    with patch("backend.auto_sell.get_dhan_client", return_value=mock_client):
        with pytest.raises(RuntimeError, match="AQUAPRO_LIVE_ENABLED is false"):
            execute_auto_sell(dry_run=False)
    assert mock_client.place_order.call_count == 0


def test_flipping_env_to_true_unblocks_live_orders(isolated_kill_env, monkeypatch):
    monkeypatch.setenv("AQUAPRO_LIVE_ENABLED", "true")

    from backend.brokers.dhan import DhanClient
    from backend.brokers.kite import KiteClient

    d_resp = MagicMock(status_code=200)
    d_resp.json.return_value = {"orderId": "D-OK", "orderStatus": "TRANSIT"}
    d_http = MagicMock()
    d_http.request = AsyncMock(return_value=d_resp)

    with patch("backend.brokers.dhan.get_dhan_http_client", return_value=d_http):
        res_d = asyncio.run(
            DhanClient().place_order(symbol="RELIANCE", security_id="2885", transaction_type="SELL", quantity=1, price=1500.0)
        )
    assert res_d["orderId"] == "D-OK"

    k_resp = MagicMock(status_code=200)
    k_resp.json.return_value = {"status": "success", "data": {"order_id": "K-OK"}}
    k_http = MagicMock()
    k_http.post = AsyncMock(return_value=k_resp)

    with patch("backend.brokers.kite.get_kite_http_client", return_value=k_http):
        res_k = asyncio.run(KiteClient().place_order(tradingsymbol="RELIANCE", transaction_type="SELL", quantity=1, price=1500.0))
    assert res_k["order_id"] == "K-OK"
