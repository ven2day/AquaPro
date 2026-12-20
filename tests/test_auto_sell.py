"""Tests for Dhan automated daily sell orders (rules, allocation, scheduler, API)."""

from __future__ import annotations

import tempfile
from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest


@pytest.fixture()
def auto_sell_env(monkeypatch):
    with tempfile.TemporaryDirectory() as tmp:
        monkeypatch.setenv("AQUAPRO_HOME", tmp)
        monkeypatch.setenv("TRADINGAGENTS_HOME", tmp)
        monkeypatch.setenv("ATLASPRO_DHAN_CLIENT_ID", "1000001234")
        monkeypatch.setenv("ATLASPRO_DHAN_ACCESS_TOKEN", "jwt-secret-token-9999")
        monkeypatch.setenv("ATLASPRO_DHAN_PIN", "123456")
        monkeypatch.setenv("ATLASPRO_DHAN_TOTP_SECRET", "JBSWY3DPEHPK3PXP")
        monkeypatch.delenv("AQUAPRO_LIVE_ENABLED", raising=False)

        from backend.db import ensure_db
        from backend.brokers.dhan_instruments import DhanInstrument, register_instruments
        from backend.market_cache import clear_cache

        clear_cache()
        ensure_db()
        register_instruments(
            [
                DhanInstrument("AVANTIFEED", "19536", "NSE_EQ", "EQUITY", "Avanti Feeds Ltd", tick_size=0.05),
                DhanInstrument("RELIANCE", "2885", "NSE_EQ", "EQUITY", "Reliance Industries", tick_size=0.05),
            ]
        )
        yield tmp


def test_round_to_tick_and_place_order_no_retry(auto_sell_env, monkeypatch):
    monkeypatch.setenv("AQUAPRO_LIVE_ENABLED", "true")
    import asyncio
    from unittest.mock import AsyncMock

    from backend.brokers.dhan import DhanApiError, DhanClient
    from backend.brokers.dhan_instruments import round_to_tick

    assert round_to_tick(865.03, 0.05) == 865.05
    assert round_to_tick(865.02, 0.05) == 865.0

    client = DhanClient()
    mock_http = MagicMock()
    # Timeout on POST /orders must NOT retry (prevents duplicate live orders)
    mock_http.request = AsyncMock(side_effect=TimeoutError("read timed out"))
    with patch("backend.brokers.dhan.get_dhan_http_client", return_value=mock_http):
        with pytest.raises(DhanApiError):
            asyncio.run(client.place_order(symbol="AVANTIFEED", transaction_type="SELL", quantity=10, price=865.03))
        assert mock_http.request.call_count == 1

        # Normal success payload formatting
        ok_resp = MagicMock()
        ok_resp.status_code = 200
        ok_resp.json.return_value = {"orderId": "ORD-123", "orderStatus": "TRANSIT"}
        mock_http.request = AsyncMock(return_value=ok_resp)
        res = asyncio.run(
            client.place_order(
                symbol="AVANTIFEED",
                transaction_type="SELL",
                quantity=25,
                price=865.03,
                correlation_id="ap_as_1_20261217",
            )
        )
        assert res["orderId"] == "ORD-123"
        sent_json = mock_http.request.call_args.kwargs["json"]
        assert sent_json["transactionType"] == "SELL"
        assert sent_json["productType"] == "CNC"
        assert sent_json["orderType"] == "LIMIT"
        assert sent_json["validity"] == "DAY"
        assert sent_json["securityId"] == "19536"
        assert sent_json["quantity"] == 25
        assert sent_json["price"] == 865.05


def test_sequential_percentage_allocation_and_duplicate_guard(auto_sell_env, monkeypatch):
    monkeypatch.setenv("AQUAPRO_LIVE_ENABLED", "true")
    from backend.auto_sell import create_auto_sell_rule, execute_auto_sell, get_auto_sell_overview, save_auto_sell_config

    save_auto_sell_config({"dry_run": False})

    r1 = create_auto_sell_rule(
        {"symbol": "AVANTIFEED", "qty_mode": "PERCENT", "qty_value": 50, "limit_price": 865, "priority": 10}
    )
    r2 = create_auto_sell_rule(
        {"symbol": "AVANTIFEED", "qty_mode": "PERCENT", "qty_value": 90, "limit_price": 900, "priority": 20}
    )

    holdings = [
        {
            "tradingSymbol": "AVANTIFEED",
            "securityId": "19536",
            "exchange": "NSE",
            "isin": "INE871C01038",
            "availableQty": 100,
            "dpQty": 100,
            "t1Qty": 20,  # Unsettled shares must be excluded
            "totalQty": 120,
            "avgCostPrice": 700.0,
            "lastTradedPrice": 840.0,
        }
    ]
    orders_book: list[dict] = []

    mock_client = MagicMock()
    mock_client.get_holdings.side_effect = lambda: holdings
    mock_client.get_orders.side_effect = lambda: orders_book

    def fake_place_order(**kwargs):
        oid = f"ORD-{len(orders_book) + 1}"
        orders_book.append(
            {
                "orderId": oid,
                "correlationId": kwargs.get("correlation_id"),
                "tradingSymbol": kwargs["symbol"],
                "exchangeSegment": kwargs["exchange_segment"],
                "securityId": kwargs["security_id"],
                "transactionType": "SELL",
                "productType": "CNC",
                "orderType": "LIMIT",
                "orderStatus": "PENDING",
                "quantity": kwargs["quantity"],
                "remainingQuantity": kwargs["quantity"],
                "filledQty": 0,
                "price": kwargs["price"],
                "afterMarketOrder": False,
            }
        )
        return {"orderId": oid, "orderStatus": "TRANSIT"}

    mock_client.place_order.side_effect = fake_place_order

    with patch("backend.auto_sell.get_dhan_client", return_value=mock_client):
        # 1. Dry-run verification: 50% of 100 = 50; then 90% of remaining 50 = 45 (total 95 <= 100)
        dry_res = execute_auto_sell(dry_run=True)
        assert dry_res["counts"]["dry_run"] == 2
        assert [x["calculated_qty"] for x in dry_res["results"]] == [50, 45]
        assert mock_client.place_order.call_count == 0

        # 2. Live execution places both orders
        live_res = execute_auto_sell(dry_run=False)
        assert live_res["counts"]["placed"] == 2
        assert [x["calculated_qty"] for x in live_res["results"]] == [50, 45]
        assert [x["dhan_order_id"] for x in live_res["results"]] == ["ORD-1", "ORD-2"]

        # 3. Re-running same day skips both as duplicates (0 extra orders placed)
        dup_res = execute_auto_sell(dry_run=False)
        assert dup_res["counts"]["placed"] == 0
        assert dup_res["counts"]["skipped"] == 2
        assert all(x["status"] == "SKIPPED_DUPLICATE" for x in dup_res["results"])

        # 4. Adding a 3rd rule (ALL @ 920) caps to the remaining 5 unallocated shares
        r3 = create_auto_sell_rule(
            {"symbol": "AVANTIFEED", "qty_mode": "ALL", "qty_value": 100, "limit_price": 920, "priority": 30}
        )
        ov = get_auto_sell_overview(live=True)
        r3_prev = next(p for p in ov["preview"] if p["rule_id"] == r3["id"])
        assert r3_prev["calculated_qty"] == 5
        assert r3_prev["action"] == "READY"
        assert r1["id"] != r2["id"]


def test_edis_error_classification(auto_sell_env, monkeypatch):
    monkeypatch.setenv("AQUAPRO_LIVE_ENABLED", "true")
    from backend.auto_sell import create_auto_sell_rule, execute_auto_sell, save_auto_sell_config
    from backend.brokers.dhan import DhanApiError

    save_auto_sell_config({"dry_run": False})

    create_auto_sell_rule({"symbol": "RELIANCE", "qty_mode": "ALL", "qty_value": 100, "limit_price": 1500})

    mock_client = MagicMock()
    mock_client.get_holdings.return_value = [
        {"tradingSymbol": "RELIANCE", "securityId": "2885", "exchange": "NSE", "availableQty": 10, "dpQty": 10}
    ]
    mock_client.get_orders.return_value = []
    mock_client.place_order.side_effect = DhanApiError("Dhan API error 400 (/orders): CDSL eDIS TPIN authorization required")

    with patch("backend.auto_sell.get_dhan_client", return_value=mock_client):
        res = execute_auto_sell(dry_run=False)
        assert res["counts"]["needs_edis"] == 1
        assert res["results"][0]["status"] == "SKIPPED_NEEDS_EDIS"


def test_scheduler_tick_respects_trading_day_and_runs_once(auto_sell_env):
    from tradingagents.utils.market_calendar import IST
    from backend.auto_sell import _RUNTIME_STATUS, _scheduler_tick, create_auto_sell_rule, save_auto_sell_config

    create_auto_sell_rule(
        {
            "symbol": "AVANTIFEED",
            "qty_mode": "ALL",
            "qty_value": 100,
            "limit_price": 865,
            "order_timing": "MARKET_OPEN_DAY",
        }
    )
    save_auto_sell_config({"enabled": True, "dry_run": True, "execution_time_ist": "09:15:15"})

    with patch("backend.auto_sell.execute_auto_sell") as mock_exec, patch(
        "backend.auto_sell.ensure_dhan_token_fresh"
    ) as mock_refresh:
        # Saturday -> skipped completely
        sat = IST.localize(datetime(2026, 12, 19, 9, 20, 0))
        _scheduler_tick(now_ist=sat)
        assert mock_exec.call_count == 0

        # Thursday 09:10 IST -> preflight auth runs, but NOT order execution yet
        thu_pre = IST.localize(datetime(2026, 12, 17, 9, 10, 0))
        _scheduler_tick(now_ist=thu_pre)
        assert mock_refresh.call_count == 1
        assert mock_exec.call_count == 0

        # Thursday 09:15:20 IST -> executes once
        thu_open = IST.localize(datetime(2026, 12, 17, 9, 15, 20))
        _RUNTIME_STATUS["last_run_market_date"] = None
        mock_exec.side_effect = lambda **kw: _RUNTIME_STATUS.__setitem__("last_run_market_date", "2026-12-17") or {}
        _scheduler_tick(now_ist=thu_open)
        assert mock_exec.call_count == 1

        # Same day 09:20 IST -> does not re-execute
        thu_later = IST.localize(datetime(2026, 12, 17, 9, 20, 0))
        _scheduler_tick(now_ist=thu_later)
        assert mock_exec.call_count == 1


def test_existing_open_order_caps_remaining_shares(auto_sell_env):
    from backend.auto_sell import create_auto_sell_rule, execute_auto_sell

    create_auto_sell_rule({"symbol": "AVANTIFEED", "qty_mode": "ALL", "qty_value": 100, "limit_price": 875})

    mock_client = MagicMock()
    mock_client.get_holdings.return_value = [
        {"tradingSymbol": "AVANTIFEED", "securityId": "19536", "exchange": "NSE", "availableQty": 100, "dpQty": 100}
    ]
    # Existing manual open sell order of 60 shares at another price
    mock_client.get_orders.return_value = [
        {
            "orderId": "MANUAL-60",
            "tradingSymbol": "AVANTIFEED",
            "exchangeSegment": "NSE_EQ",
            "transactionType": "SELL",
            "productType": "CNC",
            "orderStatus": "PENDING",
            "quantity": 60,
            "remainingQuantity": 60,
            "price": 890.0,
        }
    ]

    with patch("backend.auto_sell.get_dhan_client", return_value=mock_client):
        res = execute_auto_sell(dry_run=True)
        assert res["results"][0]["calculated_qty"] == 40


def test_auto_sell_api_routes(auto_sell_env, monkeypatch):
    import backend.app  # noqa: F401 - load_dotenv before test env override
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

        # Create rule
        resp = client.post(
            "/api/dhan/auto-sell/rules",
            headers=headers,
            json={
                "symbol": "AVANTIFEED",
                "qty_mode": "PERCENT",
                "qty_value": 50,
                "limit_price": 865.03,
                "order_timing": "MARKET_OPEN_DAY",
                "priority": 10,
            },
        )
        assert resp.status_code == 200
        rule = resp.json()["rule"]
        assert rule["symbol"] == "AVANTIFEED"
        assert rule["limit_price"] == 865.05

        # Update config
        cfg_resp = client.post(
            "/api/dhan/auto-sell/config",
            headers=headers,
            json={"enabled": True, "dry_run": True, "execution_time_ist": "09:16:00"},
        )
        assert cfg_resp.status_code == 200
        assert cfg_resp.json()["config"]["execution_time_ist"] == "09:16:00"

        # Overview offline
        ov = client.get("/api/dhan/auto-sell/overview?live=false", headers=headers)
        assert ov.status_code == 200
        assert len(ov.json()["rules"]) == 1

        # Dry-run execute via HTTP endpoint
        with patch(
            "backend.brokers.dhan.DhanClient.get_holdings",
            return_value=[{"tradingSymbol": "AVANTIFEED", "exchange": "NSE", "availableQty": 40, "dpQty": 40}],
        ), patch("backend.brokers.dhan.DhanClient.get_orders", return_value=[]):
            ex = client.post("/api/dhan/auto-sell/execute", headers=headers, json={"dry_run": True})
            assert ex.status_code == 200
            assert ex.json()["dry_run"] is True
            assert ex.json()["results"][0]["calculated_qty"] == 20

        # Delete rule
        del_resp = client.delete(f"/api/dhan/auto-sell/rules/{rule['id']}", headers=headers)
        assert del_resp.status_code == 200
        assert del_resp.json()["deleted"] is True


def test_kite_auto_sell_day_and_gtt_modes(auto_sell_env, monkeypatch):
    monkeypatch.setenv("AQUAPRO_LIVE_ENABLED", "true")
    from backend.auto_sell import cancel_auto_sell_order, create_auto_sell_rule, execute_auto_sell, save_auto_sell_config

    save_auto_sell_config({"dry_run": False})

    r_day = create_auto_sell_rule(
        {
            "broker": "KITE",
            "symbol": "AVANTIFEED",
            "qty_mode": "PERCENT",
            "qty_value": 50,
            "limit_price": 865,
            "order_timing": "MARKET_OPEN_DAY",
            "priority": 10,
        }
    )
    r_gtt = create_auto_sell_rule(
        {
            "broker": "KITE",
            "symbol": "AVANTIFEED",
            "qty_mode": "PERCENT",
            "qty_value": 90,
            "limit_price": 910,
            "order_timing": "GTT",
            "priority": 20,
        }
    )
    assert r_day["broker"] == "KITE"
    assert r_gtt["order_timing"] == "GTT"

    mock_kite = MagicMock()
    mock_kite.get_holdings.return_value = [
        {
            "tradingsymbol": "AVANTIFEED",
            "exchange": "NSE",
            "quantity": 100,
            "t1_quantity": 10,
            "collateral_quantity": 0,
            "used_quantity": 0,
            "average_price": 750.0,
            "last_price": 845.0,
        }
    ]
    kite_orders: list[dict] = []
    kite_gtts: list[dict] = []
    mock_kite.get_orders.side_effect = lambda: kite_orders
    mock_kite.get_gtt_triggers.side_effect = lambda: kite_gtts

    def fake_place_order(**kwargs):
        oid = f"KORD-{len(kite_orders) + 1}"
        kite_orders.append(
            {
                "order_id": oid,
                "tag": kwargs.get("tag"),
                "tradingsymbol": kwargs["tradingsymbol"],
                "exchange": kwargs["exchange"],
                "transaction_type": "SELL",
                "product": "CNC",
                "status": "OPEN",
                "quantity": kwargs["quantity"],
                "pending_quantity": kwargs["quantity"],
                "filled_quantity": 0,
                "price": kwargs["price"],
                "variety": kwargs.get("variety", "regular"),
            }
        )
        return {"order_id": oid}

    def fake_place_gtt(**kwargs):
        tid = 700 + len(kite_gtts) + 1
        kite_gtts.append(
            {
                "id": tid,
                "status": "active",
                "condition": {"exchange": kwargs["exchange"], "tradingsymbol": kwargs["tradingsymbol"]},
                "orders": [
                    {
                        "exchange": kwargs["exchange"],
                        "tradingsymbol": kwargs["tradingsymbol"],
                        "transaction_type": "SELL",
                        "quantity": kwargs["quantity"],
                        "product": "CNC",
                        "price": kwargs["limit_price"],
                    }
                ],
            }
        )
        return {"trigger_id": tid}

    mock_kite.place_order.side_effect = fake_place_order
    mock_kite.place_gtt_single_sell.side_effect = fake_place_gtt

    with patch("backend.auto_sell.get_kite_client", return_value=mock_kite):
        res = execute_auto_sell(dry_run=False, broker_filter="KITE")
        assert res["counts"]["placed"] == 2
        assert [x["calculated_qty"] for x in res["results"]] == [50, 45]
        assert res["results"][0]["dhan_order_id"] == "KORD-1"
        assert res["results"][1]["dhan_order_id"] == "GTT-701"

        # Second run detects both active regular order and active GTT as duplicates
        dup = execute_auto_sell(dry_run=False, broker_filter="KITE")
        assert dup["counts"]["placed"] == 0
        assert dup["counts"]["skipped"] == 2

        # Cancel GTT delegates cleanly
        cancel_auto_sell_order("GTT-701", broker="KITE")
        mock_kite.cancel_gtt.assert_called_once_with("701")
