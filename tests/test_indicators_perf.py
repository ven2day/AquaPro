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
    res2 = ind.analyze_symbol_technicals("RELIANCE", period="1y", include_dhan=False)
    dt2 = time.perf_counter() - t1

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
