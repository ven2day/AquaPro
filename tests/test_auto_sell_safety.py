"""Task 12: Explicit dry_run, no PERCENT/100 default, LTP band, and fail-closed on /orders failure."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from tests._support import csrf_headers, fresh_test_client, login


@pytest.fixture()
def auto_sell_safety_env(tmp_path, monkeypatch):
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    monkeypatch.setenv("ATLASPRO_DHAN_CLIENT_ID", "1000001234")
    monkeypatch.setenv("ATLASPRO_DHAN_ACCESS_TOKEN", "test-token")
    monkeypatch.delenv("TRADINGAGENTS_AUTH_PASSWORD", raising=False)
    monkeypatch.delenv("TRADINGAGENTS_LOCAL_AUTH_SECRET", raising=False)
    monkeypatch.setenv("TRADINGAGENTS_ENV", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_MODE", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_SECRET", "test-auth-secret-not-for-production")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_USERNAME", "test-user")

    from backend.db import ensure_db

    ensure_db()
    return tmp_path


def test_execute_requires_explicit_dry_run(auto_sell_safety_env):
    import backend.app  # noqa: F401

    with fresh_test_client() as client:
        login(client)
        headers = csrf_headers(client)

        res = client.post("/api/dhan/auto-sell/execute", headers=headers, json={})
        assert res.status_code == 422

        # Create rule also rejects omitted qty_mode / qty_value (no silent PERCENT 100 default)
        bad_rule = client.post(
            "/api/dhan/auto-sell/rules",
            headers=headers,
            json={"symbol": "AVANTIFEED", "limit_price": 865.0},
        )
        assert bad_rule.status_code == 422


def test_dry_run_false_in_request_rejected_if_config_dry_run_true(auto_sell_safety_env, monkeypatch):
    monkeypatch.setenv("AQUAPRO_LIVE_ENABLED", "true")
    from backend.auto_sell import create_auto_sell_rule, save_auto_sell_config

    save_auto_sell_config({"dry_run": True})
    with patch("backend.auto_sell._fetch_symbol_ltp", return_value=860.0):
        create_auto_sell_rule(
            {"symbol": "AVANTIFEED", "qty_mode": "PERCENT", "qty_value": 50, "limit_price": 865.0}
        )

    mock_dhan = MagicMock()
    mock_dhan.get_holdings.return_value = [
        {"tradingSymbol": "AVANTIFEED", "securityId": "19536", "exchange": "NSE", "availableQty": 100, "dpQty": 100}
    ]
    mock_dhan.get_orders.return_value = []

    with fresh_test_client() as client, patch("backend.auto_sell.get_dhan_client", return_value=mock_dhan):
        login(client)
        headers = csrf_headers(client)
        res = client.post("/api/dhan/auto-sell/execute", headers=headers, json={"dry_run": False})

    assert res.status_code == 200
    body = res.json()
    assert body["dry_run"] is True
    assert body["counts"]["placed"] == 0
    assert body["counts"]["dry_run"] == 1
    assert mock_dhan.place_order.call_count == 0


def test_rule_rejects_wild_limit_price(auto_sell_safety_env):
    from backend.auto_sell import AutoSellValidationError, create_auto_sell_rule

    with patch("backend.auto_sell._fetch_symbol_ltp", return_value=100.0):
        with pytest.raises(AutoSellValidationError, match="LTP_BAND"):
            create_auto_sell_rule(
                {"symbol": "AVANTIFEED", "qty_mode": "PERCENT", "qty_value": 50, "limit_price": 200.0}
            )

        # Within default +/-5% band succeeds
        ok = create_auto_sell_rule(
            {"symbol": "AVANTIFEED", "qty_mode": "PERCENT", "qty_value": 50, "limit_price": 104.0}
        )
        assert ok["limit_price"] == 104.0


def test_live_read_failure_aborts(auto_sell_safety_env, monkeypatch):
    monkeypatch.setenv("AQUAPRO_LIVE_ENABLED", "true")
    from backend.auto_sell import create_auto_sell_rule, execute_auto_sell, save_auto_sell_config

    save_auto_sell_config({"dry_run": False})
    with patch("backend.auto_sell._fetch_symbol_ltp", return_value=860.0):
        create_auto_sell_rule(
            {"symbol": "AVANTIFEED", "qty_mode": "ALL", "qty_value": 100, "limit_price": 865.0}
        )

    mock_dhan = MagicMock()
    mock_dhan.get_holdings.return_value = [
        {"tradingSymbol": "AVANTIFEED", "securityId": "19536", "exchange": "NSE", "availableQty": 100, "dpQty": 100}
    ]
    mock_dhan.get_orders.side_effect = RuntimeError("Dhan /orders timeout")

    with patch("backend.auto_sell.get_dhan_client", return_value=mock_dhan):
        res = execute_auto_sell(dry_run=False)

    assert res["status"] == "aborted"
    assert res["reason"] == "live_order_read_failed"
    assert mock_dhan.place_order.call_count == 0
