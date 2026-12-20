"""Task 7: L3 hard stop must run before L1/L2 and exits must not be blocked by L1/L2."""

from __future__ import annotations

from aquapro.protection import PositionIntel, evaluate_protection


def _base_ind() -> dict:
    return {
        "price": 88.0,
        "score": 40,
        "reversal_prob": 20,
        "rsi": {"value": 32},
        "signals": {"bull_pct": 35, "bearish": 6},
        "recommendation": "SELL",
        "trade_plan": {"rr_ratio": 1.0},
    }


def test_crash_exits_losing_position():
    intel = PositionIntel()
    pos = intel.classify("NHPC", avg_buy=100.0, qty=50, current_price=88.0)  # pp = -12%
    dec = evaluate_protection(
        "NHPC",
        _base_ind(),
        pos,
        {"regime": "BEAR", "nifty_change": -3.0},
        day_pnl_pct=-5.0,
        enforce_hard_stop=True,
        hard_stop_loss_pct=10.0,
    )
    assert dec["action"] == "SELL"
    assert dec["layer"] == "L3_HARD_STOP"


def test_l1_still_blocks_new_entry_in_crash():
    intel = PositionIntel()
    flat = intel.classify("NHPC", avg_buy=0.0, qty=0, current_price=88.0)
    ind = _base_ind()
    ind["recommendation"] = "STRONG_BUY"
    dec = evaluate_protection(
        "NHPC",
        ind,
        flat,
        {"regime": "BEAR", "nifty_change": -3.0},
        day_pnl_pct=-5.0,
        enforce_hard_stop=True,
        hard_stop_loss_pct=10.0,
    )
    assert dec["action"] == "WAIT"
    assert dec["layer"] == "L1_CIRCUIT_BREAKER"
