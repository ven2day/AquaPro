"""Tests for the canonical 4-gate Decision Desk and honest quant_ai_brain ensemble."""

from __future__ import annotations

from backend.decision_desk import _evaluate_one_symbol
from backend.quant_ai_brain import _compute_ensemble_from_parts


def test_quant_ai_brain_conflict_forces_wait_and_low_conf() -> None:
    audit = {
        "today_signals": [
            {"strategy_id": "lgbm_v2", "short_name": "LightGBM v2", "kind": "ML", "today_signal": "SELL", "windows": {"1y": {"available": True, "win_rate_pct": 58.0, "wins": 7, "signals": 12}}},
            {"strategy_id": "composite_engine", "short_name": "Composite", "kind": "Rules", "today_signal": "BUY", "windows": {"1y": {"available": True, "win_rate_pct": 62.0, "wins": 8, "signals": 13}}},
            {"strategy_id": "order_block_trend", "short_name": "OB Trend", "kind": "SMC", "today_signal": "WAIT", "windows": {"1y": {"available": True, "win_rate_pct": 50.0, "wins": 5, "signals": 10}}},
            {"strategy_id": "support_rsi_turn", "short_name": "Support RSI", "kind": "MR", "today_signal": "SELL", "windows": {"1y": {"available": True, "win_rate_pct": 30.0, "wins": 3, "signals": 10}}},
        ]
    }
    ens = _compute_ensemble_from_parts(
        {"horizons": {"d10": {"prob_up": 40.0}}},
        {},
        audit,
        {"decision": {"action": "WAIT"}},
    )
    assert ens["action"] == "WAIT"
    assert ens["has_conflict"] is True
    assert ens["bull_families"] >= 1 and ens["bear_families"] >= 1
    assert 20 <= ens["confidence_pct"] <= 42
    weak_model = next(m for m in ens["models"] if m["id"] == "support_rsi_turn")
    assert weak_model["model_weight"] <= 0.10


def test_quant_ai_brain_guard_blocks_buy() -> None:
    audit = {
        "today_signals": [
            {"strategy_id": "composite_engine", "short_name": "Composite", "kind": "Rules", "today_signal": "BUY", "windows": {"1y": {"available": True, "win_rate_pct": 64.0, "wins": 9, "signals": 14}}},
            {"strategy_id": "order_block_trend", "short_name": "OB Trend", "kind": "SMC", "today_signal": "BUY", "windows": {"1y": {"available": True, "win_rate_pct": 61.0, "wins": 8, "signals": 13}}},
        ]
    }
    ens = _compute_ensemble_from_parts(
        {},
        {},
        audit,
        {"decision": {"action": "BLOCK", "layer_label": "L3 Hard Stop"}},
    )
    assert ens["action"] != "BUY"


def test_decision_desk_blocks_falling_knife_via_grade_and_rec_direction() -> None:
    res = _evaluate_one_symbol(
        "KNIFE",
        budget=50000,
        sr_item={
            "price": 100.0,
            "breakdown_risk": {"grade": "FALLING_KNIFE", "score": 72.0},
            "is_bottom_support": True,
            "trade_plan": {"entry": 100.0, "stop_loss": 95.0, "target_1": 115.0, "rr_ratio": 3.0},
        },
        rec_item={"direction": "AVOID_KNIFE", "score": -3.0, "price": 100.0},
        ml_pred={"prob_up_10d": 62.0},
    )
    assert res["action"] == "AVOID"
    assert res["gates"][0]["passed"] is False


def test_decision_desk_detects_conflict_between_families() -> None:
    res = _evaluate_one_symbol(
        "MIXED",
        budget=50000,
        sr_item={
            "price": 200.0,
            "is_bottom_support": True,
            "dist_s1_pct": 1.2,
            "trade_plan": {"entry": 200.0, "stop_loss": 192.0, "target_1": 220.0, "rr_ratio": 2.5},
        },
        ml_pred={"prob_up_10d": 38.0},
    )
    assert res["action"] == "CONFLICT"
    assert res["has_conflict"] is True
    assert res["bull_families"] == 1 and res["bear_families"] == 1


def test_decision_desk_wait_pullback_when_extended() -> None:
    res = _evaluate_one_symbol(
        "EXT",
        budget=50000,
        sr_item={
            "price": 500.0,
            "dist_s1_pct": 9.5,
            "extension": {"is_extended": True},
            "best_bull_ob": {"bot": 455.0, "top": 465.0, "status": "UNTESTED"},
            "trade_plan": {"entry": 500.0, "stop_loss": 475.0, "target_1": 555.0, "rr_ratio": 2.2},
        },
        rec_item={"direction": "BUY", "score": 3.1, "price": 500.0},
        ml_pred={"prob_up_10d": 61.0},
    )
    assert res["action"] == "WAIT_PULLBACK"
    assert res["gates"][2]["passed"] is False


def test_decision_desk_strong_buy_and_holding_add_overlay() -> None:
    res = _evaluate_one_symbol(
        "ALPHA",
        budget=50000,
        sr_item={
            "price": 100.0,
            "dist_s1_pct": 1.5,
            "is_confirmed_bottom": True,
            "turnaround": {"confirmed": True, "confirm_count": 3},
            "buy_score": 78.0,
            "trade_plan": {"entry": 100.0, "stop_loss": 96.0, "target_1": 110.0, "target_2": 116.0, "rr_ratio": 2.5},
        },
        rec_item={
            "direction": "STRONG BUY",
            "score": 4.2,
            "price": 100.0,
            "order_block": {"dir": 1, "status": "IN_ZONE"},
        },
        ml_pred={"prob_up_10d": 64.0, "prob_up_20d": 66.0, "expected_r": 1.4},
        holding={"source": "dhan", "quantity": 50, "average_price": 95.0, "current_value": 5000.0, "pnl": 250.0, "pnl_pct": 5.26},
        market_verdict="GREEN",
    )
    assert res["action"] == "STRONG_BUY"
    assert res["gates_passed"] == 4
    assert res["bull_families"] == 3 and res["bear_families"] == 0
    assert res["trade_plan"]["qty_for_budget"] == 500
    assert res["holding"]["holding_action"] == "ADD"


def test_decision_desk_holding_hard_loss_triggers_exit() -> None:
    res = _evaluate_one_symbol(
        "BAG",
        budget=50000,
        holding={"source": "kite", "quantity": 20, "average_price": 1000.0, "last_price": 870.0, "current_value": 17400.0, "pnl": -2600.0, "pnl_pct": -13.0},
    )
    assert res["holding"]["holding_action"] == "EXIT"


def test_decision_desk_prevents_absurd_micro_sl_rr() -> None:
    res = _evaluate_one_symbol(
        "LODHA",
        budget=50000,
        sr_item={
            "price": 1187.0,
            "dist_s1_pct": 2.2,
            "is_bottom_support": True,
            "trade_plan": {"entry": 1187.0, "stop_loss": 1183.51, "target_1": 1267.75, "rr_ratio": 23.14},
        },
        rec_item={"direction": "BUY", "score": 2.5, "price": 1187.0},
        ml_pred={"prob_up_10d": 47.0},
    )
    assert res["trade_plan"]["stop_loss"] <= 1187.0 * 0.985 + 0.01
    assert res["trade_plan"]["rr_ratio"] < 5.0
