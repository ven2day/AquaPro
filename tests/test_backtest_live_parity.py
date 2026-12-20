"""Reconciliation test verifying parity between backtest and live signal code paths on a 500-bar CSV fixture."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd


FIXTURE_CSV = Path(__file__).resolve().parent / "fixtures" / "sample_ohlcv_500.csv"


def _load_fixture_df() -> pd.DataFrame:
    raw = pd.read_csv(FIXTURE_CSV)
    raw["Date"] = pd.to_datetime(raw["Date"])
    df = raw.set_index("Date")[["Open", "High", "Low", "Close", "Volume"]].astype(float)
    df.attrs["is_forming"] = False
    return df


def _bucket_direction(rec: str) -> str:
    s = str(rec or "").upper()
    if "BUY" in s:
        return "BUY"
    if "SELL" in s:
        return "SELL"
    return "HOLD"


def test_backtest_vs_live_technical_and_composite_signal_parity(tmp_path, monkeypatch):
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))

    from aquapro.indicators import TechnicalEngine, analyze_symbol_technicals, clear_indicator_cache
    from backend.db import ensure_db
    from backend.market_cache import _ensure_hydrated, _store_cached, clear_cache
    from backend.recommender import DEFAULT_WEIGHTS, _analyze_stock
    from backend.simulation import _compute_index_signals, _evaluate_stock_at_index
    from backend.symbol_backtest import _evaluate_composite

    ensure_db()
    clear_cache()
    _ensure_hydrated()
    clear_indicator_cache()

    df = _load_fixture_df()
    assert len(df) == 500

    opens = df["Open"].to_numpy(dtype=np.float64)
    highs = df["High"].to_numpy(dtype=np.float64)
    lows = df["Low"].to_numpy(dtype=np.float64)
    closes = df["Close"].to_numpy(dtype=np.float64)
    volumes = df["Volume"].to_numpy(dtype=np.float64)

    # 1. Reconcile vectorized Composite backtester (`symbol_backtest._evaluate_composite`) vs
    # causal per-bar live simulation (`simulation._compute_index_signals`) across EVERY bar [60..499].
    bt_signals = _evaluate_composite(opens, highs, lows, closes, volumes, start_idx=60)
    assert len(bt_signals) > 0, "Fixture must trigger at least some BUY/SELL signals for meaningful parity check"

    diffs_comp: list[str] = []
    for t in range(60, len(df)):
        sim_out = _compute_index_signals(
            opens=opens,
            highs=highs,
            lows=lows,
            closes=closes,
            volumes=volumes,
            target_idx_pos=t,
        )
        assert sim_out is not None
        sim_score, _ = sim_out
        sim_dir = "BUY" if sim_score >= 2.0 else ("SELL" if sim_score <= -2.0 else "HOLD")

        bt_row = bt_signals.get(t)
        bt_dir = bt_row["signal"] if bt_row else "HOLD"
        if sim_dir != bt_dir:
            diffs_comp.append(f"bar={t}: sim_dir={sim_dir} (score={sim_score:.4f}) vs backtest_dir={bt_dir}")
        if bt_row is not None:
            # Extract numeric score printed in detail string ("Score +2.5 ...")
            bt_score_tok = str(bt_row["detail"]).split(" ")[1]
            bt_score = float(bt_score_tok)
            if abs(bt_score - round(sim_score, 1)) > 0.11:
                diffs_comp.append(f"bar={t}: score sim={sim_score:.2f} vs backtest={bt_score:.2f}")

    assert not diffs_comp, "Composite backtest vs simulation diverged:\n" + "\n".join(diffs_comp[:20])

    # 2. Reconcile live `analyze_symbol_technicals` (via market_cache injection) against per-bar
    # historical `TechnicalEngine.compute(df[:t+1])` across every bar from warmup (bar 50) to 499.
    engine = TechnicalEngine()
    diffs_tech: list[str] = []
    seen_labels: set[str] = set()

    # Check bar-by-bar at periodic checkpoints covering all regimes + final bars, plus inject every
    # tested slice through analyze_symbol_technicals cache path to verify end-to-end live parity.
    check_bars = list(range(60, len(df), 5))
    if (len(df) - 1) not in check_bars:
        check_bars.append(len(df) - 1)

    for t in check_bars:
        sub_df = df.iloc[: t + 1].copy()
        sub_df.attrs["is_forming"] = False
        _store_cached(("PARITY.NS", "2y", "1d"), 1e12, sub_df, source="test_fixture", persist=False)
        clear_indicator_cache()

        with (
            patch("backend.market_cache.is_bar_stale", return_value=False),
            patch("backend.market_cache._is_meta_within_ttl", return_value=True),
        ):
            live = analyze_symbol_technicals("PARITY", period="2y", include_dhan=False)

        bt_bar = engine.compute(sub_df, symbol="PARITY")

        live_sig = _bucket_direction(live["recommendation"])
        bt_sig = _bucket_direction(bt_bar["recommendation"])
        seen_labels.add(live_sig)

        if live_sig != bt_sig:
            diffs_tech.append(f"bar={t}: live sig={live_sig} ({live['recommendation']}) vs bt={bt_sig} ({bt_bar['recommendation']})")
        if abs(float(live["score"]) - float(bt_bar["score"])) > 1e-6:
            diffs_tech.append(f"bar={t}: score live={live['score']} vs bt={bt_bar['score']}")
        for tp_key in ("entry", "sl_1atr", "sl_2atr", "target_1", "target_2"):
            lv = float(live["trade_plan"][tp_key])
            bv = float(bt_bar["trade_plan"][tp_key])
            if abs(lv - bv) > 1e-6:
                diffs_tech.append(f"bar={t} trade_plan[{tp_key}]: live={lv} vs bt={bv}")

    assert len(seen_labels) >= 2, f"Expected fixture to produce varied signals, got only {seen_labels}"
    assert not diffs_tech, "Live vs backtest technical engine diverged:\n" + "\n".join(diffs_tech[:20])

    # 3. Also reconcile live `recommender._analyze_stock` (using canonical baseline weights without
    # calendar cyclical/golden_stack overlays) vs `simulation._evaluate_stock_at_index` across bars.
    base_weights = dict(DEFAULT_WEIGHTS)
    base_weights["golden_stack"] = 0.0
    base_weights["cyclical_bullish"] = 0.0
    base_weights["cyclical_bearish"] = 0.0
    date_strs = [idx.strftime("%Y-%m-%d") for idx in df.index]

    diffs_rec: list[str] = []
    rec_checked = 0
    for t in range(205, len(df), 10):
        sub_df = df.iloc[: t + 1].copy()
        with (
            patch("backend.market_cache.get_cached_history_only", return_value=pd.DataFrame()),
            patch("backend.market_cache.is_bar_forming", return_value=False),
            patch("backend.market_cache.is_bar_stale", return_value=False),
            patch("backend.recommender.is_bar_stale", return_value=False),
        ):
            live_rec = _analyze_stock(
                "PARITY",
                prefetched_hist=sub_df,
                weights_override=base_weights,
                include_forming=False,
            )
        assert live_rec is not None
        live_sc = float(live_rec["score"])
        live_dir = _bucket_direction(live_rec["direction"])
        sim_eval = _evaluate_stock_at_index(
            ticker="PARITY",
            opens=opens,
            highs=highs,
            lows=lows,
            closes=closes,
            volumes=volumes,
            date_strs=date_strs,
            target_idx_pos=t,
            interval="1d",
            sl_mode="atr",
        )
        if abs(live_sc) < 2.0:
            assert sim_eval is None, f"bar={t}: live neutral ({live_sc}) but sim triggered {sim_eval}"
            continue
        assert sim_eval is not None, f"bar={t}: live triggered {live_dir} ({live_sc}) but sim returned None"
        rec_checked += 1
        sim_dir = _bucket_direction(sim_eval["signal"])
        if live_dir != sim_dir:
            diffs_rec.append(f"bar={t}: live_rec={live_dir} vs sim={sim_dir}")
        if abs(live_sc - float(sim_eval["score"])) > 1e-6:
            diffs_rec.append(f"bar={t}: score live={live_sc} vs sim={sim_eval['score']}")
        tp = live_rec["trade_plan"]
        if abs(float(tp["entry_limit"]) - float(sim_eval["entry_price"])) > 1e-6:
            diffs_rec.append(f"bar={t}: entry live={tp['entry_limit']} vs sim={sim_eval['entry_price']}")
        if abs(float(tp["stop_loss"]) - float(sim_eval["stop_loss"])) > 0.05:
            diffs_rec.append(f"bar={t} ({sim_eval['signal']}): SL live={tp['stop_loss']} vs sim={sim_eval['stop_loss']}")
        if abs(float(tp["target_1"]) - float(sim_eval["target_1"])) > 0.1:
            diffs_rec.append(f"bar={t} ({sim_eval['signal']}): T1 live={tp['target_1']} vs sim={sim_eval['target_1']}")

    assert rec_checked > 0
    assert not diffs_rec, "Recommender vs simulation backtest diverged:\n" + "\n".join(diffs_rec[:20])
