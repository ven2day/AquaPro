"""Task 9: Short position classification, BUY blocking on shorts, and SELL blocking on unheld symbols."""

from __future__ import annotations

import logging
import tempfile
from unittest.mock import patch

import pytest

from aquapro.protection import PositionIntel, evaluate_protection


def test_short_classified_as_short():
    intel = PositionIntel()
    pos = intel.classify("RELIANCE", avg_buy=100.0, qty=-10, current_price=90.0)
    assert pos["category"] == "SHORT"
    assert pos["pnl_pct"] == 10.0
    assert pos["pnl_inr"] == 100.0

    # New BUY / entry signals must be blocked while SHORT
    ind_buy = {
        "price": 90.0,
        "score": 82,
        "reversal_prob": 20,
        "rsi": {"value": 55},
        "signals": {"bull_pct": 85, "bearish": 1},
        "recommendation": "STRONG_BUY",
        "trade_plan": {"rr_ratio": 2.2},
    }
    dec_l7 = evaluate_protection("RELIANCE", ind_buy, pos, {"regime": "BULL"})
    assert dec_l7["action"] != "BUY"

    dec_ai = evaluate_protection(
        "RELIANCE",
        {**ind_buy, "recommendation": "HOLD"},
        pos,
        {"regime": "BULL"},
        ai_consensus={"action": "BUY", "confidence": 90, "reasons": ["Breakout"]},
    )
    assert dec_ai["action"] != "BUY"


def test_l8_ai_sell_on_no_position_becomes_wait():
    intel = PositionIntel()
    flat = intel.classify("TCS", avg_buy=0.0, qty=0, current_price=3800.0)
    assert flat["category"] == "NO_POSITION"

    ind = {
        "price": 3800.0,
        "score": 45,
        "reversal_prob": 10,
        "rsi": {"value": 45},
        "signals": {"bull_pct": 40, "bearish": 4},
        "recommendation": "HOLD",
        "trade_plan": {"rr_ratio": 1.0},
    }
    dec = evaluate_protection(
        "TCS",
        ind,
        flat,
        {"regime": "SIDEWAYS"},
        ai_consensus={"action": "SELL", "confidence": 85, "reasons": ["Weakness"]},
    )
    assert dec["action"] == "WAIT"
    assert "no_position_cannot_sell" in dec["reason"]


def test_auto_sell_skips_unheld_symbol(monkeypatch, caplog):
    with tempfile.TemporaryDirectory() as tmp:
        monkeypatch.setenv("AQUAPRO_HOME", tmp)
        monkeypatch.setenv("TRADINGAGENTS_HOME", tmp)

        from backend.auto_sell import create_auto_sell_rule, execute_auto_sell
        from backend.db import ensure_db

        ensure_db()
        create_auto_sell_rule(
            {
                "broker": "DHAN",
                "symbol": "XYZ",
                "qty_mode": "PERCENT",
                "qty_value": 50.0,
                "limit_price": 500.0,
                "order_timing": "MARKET_OPEN_DAY",
            }
        )

        class FakeDhan:
            async def get_holdings(self):
                return [{"tradingSymbol": "RELIANCE", "securityId": "2885", "exchange": "NSE", "availableQty": 10}]

            async def get_orders(self):
                return []

            async def place_order(self, **kwargs):
                raise AssertionError("place_order should never be called for unheld symbol")

        caplog.set_level(logging.INFO, logger="aquapro.auto_sell")
        with (
            patch("backend.auto_sell.get_dhan_client", return_value=FakeDhan()),
            patch("backend.auto_sell.ensure_dhan_token_fresh", return_value=True),
            patch("backend.auto_sell.get_dhan_status", return_value={"can_auto_refresh": False}),
        ):
            res = execute_auto_sell(dry_run=True, broker_filter="DHAN")

        assert res["counts"]["skipped"] == 1
        assert len(res["results"]) == 1
        rec = res["results"][0]
        assert rec["status"] == "SKIPPED_NO_HOLDING"
        assert "skipped: not_held" in rec["message"]
        assert any("skipped: not_held" in r.message for r in caplog.records)
