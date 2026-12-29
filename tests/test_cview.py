"""Unit tests for ChartDesk (/cview) binary DhanHQ v2 packet parser and CRUD routes."""

from __future__ import annotations

import struct

from backend.brokers.dhan_live_feed import (
    DISCONNECT_PACKET,
    PREV_CLOSE_PACKET,
    QUOTE_FMT,
    QUOTE_PACKET,
    TICKER_FMT,
    TICKER_PACKET,
    parse_market_message,
)
from tests._support import csrf_headers, fresh_test_client, login


def test_parse_quote_and_ticker_concatenated_packets() -> None:
    quote_bytes = struct.pack(
        QUOTE_FMT,
        QUOTE_PACKET,
        50,
        1,        # NSE_EQ
        1333,     # HDFCBANK
        1654.25,  # ltp
        12,       # ltq
        1760000000,
        1650.5,   # atp
        250000,   # volume
        45000,    # sell_qty
        65000,    # buy_qty
        1640.0,   # open
        1645.0,   # close
        1660.0,   # high
        1638.5,   # low
    )
    ticker_bytes = struct.pack(TICKER_FMT, TICKER_PACKET, 16, 1, 2885, 1295.5, 1760000010)
    prev_bytes = struct.pack("<BHBiff", PREV_CLOSE_PACKET, 16, 1, 2885, 1280.0, 0.0)
    disc_bytes = struct.pack("<BHBIH", DISCONNECT_PACKET, 10, 1, 2885, 807)

    pkts = parse_market_message(quote_bytes + ticker_bytes + prev_bytes + disc_bytes)
    assert len(pkts) == 4
    assert pkts[0]["type"] == "quote"
    assert pkts[0]["security_id"] == "1333"
    assert pkts[0]["ltp"] == 1654.25
    assert pkts[0]["buy_qty"] == 65000
    assert pkts[0]["sell_qty"] == 45000
    assert pkts[1]["type"] == "ticker"
    assert pkts[1]["ltp"] == 1295.5
    assert pkts[2]["type"] == "prev_close"
    assert pkts[2]["prev_close"] == 1280.0
    assert pkts[3]["type"] == "disconnect"
    assert pkts[3]["error_code"] == 807


def test_cview_drawings_alerts_journal_layouts_crud(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.delenv("TRADINGAGENTS_AUTH_PASSWORD", raising=False)
    monkeypatch.delenv("TRADINGAGENTS_LOCAL_AUTH_SECRET", raising=False)
    monkeypatch.setenv("TRADINGAGENTS_ENV", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_MODE", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_SECRET", "test-auth-secret-not-for-production")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_USERNAME", "test-user")
    from backend.db import ensure_db

    ensure_db()
    with fresh_test_client() as client:
        login(client)
        headers = csrf_headers(client)

        # Drawings CRUD
        r = client.post(
            "/api/cview/drawings/RELIANCE.NS",
            json={"tool": "trend", "data": {"p1": {"time": 100, "price": 1200}, "p2": {"time": 200, "price": 1260}}, "color": "#10b981", "label": "Up"},
            headers=headers,
        )
        assert r.status_code == 200, r.text
        did = r.json()["id"]
        listed = client.get("/api/cview/drawings/RELIANCE", headers=headers).json()["drawings"]
        assert len(listed) == 1 and listed[0]["id"] == did and listed[0]["tool"] == "trend"
        assert client.delete(f"/api/cview/drawings/RELIANCE/{did}", headers=headers).status_code == 200
        assert client.get("/api/cview/drawings/RELIANCE", headers=headers).json()["drawings"] == []

        # Alerts CRUD
        ra = client.post(
            "/api/cview/alerts",
            json={"symbol": "TCS", "condition": "ABOVE", "target_price": 4100.0, "note": "Breakout"},
            headers=headers,
        )
        assert ra.status_code == 200, ra.text
        aid = ra.json()["alert"]["id"]
        assert len(client.get("/api/cview/alerts", headers=headers).json()["alerts"]) == 1
        assert client.patch(f"/api/cview/alerts/{aid}", json={"active": False}, headers=headers).status_code == 200
        assert client.delete(f"/api/cview/alerts/{aid}", headers=headers).status_code == 200

        # Journal CRUD
        rj = client.post(
            "/api/cview/journal",
            json={"symbol": "INFY", "side": "BUY", "entry_price": 1800, "exit_price": 1860, "qty": 10, "tag": "OB", "notes": "Clean"},
            headers=headers,
        )
        assert rj.status_code == 200, rj.text
        jid = rj.json()["entry"]["id"]
        assert len(client.get("/api/cview/journal", headers=headers).json()["entries"]) == 1
        assert client.delete(f"/api/cview/journal/{jid}", headers=headers).status_code == 200

        # Layouts CRUD
        rl = client.post(
            "/api/cview/layouts",
            json={"name": "Quad Intraday", "layout": {"mode": "4", "panes": []}},
            headers=headers,
        )
        assert rl.status_code == 200, rl.text
        lid = rl.json()["layout"]["id"]
        assert len(client.get("/api/cview/layouts", headers=headers).json()["layouts"]) == 1
        assert client.delete(f"/api/cview/layouts/{lid}", headers=headers).status_code == 200
