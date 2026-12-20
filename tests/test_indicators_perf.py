"""Performance & parity tests for aquapro.indicators (Tasks 1-3)."""

from __future__ import annotations

import time
from unittest.mock import patch

import numpy as np
import pandas as pd

from aquapro import indicators as ind


def _make_df(n: int = 500) -> pd.DataFrame:
    rng = np.random.default_rng(42)
    rets = rng.normal(0.0005, 0.015, size=n)
    closes = 1000.0 * np.cumprod(1.0 + rets)
    opens = closes * (1.0 + rng.normal(0.0, 0.004, size=n))
    highs = np.maximum(opens, closes) * (1.0 + rng.uniform(0.001, 0.012, size=n))
    lows = np.minimum(opens, closes) * (1.0 - rng.uniform(0.001, 0.012, size=n))
    vols = rng.integers(50_000, 500_000, size=n).astype(float)
    idx = pd.bdate_range("2024-01-01", periods=n)
    return pd.DataFrame(
        {"Open": opens, "High": highs, "Low": lows, "Close": closes, "Volume": vols},
        index=idx,
    )


def test_analyze_symbol_technicals_cache_speedup_and_eviction(monkeypatch):
    ind.clear_indicator_cache()
    df = _make_df(500)
    monkeypatch.setenv("AQUAPRO_INDICATOR_TTL", "60")
    monkeypatch.setattr(ind, "get_history", lambda *args, **kwargs: df)

    t0 = time.perf_counter()
    res1 = ind.analyze_symbol_technicals("RELIANCE", period="1y", include_dhan=False)
    dt1 = time.perf_counter() - t0

    t1 = time.perf_counter()
    for _ in range(10):
        res2 = ind.analyze_symbol_technicals("RELIANCE", period="1y", include_dhan=False)
    dt2 = (time.perf_counter() - t1) / 10.0

    assert res1["bars"] == 500
    assert res2 == res1
    assert dt1 > dt2 * 50.0, f"Expected >50x speedup, got {dt1:.6f}s vs {dt2:.6f}s ({dt1 / max(dt2, 1e-9):.1f}x)"

    # Verify OrderedDict eviction caps at _MAX_RESULT_CACHE_ENTRIES (4096) via analyze_symbol_technicals
    first_key = ("RELIANCE", "1y", ind._last_bar_epoch_s(df))
    with ind._CACHE_LOCK:
        for i in range(ind._MAX_RESULT_CACHE_ENTRIES - 1):
            ind._RESULT_CACHE[(f"SYM{i}", "1y", 1700000000 + i)] = (time.monotonic(), {"bars": 1})
    ind.analyze_symbol_technicals("TCS", period="1y", include_dhan=False)
    assert len(ind._RESULT_CACHE) == ind._MAX_RESULT_CACHE_ENTRIES
    assert first_key not in ind._RESULT_CACHE

    # Verify cache clear works cleanly
    ind.clear_indicator_cache()
    assert len(ind._RESULT_CACHE) == 0


_BASELINE_500 = {
    "adx": {"minus_di": 36.8, "plus_di": 24.2, "signal": "WEAK", "trending": False, "value": 24.3},
    "atr": {"atr_pct": 2.19, "level": "NORMAL", "sl_1x": 1080.84, "sl_2x": 1056.65, "sl_3x": 1032.47, "value": 24.18},
    "bars": 500,
    "bb": {"lower": 1118.62, "middle": 1162.78, "near_lower": True, "near_upper": False, "position": -15.4, "signal": "BUY", "squeeze": False, "upper": 1206.93, "width": 7.59},
    "cci": {"signal": "BUY", "value": -233.0},
    "ema200": 1086.17,
    "ema21": 1150.42,
    "ema50": 1127.71,
    "ema9": 1153.36,
    "fibonacci": {"golden_ratio": 1083.33, "levels": {"0": 1208.66, "100": 1005.86, "23.6": 1160.8, "38.2": 1131.19, "50": 1107.26, "61.8": 1083.33, "78.6": 1049.26}, "near_key": True, "nearest": "50", "signal": "BUY"},
    "ichimoku": {"above_cloud": False, "below_cloud": True, "cloud_bottom": 1119.78, "cloud_thick": 2.54, "cloud_top": 1147.89, "in_cloud": False, "kijun": 1140.09, "signal": "SELL", "tenkan": 1155.68, "tk_cross_bull": True},
    "keltner": {"lower": 1106.98, "middle": 1151.28, "signal": "BUY", "upper": 1195.58},
    "macd": {"above_zero": True, "crossover": False, "crossover_down": False, "hist": -8.6783, "signal": "SELL", "signal_line": 18.1079, "value": 9.4295},
    "obv": {"bullish_div": False, "divergence": False, "signal": "SELL", "trend": "DOWN", "value": -2651800.0},
    "pivots": {"above_pivot": False, "pivot": 1131.17, "r1": 1138.91, "r2": 1148.02, "s1": 1122.05, "s2": 1114.31, "signal": "SELL"},
    "price": 1105.02,
    "psar": {"above_price": True, "signal": "SELL", "trend": "DOWN", "value": 1201.66},
    "recommendation": "STRONG_SELL",
    "reversal_prob": 15,
    "rsi": {"near_oversold": True, "overbought": False, "oversold": False, "signal": "NEUTRAL", "turning_up": False, "value": 39.4},
    "score": 0,
    "signals": {"bearish": 10, "bull_pct": 15.4, "bullish": 2, "consensus": "BEAR", "neutral": 1, "total": 13},
    "sma20": 1162.78,
    "sma200": 1093.52,
    "sma50": 1122.94,
    "sr": {"near_resist": False, "near_support": True, "position_pct": 2.2, "resistance": 1208.66, "support": 1102.7},
    "stoch": {"d": 14.5, "k": 2.2, "overbought": False, "oversold": True, "signal": "BUY"},
    "supertrend": {"signal": "SELL", "uptrend": False, "value": 1182.39},
    "symbol": "RELIANCE",
    "trade_plan": {"bias": "STRONG_SELL", "entry": 1105.02, "rr_ratio": 1.5, "sl_1atr": 1129.2, "sl_2atr": 1153.38, "target_1": 1032.48, "target_2": 1008.3},
    "trend_bias": "DOWNTREND",
    "vol_sma": {"average": 237922, "current": 141961, "high_volume": False, "ratio": 0.6},
    "vwap": {"above": False, "diff_pct": -5.22, "signal": "SELL", "value": 1165.94},
    "willr": {"oversold": True, "signal": "BUY", "value": -97.8},
}


def _assert_nested_close(actual, expected, path="root", skip_keys=()):
    if isinstance(expected, dict):
        for k, v in expected.items():
            if k in skip_keys:
                continue
            assert k in actual, f"Missing key {path}.{k}"
            _assert_nested_close(actual[k], v, f"{path}.{k}", skip_keys=skip_keys)
    elif isinstance(expected, float):
        assert abs(actual - expected) <= 1e-9, f"Mismatch at {path}: {actual} != {expected}"
    else:
        assert actual == expected, f"Mismatch at {path}: {actual!r} != {expected!r}"


def test_compute_context_parity_500_bars():
    df = _make_df(500)
    out = ind._ENGINE.compute(df, symbol="RELIANCE")
    assert not hasattr(ind, "_df_to_bars")
    assert "bullish_div" not in out["obv"]
    assert out["supertrend"] == {"value": 1180.1, "signal": "SELL", "uptrend": False}
    _assert_nested_close(out, _BASELINE_500, skip_keys=("bullish_div", "supertrend"))
