"""Task 14: Remove live-order side effect from GET /api/kite/callback; require auth + CSRF on POST execute-pending."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from tests._support import csrf_headers, fresh_test_client, login


@pytest.fixture()
def kite_cb_env(tmp_path, monkeypatch):
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    monkeypatch.setenv("KITE_API_KEY", "kite_key")
    monkeypatch.setenv("KITE_API_SECRET", "kite_secret")
    monkeypatch.setenv("AQUAPRO_LIVE_ENABLED", "true")
    monkeypatch.delenv("TRADINGAGENTS_AUTH_PASSWORD", raising=False)
    monkeypatch.delenv("TRADINGAGENTS_LOCAL_AUTH_SECRET", raising=False)
    monkeypatch.setenv("TRADINGAGENTS_ENV", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_MODE", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_SECRET", "test-auth-secret-not-for-production")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_USERNAME", "test-user")

    from backend.db import ensure_db

    ensure_db()
    return tmp_path


def test_get_callback_does_not_place_orders(kite_cb_env):
    mock_kite = MagicMock()
    with (
        patch("backend.routers.kite.exchange_kite_request_token", return_value={"access_token": "tok_ok"}),
        patch("backend.routers.kite.sync_positions_from_kite", return_value={"synced_count": 2}),
        patch("backend.auto_sell.execute_pending_kite_on_login") as mock_pending,
        patch("backend.auto_sell.get_kite_client", return_value=mock_kite),
    ):
        with fresh_test_client() as client:
            login(client)
            res = client.get("/api/kite/callback?status=success&request_token=req_123", follow_redirects=False)

    assert res.status_code == 302
    assert "kite=connected" in res.headers["location"]
    assert mock_pending.call_count == 0
    assert mock_kite.place_order.call_count == 0


def test_post_execute_pending_requires_auth(kite_cb_env):
    with fresh_test_client() as client:
        # 1. Unauthenticated -> 401
        no_auth = client.post("/api/kite/execute-pending", json={})
        assert no_auth.status_code == 401

        # 2. Logged in, missing CSRF -> 403
        login(client)
        no_csrf = client.post("/api/kite/execute-pending", json={})
        assert no_csrf.status_code == 403

        # 3. Authenticated + CSRF -> 200 and executes pending hook
        with patch("backend.auto_sell.execute_pending_kite_on_login", return_value={"placed": 0}) as mock_exec:
            ok = client.post("/api/kite/execute-pending", headers=csrf_headers(client), json={})

    assert ok.status_code == 200
    assert ok.json()["status"] == "ok"
    assert mock_exec.call_count == 1
