"""Tests for DhanHQ v2 Full packet parsing, FootprintRecorder, and /api/footprint endpoints."""

from __future__ import annotations

import struct
from unittest.mock import patch

import pandas as pd


def _build_full_packet(
    seg: int = 1,
    sid: int = 2885,
    ltp: float = 1250.5,
    ltq: int = 10,
    ltt: int = 1767000000,
    atp: float = 1248.0,
    volume: int = 50000,
    sell_qty: int = 1000,
    buy_qty: int = 1500,
    oi: int = 0,
    open_p: float = 1240.0,
    close_p: float = 1235.0,
    high_p: float = 1255.0,
    low_p: float = 1238.0,
    bid_px: float = 1250.0,
    ask_px: float = 1250.5,
) -> bytes:
    head = struct.pack("<BHBI", 8, 162, seg, sid)
    core = struct.pack(
        "<fhifiiiiiiffff",
        ltp,
        ltq,
        ltt,
        atp,
        volume,
        sell_qty,
        buy_qty,
        oi,
        0,
        0,
        open_p,
        close_p,
        high_p,
        low_p,
    )
    # 5 x 20B depth entries
    depth = b""
    for i in range(5):
        depth += struct.pack(
            "<iihhff",
            100 + i * 10,
            120 + i * 10,
            5 + i,
            6 + i,
            bid_px - i * 0.5,
            ask_px + i * 0.5,
        )
    pkt = head + core + depth
    assert len(pkt) == 162
    return pkt


def test_parse_full_packet_162_bytes():
    from backend.brokers.dhan_live_feed import parse_market_message

    raw = _build_full_packet(ltp=1250.5, ltq=25, volume=100500, bid_px=1250.0, ask_px=1250.5)
    parsed = parse_market_message(raw)
    assert len(parsed) == 1
    p = parsed[0]
    assert p["type"] == "full"
    assert p["exchange_segment"] == "NSE_EQ"
    assert p["security_id"] == "2885"
    assert p["ltp"] == 1250.5
    assert p["ltq"] == 25
    assert p["volume"] == 100500
    assert p["best_bid"] == 1250.0
    assert p["best_ask"] == 1250.5
    assert len(p["depth"]) == 5
    assert p["depth"][4]["ask_price"] == 1252.5


def test_footprint_recorder_quote_rule_persistence_and_api(tmp_path, monkeypatch):
    from backend.db import ensure_db
    from backend.footprint import FootprintRecorder
    from tests._support import csrf_headers, fresh_test_client, login

    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    monkeypatch.delenv("TRADINGAGENTS_AUTH_PASSWORD", raising=False)
    monkeypatch.delenv("TRADINGAGENTS_LOCAL_AUTH_SECRET", raising=False)
    monkeypatch.setenv("TRADINGAGENTS_ENV", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_MODE", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_SECRET", "test-auth-secret-not-for-production")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_USERNAME", "test-user")

    ensure_db()
    rec = FootprintRecorder()
    base_ts = 1767000000

    # Baseline tick sets initial cumulative volume & day (marked as source="test" for market-closed tests)
    sample_depth = [
        {"bid_price": 1250.0, "bid_qty": 800, "bid_orders": 12, "ask_price": 1250.5, "ask_qty": 200, "ask_orders": 4},
        {"bid_price": 1249.5, "bid_qty": 500, "bid_orders": 8, "ask_price": 1251.0, "ask_qty": 300, "ask_orders": 6},
    ]
    rec.on_tick({"symbol": "RELIANCE", "ltp": 1250.0, "volume": 1000, "ltq": 10, "ltt": base_ts, "best_bid": 1249.5, "best_ask": 1250.5, "depth": sample_depth, "source": "test"})
    dom = rec.get_dom("RELIANCE")
    assert dom["liquidity_bias"] == "BUY WALL"
    assert dom["spread"] == 0.5
    assert dom["total_bid_qty"] == 1300
    assert dom["total_ask_qty"] == 500
    # Lift ask (aggressive BUY, +100 qty)
    rec.on_tick({"symbol": "RELIANCE", "ltp": 1250.5, "volume": 1100, "ltq": 100, "ltt": base_ts + 5, "best_bid": 1250.0, "best_ask": 1250.5, "source": "test"})
    # Hit bid (aggressive SELL, +40 qty)
    rec.on_tick({"symbol": "RELIANCE", "ltp": 1250.0, "volume": 1140, "ltq": 40, "ltt": base_ts + 10, "best_bid": 1250.0, "best_ask": 1250.5, "source": "test"})
    # After-hours REST snapshot replay MUST be ignored
    rec.on_tick({"symbol": "RELIANCE", "ltp": 1250.0, "volume": 1140, "ltq": 5, "ltt": base_ts + 30, "source": "dhan_rest"})
    # Flush to SQLite
    flushed = rec.flush()
    assert flushed == 3  # 1m, 5m, 15m

    empty_df = pd.DataFrame()
    with patch("backend.footprint.get_history", return_value=empty_df):
        out = rec.get_bars("RELIANCE", "5m", limit=20)
    assert out["symbol"] == "RELIANCE"
    assert len(out["footprint"]) == 1
    bar = out["footprint"][0]
    assert bar["askVol"] == 100.0
    assert bar["bidVol"] == 40.0
    assert bar["delta"] == 60.0
    assert bar["tradeCount"] == 2
    assert len(out["tape"]) == 2
    assert out["tape"][0]["side"] == "bid"
    assert out["tape"][1]["side"] == "ask"

    # Re-read from SQLite via a fresh recorder instance + API endpoints
    with fresh_test_client() as client:
        login(client)
        headers = csrf_headers(client)

        st = client.get("/api/footprint/status", headers=headers)
        assert st.status_code == 200
        assert st.json()["persisted_bars"] >= 3

        with patch("backend.footprint.get_history", return_value=empty_df):
            bars_res = client.get("/api/footprint/bars?symbol=RELIANCE&timeframe=5m", headers=headers)
        assert bars_res.status_code == 200
        b = bars_res.json()
        assert b["summary"]["total_ask_vol"] == 100.0
        assert b["summary"]["total_bid_vol"] == 40.0
        assert b["summary"]["total_delta"] == 60.0

        with patch("backend.brokers.dhan_live_feed.DhanLiveFeedHub.subscribe", return_value=["TCS"]):
            sub_res = client.post("/api/footprint/subscribe", json={"symbols": ["TCS"]}, headers=headers)
        assert sub_res.status_code == 200
        assert "TCS" in sub_res.json()["subscribed_symbols"]

        with patch("backend.brokers.dhan_live_feed.DhanLiveFeedHub.unsubscribe", return_value=None):
            unsub_res = client.post("/api/footprint/unsubscribe", json={"symbols": ["TCS"]}, headers=headers)
        assert unsub_res.status_code == 200
        assert "TCS" not in unsub_res.json()["subscribed_symbols"]

        sig_res = client.get("/api/footprint/signal?symbol=RELIANCE&timeframe=5m", headers=headers)
        assert sig_res.status_code == 200
        assert sig_res.json()["available"] is False  # only 1 bar, needs >=3 bars & >=500 shares


def test_compute_footprint_signal_bounds_and_meaning():
    from backend.footprint import compute_footprint_signal

    bars = [
        {
            "time": 1000, "open": 100.0, "high": 101.0, "low": 99.5, "close": 100.8,
            "volume": 600, "bidVol": 100, "askVol": 500, "delta": 400,
            "cells": [
                {"price": 99.5, "bidVol": 50, "askVol": 20},
                {"price": 100.0, "bidVol": 30, "askVol": 180},
                {"price": 100.5, "bidVol": 20, "askVol": 300},
            ],
        },
        {
            "time": 1300, "open": 100.8, "high": 102.0, "low": 100.5, "close": 101.9,
            "volume": 700, "bidVol": 150, "askVol": 550, "delta": 400,
            "cells": [
                {"price": 100.5, "bidVol": 50, "askVol": 50},
                {"price": 101.0, "bidVol": 60, "askVol": 220},
                {"price": 101.5, "bidVol": 40, "askVol": 280},
            ],
        },
        {
            "time": 1600, "open": 101.9, "high": 102.5, "low": 101.5, "close": 102.4,
            "volume": 800, "bidVol": 200, "askVol": 600, "delta": 400,
            "cells": [
                {"price": 101.5, "bidVol": 80, "askVol": 100},
                {"price": 102.0, "bidVol": 70, "askVol": 250},
                {"price": 102.5, "bidVol": 50, "askVol": 250},
            ],
        },
    ]
    res = compute_footprint_signal(bars)
    assert res["available"] is True
    assert res["signal"] in ("BUY", "STRONG BUY")
    assert 0.0 < res["score_adjustment"] <= 0.75
    assert res["poc"] is not None and res["vah"] is not None and res["val"] is not None
    assert res["buy_imbalances"] >= 2
    assert len(res["bullets"]) >= 2
