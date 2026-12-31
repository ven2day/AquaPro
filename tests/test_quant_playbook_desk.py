"""Tests for Quant Playbook & Quant Desk 24/7 engines."""

from __future__ import annotations

from unittest.mock import patch

import numpy as np

from backend import quant_desk, quant_playbook


def _make_fake_matrix(S: int = 18, T: int = 460):
    rng = np.random.default_rng(42)
    dates = [f"2025-{(i // 28) % 12 + 1:02d}-{(i % 28) + 1:02d}" for i in range(T)]
    rets = rng.normal(0.0007, 0.015, size=(S, T))
    # Inject modest persistent trend in first 6 stocks so signals are differentiated
    rets[:6, :] += 0.0012
    C = 100.0 * np.cumprod(1.0 + rets, axis=1)
    H = C * 1.01
    O = C * 0.998
    V = np.full((S, T), 500_000.0)
    nifty = 20000.0 * np.cumprod(1.0 + rng.normal(0.0005, 0.01, size=T))
    syms = [f"STOCK{i:02d}" for i in range(S)]
    return {
        "dates": dates,
        "symbols": syms,
        "sectors": {s: "Tech" if i % 2 == 0 else "Bank" for i, s in enumerate(syms)},
        "O": O,
        "H": H,
        "C": C,
        "V": V,
        "adv_cr": np.full(S, 50.0),
        "nifty_open": nifty * 0.999,
        "nifty_close": nifty,
    }


def test_quant_playbook_overview_returns_14_strategies_and_tagged_signals():
    mat = _make_fake_matrix()
    with (
        patch.object(quant_playbook, "fast_get", return_value=None),
        patch.object(quant_playbook, "fast_set", return_value=None),
        patch.object(quant_playbook, "_build_aligned_matrix", return_value=mat),
        patch.object(quant_playbook, "_load_5y_rows_batch", return_value={}),
    ):
        res = quant_playbook.get_quant_playbook_overview(force_refresh=True)

    assert res["ok"] is True
    assert len(res["strategies"]) == 14
    assert len(res["signals"]) > 0
    assert len(res["radar"]) >= 5
    for sig in res["signals"]:
        assert sig["signal"] in {"STRONG BUY", "BUY", "HOLD", "SELL", "STRONG SELL"}
        assert sig["strategy_name"]
        assert sig["firm"]
    res_mom = next(s for s in res["strategies"] if s["key"] == "residual_mom")
    assert res_mom["attribution"]["unique_symbols"] > 0
    assert len(res_mom["attribution"]["top_symbols"]) > 0
    assert len(res_mom["attribution"]["top_trades"]) > 0
    assert len(res_mom["attribution"]["rebalance_log"]) > 0


def test_quant_desk_catches_lookahead_and_noise_controls():
    mat = _make_fake_matrix()
    with (
        patch.object(quant_desk, "fast_get", return_value=None),
        patch.object(quant_desk, "fast_set", return_value=None),
        patch.object(quant_desk, "_build_aligned_matrix", return_value=mat),
    ):
        res = quant_desk.get_quant_desk_overview(force_refresh=True)

    assert res["ok"] is True
    assert len(res["funnel"]) == 8
    assert len(res["results"]) == 12
    assert len(res["controls"]) == 2
    by_key = {c["key"]: c for c in res["controls"]}
    assert by_key["peek-tomorrow"]["critic_verdict"] == "DISAGREE"
    assert by_key["peek-tomorrow"]["final_status"] == "CAUGHT"
    assert by_key["coin-flip-0"]["final_status"] == "CAUGHT"
    assert len(res["memo"]) >= 4
    assert len(res["signals"]) > 0
    for sig in res["signals"]:
        assert sig["strategy_name"]
        assert sig["signal"] in {"STRONG BUY", "BUY"}


def test_quant_playbook_fixed_slot_trades_exact_math():
    mat = _make_fake_matrix()
    with (
        patch.object(quant_playbook, "fast_get", return_value=None),
        patch.object(quant_playbook, "fast_set", return_value=None),
        patch.object(quant_playbook, "_build_aligned_matrix", return_value=mat),
    ):
        res = quant_playbook.get_quant_playbook_trades(strategy_key="residual_mom", slot_inr=50000.0)

    assert res["ok"] is True
    assert res["summary"]["total_trades"] == len(res["trades"])
    assert res["summary"]["total_trades"] > 0
    for tr in res["trades"]:
        assert tr["invested_inr"] <= 50000.01
        assert tr["qty"] >= 1
        assert tr["buy_date"] > tr["signal_date"]
        expected_net = round((tr["qty"] * tr["sell_price"]) - (tr["qty"] * tr["buy_price"]) - tr["cost_inr"], 2)
        assert abs(tr["net_pnl_inr"] - expected_net) <= 0.05
    s = res["summary"]
    assert abs((s["total_profit_inr"] - s["total_loss_inr"]) - s["net_pnl_inr"]) <= 1.0


def test_quant_playbook_price_slicer_and_csv_parser():
    parsed = quant_playbook._parse_custom_symbols("SYMBOL, RELIANCE.NS\nTCS, HDFCBANK; infy\nRELIANCE")
    assert parsed == ["RELIANCE", "TCS", "HDFCBANK", "INFY"]

    mat = _make_fake_matrix()
    with (
        patch.object(quant_playbook, "fast_get", return_value=None),
        patch.object(quant_playbook, "fast_set", return_value=None),
        patch.object(quant_playbook, "_build_aligned_matrix", return_value=mat),
    ):
        res = quant_playbook.get_quant_playbook_trades(
            strategy_key="mom_12_1",
            slot_inr=50000.0,
            min_price=100.0,
            max_price=400.0,
        )
    assert res["ok"] is True
    for tr in res["trades"]:
        # Signal price was filtered into [100, 400]; next-day open stays close to that range
        assert 50.0 <= tr["buy_price"] <= 550.0


def test_quant_playbook_portfolio_builder_exact_capital_math():
    mat = _make_fake_matrix()
    with (
        patch.object(quant_playbook, "fast_get", return_value=None),
        patch.object(quant_playbook, "fast_set", return_value=None),
        patch.object(quant_playbook, "_build_aligned_matrix", return_value=mat),
    ):
        res = quant_playbook.get_quant_playbook_portfolio_builder(
            initial_capital=250000.0,
            max_positions=6,
            weighting="score_weighted",
        )
    assert res["ok"] is True
    s = res["summary"]
    assert s["total_symbols"] == s["keep_count"] + s["watch_count"] + s["remove_count"]
    assert abs((s["total_allocated_inr"] + s["remaining_cash_inr"]) - 250000.0) <= 0.05
    assert s["total_allocated_inr"] <= 250000.01
    for row in res["allocation"]:
        assert row["qty"] >= 1
        assert abs((row["qty"] * row["price"]) - row["allocated_inr"]) <= 0.05

    # Price filter strictly excludes out-of-range symbols from KEEP/WATCH/REMOVE too
    with (
        patch.object(quant_playbook, "fast_get", return_value=None),
        patch.object(quant_playbook, "fast_set", return_value=None),
        patch.object(quant_playbook, "_build_aligned_matrix", return_value=mat),
    ):
        filtered = quant_playbook.get_quant_playbook_portfolio_builder(
            initial_capital=250000.0,
            max_positions=6,
            min_price=150.0,
            max_price=300.0,
        )
    assert filtered["ok"] is True
    for bucket in (filtered["keep"], filtered["watch"], filtered["remove"], filtered["allocation"]):
        for row in bucket:
            assert 150.0 <= row["price"] <= 300.0


def test_playbook_consensus_snapshot_4_level_signals():
    mat = _make_fake_matrix(S=30, T=320)
    with patch.object(quant_playbook, "_build_aligned_matrix", return_value=mat):
        snap = quant_playbook.get_playbook_consensus_snapshot("all_csv_sectors", force_refresh=True)

    assert snap["ok"] is True
    assert snap["regime"]["label"] in {"BULL", "CAUTION"}
    assert "counts" in snap and "buckets" in snap
    for entry in snap["by_symbol"].values():
        assert entry["signal"] in {"STRONG BUY", "BUY", "HOLD", "SELL", "STRONG SELL"}
        if entry["votes"] == 3 and entry["above_200dma"] and entry["ret_5d_pct"] > -8.0:
            assert entry["signal"] == "STRONG BUY"
            assert entry["weight"] == 1.25
        if entry["votes"] >= 5:
            assert entry["crowded"] is True
            assert entry["weight"] == 0.0
