"""Unit tests for Quant Factor Rotation, NSE Pairs Trading, Vol Targeting & Calendar Edges."""

from __future__ import annotations

import numpy as np

from backend.quant_strategies import (
    _evaluate_single_pair,
    _perf_stats,
    _run_portfolio_sim,
    analyze_nse_pairs,
    get_quant_lab_overview,
)


def test_evaluate_single_pair_mean_reverting_spread():
    rng = np.random.default_rng(42)
    n = 400
    dates = [f"2025-{(i // 22) % 12 + 1:02d}-{(i % 22) + 1:02d}" for i in range(n)]
    lx = np.cumsum(rng.normal(0.0004, 0.012, size=n)) + 7.0
    # Construct synthetic cointegrated Y with oscillating Ornstein-Uhlenbeck residual
    spread = np.zeros(n)
    for t in range(1, n):
        spread[t] = 0.72 * spread[t - 1] + rng.normal(0.0, 0.028)
    ly = 1.05 * lx + spread + 0.2

    res = _evaluate_single_pair("LEG_Y", "LEG_X", ly, lx, dates, window=120)
    assert res is not None
    assert res["pair"] == "LEG_Y / LEG_X"
    assert res["half_life_days"] < 20.0
    assert res["trades_count"] >= 2
    assert res["corr_1y"] > 0.3
    assert len(res["z_series"]) > 10


def test_run_portfolio_sim_subtracts_turnover_costs():
    T = 120
    S = 6
    rets = np.full((S, T), 0.001, dtype=float)
    # Scores alternate every rebalance so 100% turnover occurs
    scores = np.zeros((S, T), dtype=float)
    for t in range(T):
        if (t // 20) % 2 == 0:
            scores[:3, t] = 2.0
            scores[3:, t] = 1.0
        else:
            scores[:3, t] = 1.0
            scores[3:, t] = 2.0

    rebals = [20, 40, 60, 80, 100]
    net_r, gross_r, avg_to, cost_drag = _run_portfolio_sim(
        rets,
        rebals,
        scores,
        top_n=3,
        one_way_cost=0.002,
    )
    assert len(net_r) == T - 20
    assert float(np.sum(net_r)) < float(np.sum(gross_r))
    assert avg_to > 50.0
    assert cost_drag > 0.0


def test_perf_stats_handles_zero_variance():
    st = _perf_stats(np.zeros(50), years=1.0)
    assert st["cagr_pct"] == 0.0
    assert st["sharpe"] == 0.0
    assert st["max_dd_pct"] == 0.0


def test_quant_lab_routes_callable_with_mocked_matrix(monkeypatch):
    import backend.quant_strategies as qs
    import backend.universe_store as us

    monkeypatch.setattr(us, "canonicalize_universe_slug", lambda *a, **kw: "unified")

    rng = np.random.default_rng(7)
    S, T = 12, 320
    dates = [f"2025-{(i // 22) % 12 + 1:02d}-{(i % 22) + 1:02d}" for i in range(T)]
    syms = [f"STK{i}" for i in range(S)]
    rets = rng.normal(0.0005, 0.018, size=(S, T))
    C = 500.0 * np.cumprod(1.0 + rets, axis=1)
    O = C * (1.0 - rng.normal(0.0, 0.003, size=(S, T)))
    H = np.maximum(O, C) * 1.01
    V = np.full((S, T), 1_500_000.0)
    nc = 22000.0 * np.cumprod(1.0 + rng.normal(0.0004, 0.009, size=T))
    no = nc * 0.999

    fake_mat = {
        "dates": dates,
        "symbols": syms,
        "sectors": {s: "IT & Tech" for s in syms},
        "O": O,
        "H": H,
        "C": C,
        "V": V,
        "adv_cr": np.full(S, 75.0),
        "nifty_open": no,
        "nifty_close": nc,
    }
    monkeypatch.setattr(qs, "_build_aligned_matrix", lambda *a, **kw: fake_mat)
    monkeypatch.setattr(qs, "fast_get", lambda *a, **kw: None)
    monkeypatch.setattr(qs, "fast_set", lambda *a, **kw: None)

    ov = get_quant_lab_overview("unified", target_vol_pct=15.0, force_refresh=True)
    assert len(ov["factors"]["strategies"]) == 5
    assert len(ov["factors"]["composite_alpha_picks"]) > 0
    assert len(ov["vol_targeting"]["modes"]) == 3
    assert "turn_of_month" in ov["structural"]

    pairs = analyze_nse_pairs("unified", sym_a="STK0", sym_b="STK1", force_refresh=True)
    assert pairs["custom_pair"] is not None
    assert pairs["custom_pair"]["pair"] == "STK0 / STK1"
