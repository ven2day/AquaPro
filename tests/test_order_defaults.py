"""Task 11: Require explicit transaction_type and strict Kite exchange validation."""

from __future__ import annotations

import asyncio

import pytest


@pytest.fixture()
def live_enabled(tmp_path, monkeypatch):
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    monkeypatch.setenv("AQUAPRO_LIVE_ENABLED", "true")
    monkeypatch.setenv("ATLASPRO_DHAN_CLIENT_ID", "1000001234")
    monkeypatch.setenv("ATLASPRO_DHAN_ACCESS_TOKEN", "tok-test")
    monkeypatch.setenv("KITE_API_KEY", "kite_key")
    monkeypatch.setenv("KITE_ACCESS_TOKEN", "kite_tok")

    from backend.db import ensure_db

    ensure_db()
    return tmp_path


def test_place_order_requires_transaction_type(live_enabled):
    from backend.brokers.dhan import DhanClient
    from backend.brokers.kite import KiteClient

    dhan = DhanClient()
    kite = KiteClient()

    with pytest.raises(TypeError):
        asyncio.run(dhan.place_order(symbol="RELIANCE", security_id="2885", quantity=1, price=1500.0))

    with pytest.raises(TypeError):
        asyncio.run(kite.place_order(tradingsymbol="RELIANCE", quantity=1, price=1500.0))

    with pytest.raises(ValueError, match="transaction_type is required"):
        asyncio.run(dhan.place_order(symbol="RELIANCE", security_id="2885", transaction_type="", quantity=1, price=1500.0))

    with pytest.raises(ValueError, match="transaction_type is required"):
        asyncio.run(kite.place_order(tradingsymbol="RELIANCE", transaction_type="", quantity=1, price=1500.0))


def test_place_order_rejects_invalid_side(live_enabled):
    from backend.brokers.dhan import DhanClient
    from backend.brokers.kite import KiteClient

    with pytest.raises(ValueError, match="transaction_type is required"):
        asyncio.run(
            DhanClient().place_order(
                symbol="RELIANCE",
                security_id="2885",
                transaction_type="BUY SOME",
                quantity=1,
                price=1500.0,
            )
        )

    with pytest.raises(ValueError, match="transaction_type is required"):
        asyncio.run(
            KiteClient().place_order(
                tradingsymbol="RELIANCE",
                transaction_type="BUY SOME",
                quantity=1,
                price=1500.0,
            )
        )


def test_kite_rejects_nfo(live_enabled):
    from backend.brokers.kite import KiteClient

    with pytest.raises(ValueError, match="Unsupported exchange"):
        asyncio.run(
            KiteClient().place_order(
                tradingsymbol="NIFTY26DECFUT",
                exchange="NFO",
                transaction_type="SELL",
                quantity=1,
                price=24000.0,
            )
        )

    with pytest.raises(ValueError, match="Unsupported exchange"):
        asyncio.run(
            KiteClient().place_gtt_single_sell(
                tradingsymbol="GOLD",
                exchange="MCX",
                quantity=1,
                limit_price=70000.0,
                last_price=69000.0,
            )
        )
