"""Tests ensuring Support & Resistance bottom detection catches true bottom floors and rejects mid-range / sideways candles."""

from __future__ import annotations

from unittest.mock import patch

import numpy as np
import pandas as pd


def _make_df(closes: np.ndarray, lows: np.ndarray | None = None, highs: np.ndarray | None = None) -> pd.DataFrame:
    n = len(closes)
    idx = pd.bdate_range("2026-01-01", periods=n)
    hi = highs if highs is not None else closes + 1.2
    lo = lows if lows is not None else closes - 1.2
    return pd.DataFrame(
        {
            "Open": closes - 0.2,
            "High": hi,
            "Low": lo,
            "Close": closes,
            "Volume": np.full(n, 250_000.0),
        },
        index=idx,
    )


def test_true_bottom_support_accepted_and_midrange_and_sideways_rejected():
    from backend.sr_engine import compute_support_resistance_zones, evaluate_bottom_support_setup

    # 1. True bottom: 1Y high ~200, multi-touch floor near 100 that bounced +20% before, now back near 102
    t = np.arange(140)
    # Build two real V-troughs around 100 with rallies to 140/200, ending back near 102
    c_true = np.concatenate([
        np.linspace(195.0, 102.0, 35),
        np.linspace(102.0, 145.0, 25),
        np.linspace(145.0, 101.5, 25),
        np.linspace(101.5, 130.0, 25),
        np.linspace(130.0, 102.0, 30),
    ])
    lo_true = c_true - 1.2
    lo_true[34] = 100.0
    lo_true[84] = 100.2
    df_true = _make_df(c_true, lows=lo_true)
    sr_true = compute_support_resistance_zones(df_true, n_levels=3)
    res_true = evaluate_bottom_support_setup(df_true, sr_full=sr_true, price=float(c_true[-1]), atr14=2.5, rsi14=34.0, rr_ratio=2.2)

    assert res_true["is_bottom_support"] is True, res_true
    assert res_true["bottom_grade"] == "TRUE_BOTTOM"
    assert res_true["bottom_support"] is not None and 99.0 <= res_true["bottom_support"] <= 103.0
    assert res_true["range_pos_1y_pct"] <= 15.0

    # 2. Mid-range shelf: 1Y low ~100, peak 200, now consolidating around 150 (50% of 1Y range)
    c_mid = np.concatenate([
        np.linspace(101.0, 200.0, 60),
        np.linspace(200.0, 150.0, 30),
        150.0 + 1.5 * np.sin(np.arange(40) / 2.0),
    ])
    df_mid = _make_df(c_mid)
    sr_mid = compute_support_resistance_zones(df_mid, n_levels=3)
    res_mid = evaluate_bottom_support_setup(df_mid, sr_full=sr_mid, price=float(c_mid[-1]), atr14=2.0, rsi14=48.0, rr_ratio=1.6)

    assert res_mid["is_bottom_support"] is False
    assert res_mid["bottom_grade"] == "MID_RANGE"
    assert res_mid["is_sideways_or_midrange"] is True

    # 3. Flat sideways candles: narrow 4% total range for 130 bars
    c_flat = 102.0 + 1.2 * np.sin(np.arange(130) / 3.0)
    df_flat = _make_df(c_flat, lows=c_flat - 0.6, highs=c_flat + 0.6)
    sr_flat = compute_support_resistance_zones(df_flat, n_levels=3)
    res_flat = evaluate_bottom_support_setup(df_flat, sr_full=sr_flat, price=float(c_flat[-1]), atr14=0.8, rsi14=50.0, rr_ratio=1.1)

    assert res_flat["is_bottom_support"] is False
    assert res_flat["bottom_grade"] == "SIDEWAYS"
    assert res_flat["is_sideways_or_midrange"] is True


def test_sr_scanner_bottom_buy_filter_excludes_midrange_and_sideways(tmp_path, monkeypatch):
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    from backend.db import ensure_db
    from backend.sr_scanner import scan_universe_support_resistance

    ensure_db()

    c_true = np.concatenate([
        np.linspace(195.0, 102.0, 35),
        np.linspace(102.0, 145.0, 25),
        np.linspace(145.0, 101.5, 25),
        np.linspace(101.5, 130.0, 25),
        np.linspace(130.0, 102.0, 30),
    ])
    lo_true = c_true - 1.2
    lo_true[34] = 100.0
    lo_true[84] = 100.2
    df_true = _make_df(c_true, lows=lo_true)

    c_mid = np.concatenate([
        np.linspace(101.0, 200.0, 60),
        np.linspace(200.0, 150.0, 30),
        150.0 + 1.5 * np.sin(np.arange(40) / 2.0),
    ])
    df_mid = _make_df(c_mid)

    c_flat = 102.0 + 1.2 * np.sin(np.arange(130) / 3.0)
    df_flat = _make_df(c_flat, lows=c_flat - 0.6, highs=c_flat + 0.6)

    frames = {"TRUEBOT.NS": df_true, "MIDRNG.NS": df_mid, "FLATBOX.NS": df_flat}

    with (
        patch("backend.sr_scanner.resolve_universe_tickers", return_value=["TRUEBOT", "MIDRNG", "FLATBOX"]),
        patch("backend.sr_scanner.get_history", side_effect=lambda sym, period="1y", **kw: frames[sym]),
    ):
        res_all = scan_universe_support_resistance(universe="nifty50", period="3mo", sort_by="bottom_score", order="desc")
        assert res_all["counts"]["total"] == 3
        assert res_all["counts"]["true_bottom"] == 1

        res_bottom = scan_universe_support_resistance(
            universe="nifty50",
            period="3mo",
            verdict_filter="BOTTOM_BUY",
            sort_by="bottom_score",
            order="desc",
        )
        assert [it["ticker"] for it in res_bottom["items"]] == ["TRUEBOT"]

        res_default = scan_universe_support_resistance(universe="nifty50")
        assert res_default["period"] == "2y"
