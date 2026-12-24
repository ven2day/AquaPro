"""Unit tests for the Three-Layer Entry Quality Engine (No-Top / Confirmed-Bottom / No-Knife)."""

from __future__ import annotations

import numpy as np
import pandas as pd


def _ohlcv_df(
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    volumes: np.ndarray,
) -> pd.DataFrame:
    idx = pd.bdate_range("2026-01-01", periods=len(closes))
    return pd.DataFrame(
        {
            "Open": opens,
            "High": highs,
            "Low": lows,
            "Close": closes,
            "Volume": volumes,
        },
        index=idx,
    )


def test_extension_gate_blocks_overextended_surge_and_allows_calm_base():
    from backend.signal_primitives import compute_atr14, evaluate_extension_gate

    # 1. Vertical rally (chasing top): +22% in 20 bars, +13% in 5 bars, RSI > 70
    c_ext = np.concatenate([np.linspace(100.0, 106.0, 50), np.linspace(106.0, 128.0, 20), np.linspace(128.0, 146.0, 6)])
    h_ext = c_ext + 1.5
    l_ext = c_ext - 1.2
    atr_ext = compute_atr14(h_ext, l_ext, c_ext)
    res_ext = evaluate_extension_gate(c_ext, h_ext, l_ext, atr14=atr_ext, recent_high=127.0)
    assert res_ext["is_extended"] is True
    assert res_ext["hard_veto"] is True
    assert res_ext["pullback_limit"] is not None and res_ext["pullback_limit"] < float(c_ext[-1])
    assert len(res_ext["reasons"]) >= 1

    # 2. Calm pullback near base: modest oscillation near 102
    c_base = np.concatenate([np.linspace(125.0, 102.0, 50), np.linspace(102.0, 103.5, 25)])
    h_base = c_base + 1.1
    l_base = c_base - 1.1
    atr_base = compute_atr14(h_base, l_base, c_base)
    res_base = evaluate_extension_gate(c_base, h_base, l_base, atr14=atr_base, rsi14=38.0, recent_high=125.0)
    assert res_base["is_extended"] is False
    assert res_base["hard_veto"] is False


def test_bottom_turnaround_confirms_reversal_and_rejects_blind_drop():
    from backend.signal_primitives import evaluate_bottom_turnaround

    # Reclaim hammer / spring back above floor ₹100 + RSI hook up + delivery accumulation + Bull OB
    c_rev = np.concatenate([np.linspace(130.0, 100.5, 35), np.array([99.8, 100.2, 101.0, 102.8])])
    o_rev = np.copy(c_rev) + 0.5
    h_rev = np.maximum(o_rev, c_rev) + 0.8
    l_rev = np.minimum(o_rev, c_rev) - 0.8
    # Last bar: spring dip below ₹100 floor, closes green above prior high with long lower wick
    o_rev[-1], h_rev[-1], l_rev[-1], c_rev[-1] = 100.6, 103.0, 99.4, 102.8
    v_rev = np.full(len(c_rev), 100_000.0)
    v_rev[-1] = 190_000.0

    ok = evaluate_bottom_turnaround(
        o_rev,
        h_rev,
        l_rev,
        c_rev,
        v_rev,
        floor_level=100.0,
        deliv_zscore=1.4,
        deliv_tag="SILENT_ACCUMULATION",
        best_bull_ob={"bull": True, "bot": 99.0, "top": 101.5, "dist_pct": 1.2, "quality": 78, "invalidated": False},
        sector_quadrant="IMPROVING",
        hmm_state="ACCUMULATION",
        is_bottom_zone=True,
    )
    assert ok["confirmed"] is True
    assert ok["confirm_count"] >= 3
    assert ok["entry_setup"] == "BOTTOM_CONFIRMED"
    assert "RECLAIM_CANDLE" in ok["triggers"]
    assert "INST_ABSORPTION" in ok["triggers"]

    # Falling red bar with zero tailwind -> not confirmed
    c_drop = np.linspace(130.0, 98.0, 40)
    o_drop = c_drop + 1.0
    h_drop = o_drop + 0.3
    l_drop = c_drop - 0.2
    v_drop = np.full(len(c_drop), 100_000.0)
    bad = evaluate_bottom_turnaround(
        o_drop,
        h_drop,
        l_drop,
        c_drop,
        v_drop,
        floor_level=100.0,
        deliv_zscore=1.6,
        deliv_tag="DISTRIBUTION_WARNING",
        sector_quadrant="LAGGING",
        hmm_state="MARKDOWN",
        is_bottom_zone=True,
    )
    assert bad["confirmed"] is False
    assert bad["entry_setup"] == "WATCH_FLOOR"


def test_breakdown_risk_flags_falling_knife_vs_clean_base():
    from backend.signal_primitives import evaluate_breakdown_risk

    # Falling knife: broken floor, distribution delivery, BEAR_BOS, MARKDOWN, negative RS, weak red close
    n = 210
    c_k = np.concatenate([np.linspace(160.0, 115.0, 150), np.linspace(115.0, 97.5, 60)])
    o_k = c_k + 1.4
    h_k = o_k + 0.4
    l_k = c_k - 0.2
    v_k = np.full(n, 100_000.0)
    v_k[-1] = 240_000.0

    knife = evaluate_breakdown_risk(
        o_k,
        h_k,
        l_k,
        c_k,
        v_k,
        floor_level=100.0,
        bounce_decay=True,
        touches=4,
        deliv_zscore=1.8,
        deliv_tag="DISTRIBUTION_WARNING",
        cmf20=-0.22,
        cmf_prev=-0.10,
        smc_event="BEAR_BOS",
        best_bull_ob={"invalidated": True},
        sector_quadrant="LAGGING",
        mansfield_rs_pct=-9.5,
        hmm_state="MARKDOWN",
        bearish_news=True,
    )
    assert knife["grade"] == "FALLING_KNIFE"
    assert knife["score"] >= 60.0
    assert len(knife["reasons"]) >= 3

    # Clean holding base: price holds above floor, positive CMF, green close, IMPROVING sector
    c_ok = np.concatenate([np.linspace(130.0, 102.0, 160), np.linspace(102.0, 105.0, 50)])
    o_ok = c_ok - 0.4
    h_ok = c_ok + 1.0
    l_ok = o_ok - 0.6
    v_ok = np.full(n, 100_000.0)
    clean = evaluate_breakdown_risk(
        o_ok,
        h_ok,
        l_ok,
        c_ok,
        v_ok,
        floor_level=100.0,
        deliv_zscore=1.1,
        deliv_tag="SILENT_ACCUMULATION",
        cmf20=0.12,
        cmf_prev=0.05,
        sector_quadrant="IMPROVING",
        mansfield_rs_pct=2.0,
        hmm_state="ACCUMULATION",
    )
    assert clean["grade"] == "LOW"
    assert clean["score"] < 30.0


def test_sr_engine_demotes_falling_knife_bottom():
    from backend.sr_engine import compute_support_resistance_zones, evaluate_bottom_support_setup

    c_true = np.concatenate([
        np.linspace(195.0, 102.0, 35),
        np.linspace(102.0, 145.0, 25),
        np.linspace(145.0, 101.5, 25),
        np.linspace(101.5, 130.0, 25),
        np.linspace(130.0, 101.0, 30),
    ])
    o_true = c_true + 0.9
    h_true = o_true + 0.4
    l_true = c_true - 0.2
    l_true[34] = 100.0
    l_true[84] = 100.2
    v_true = np.full(len(c_true), 250_000.0)
    v_true[-1] = 600_000.0
    df = _ohlcv_df(o_true, h_true, l_true, c_true, v_true)
    sr = compute_support_resistance_zones(df, n_levels=3)

    res_knife = evaluate_bottom_support_setup(
        df,
        sr_full=sr,
        price=float(c_true[-1]),
        atr14=2.5,
        rsi14=26.0,
        rr_ratio=2.0,
        vol_ratio=2.4,
        deliv_zscore=2.0,
        deliv_tag="DISTRIBUTION_WARNING",
        smc_event="BEAR_BOS",
        sector_quadrant="LAGGING",
        mansfield_rs_pct=-8.0,
        hmm_state="MARKDOWN",
        bearish_news=True,
    )
    assert res_knife["breakdown_risk"]["grade"] == "FALLING_KNIFE"
    assert res_knife["is_bottom_support"] is False
    assert res_knife["bottom_grade"] == "FALLING_KNIFE"
    assert res_knife["entry_timing"] == "FALLING_KNIFE"
