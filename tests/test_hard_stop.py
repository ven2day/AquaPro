"""Task 8: Default enforce_hard_stop=True, 2x ATR vs -10% stop, and NaN HALT guard."""

from __future__ import annotations

from aquapro.protection import PositionIntel, evaluate_protection


def _ind() -> dict:
    return {
        "price": 90.0,
        "score": 45,
        "reversal_prob": 65,
        "rsi": {"value": 30},
        "signals": {"bull_pct": 40, "bearish": 5},
        "recommendation": "HOLD",
        "trade_plan": {"rr_ratio": 1.0},
    }


def test_enforce_default_true():
    intel = PositionIntel()
    pos = intel.classify("NHPC", avg_buy=100.0, qty=20, current_price=88.0)  # -12%
    dec = evaluate_protection("NHPC", _ind(), pos, {"regime": "BEAR", "nifty_change": -0.2})
    assert dec["action"] == "SELL"
    assert dec["layer"] == "L3_HARD_STOP"


def test_atr_stop_tighter_than_10pct():
    intel = PositionIntel()
    # ATR = 3.0 on avg_buy=100 -> 2x ATR stop = -6%; current drawdown = -7% triggers at -6%, not -10%
    pos = intel.classify("NHPC", avg_buy=100.0, qty=20, current_price=93.0)
    dec = evaluate_protection("NHPC", _ind(), pos, {"regime": "SIDEWAYS"}, atr=3.0)
    assert dec["action"] == "SELL"
    assert dec["layer"] == "L3_HARD_STOP"

    # At -5% (above -6% ATR stop), hard stop does NOT fire
    safe_pos = intel.classify("NHPC", avg_buy=100.0, qty=20, current_price=95.0)
    ind_safe = _ind()
    ind_safe["reversal_prob"] = 10
    dec_safe = evaluate_protection("NHPC", ind_safe, safe_pos, {"regime": "SIDEWAYS"}, atr=3.0)
    assert dec_safe["layer"] != "L3_HARD_STOP"


def test_atr_stop_looser_than_10pct():
    intel = PositionIntel()
    # ATR = 7.5 on avg_buy=100 -> 2x ATR stop = -15%; -10% cap binds tighter!
    ind_calm = _ind()
    ind_calm["reversal_prob"] = 10

    pos_9 = intel.classify("NHPC", avg_buy=100.0, qty=20, current_price=91.0)  # -9% -> inside -10%
    dec_9 = evaluate_protection("NHPC", ind_calm, pos_9, {"regime": "SIDEWAYS"}, atr=7.5)
    assert dec_9["layer"] != "L3_HARD_STOP"

    pos_11 = intel.classify("NHPC", avg_buy=100.0, qty=20, current_price=89.0)  # -11% -> triggers -10% cap
    dec_11 = evaluate_protection("NHPC", _ind(), pos_11, {"regime": "SIDEWAYS"}, atr=7.5)
    assert dec_11["action"] == "SELL"
    assert dec_11["layer"] == "L3_HARD_STOP"


def test_nan_pnl_halts():
    intel = PositionIntel()
    pos = intel.classify("NHPC", avg_buy=100.0, qty=20, current_price=98.0)
    dec = evaluate_protection("NHPC", _ind(), pos, {"regime": "BULL"}, day_pnl_pct=float("nan"))
    assert dec["action"] == "HALT"
    assert "NaN" in dec["reason"]

    nan_pos = dict(pos, pnl_pct=float("nan"))
    dec2 = evaluate_protection("NHPC", _ind(), nan_pos, {"regime": "BULL"}, day_pnl_pct=0.0)
    assert dec2["action"] == "HALT"
    assert "NaN" in dec2["reason"]
