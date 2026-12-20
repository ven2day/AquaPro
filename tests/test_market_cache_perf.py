"""Performance & batching tests for backend.market_cache (Tasks 4-6)."""

from __future__ import annotations

from contextlib import contextmanager
import numpy as np
import pandas as pd

from backend import db as db_mod
from backend import fast_store
from backend import market_cache as mc


def _make_ohlcv(n: int = 200, start: str = "2026-01-01", freq: str = "B", base: float = 100.0) -> pd.DataFrame:
    idx = pd.date_range(start, periods=n, freq=freq)
    close = base + np.linspace(0.0, 25.0, n)
    return pd.DataFrame(
        {
            "Open": close - 0.5,
            "High": close + 1.5,
            "Low": close - 1.5,
            "Close": close,
            "Volume": np.full(n, 250_000.0),
        },
        index=idx,
    )


def test_task4_batch_100_symbols_single_sqlite_tx_and_redis_pipeline(tmp_path, monkeypatch):
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    mc.clear_cache()
    db_mod.ensure_db()

    symbols = [f"SYM{i:03d}" for i in range(100)]
    sample_df = _make_ohlcv(120)

    sql_events: list[str] = []
    orig_get_db = db_mod.get_db

    @contextmanager
    def traced_get_db():
        with orig_get_db() as conn:
            conn.set_trace_callback(sql_events.append)
            try:
                yield conn
            finally:
                conn.set_trace_callback(None)

    pipe_calls = {"pipelines": 0, "executes": 0, "setex": 0}

    class FakePipe:
        def setex(self, key, ttl, val):
            pipe_calls["setex"] += 1
            return self

        def execute(self):
            pipe_calls["executes"] += 1
            return []

    class FakeRedis:
        def pipeline(self, transaction=False):
            pipe_calls["pipelines"] += 1
            return FakePipe()

        def mget(self, keys):
            return [None] * len(keys)

    monkeypatch.setattr(db_mod, "get_db", traced_get_db)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(fast_store, "get_redis_client", lambda: FakeRedis())
    monkeypatch.setattr(mc, "dhan_ready", lambda: False, raising=False)

    # Mock yfinance multi-ticker batch return for 100 symbols
    import yfinance as yf

    yf_frames = {f"{s}.NS": sample_df.copy() for s in symbols}

    def fake_download(tickers, period=None, interval=None, group_by=None, threads=None, progress=None):
        return pd.concat(yf_frames, axis=1)

    monkeypatch.setattr(yf, "download", fake_download)
    # Bypass broker dhan imports cleanly inside _prefetch_histories_impl
    import backend.brokers.dhan as dhan_mod

    monkeypatch.setattr(dhan_mod, "dhan_ready", lambda: False)

    out = mc.prefetch_histories(symbols, period="1y", interval="1d", max_workers=4, force_refresh=True)
    assert len(out) == 100

    begins = [s for s in sql_events if "BEGIN IMMEDIATE" in s.upper()]
    commits = [s for s in sql_events if s.upper().strip() == "COMMIT"]
    assert len(begins) == 1, f"Expected 1 BEGIN IMMEDIATE transaction, got {len(begins)}: {begins}"
    assert len(commits) == 1, f"Expected 1 COMMIT, got {len(commits)}: {commits}"
    assert pipe_calls["pipelines"] == 1
    assert pipe_calls["executes"] == 1
    assert pipe_calls["setex"] == 100

    # Also verify _load_df_from_db routes through _load_batch_from_db
    seen_batch: list[list[tuple]] = []
    orig_load_batch = mc._load_batch_from_db

    def tracked_load_batch(keys):
        seen_batch.append(list(keys))
        return orig_load_batch(keys)

    monkeypatch.setattr(mc, "_load_batch_from_db", tracked_load_batch)
    loaded = mc._load_df_from_db(("SYM000.NS", "1y", "1d"))
    assert loaded is not None and len(loaded) == 120
    assert seen_batch == [[("SYM000.NS", "1y", "1d")]]


def test_task5_concurrent_store_cached_and_key_locks_no_deadlock(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import time

    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    mc.clear_cache()

    df = _make_ohlcv(250)
    pending: list = []

    def worker(i: int):
        lk = mc._get_key_lock((f"C{i}.NS", "1y", "1d"))
        with lk:
            return mc._store_cached((f"C{i}.NS", "1y", "1d"), time.monotonic(), df, persist=False, batch=pending)

    # _get_key_lock must not acquire _CACHE_LOCK (no deadlock if _CACHE_LOCK is held)
    with mc._CACHE_LOCK:
        lk_test = mc._get_key_lock(("OUTSIDE.NS", "1y", "1d"))
        assert lk_test is not None

    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=16) as ex:
        metas = list(ex.map(worker, range(50)))
    elapsed = time.perf_counter() - t0
    assert len(metas) == 50
    assert elapsed < 2.0
    for i in range(50):
        assert (f"C{i}.NS", "1y", "1d") in mc._HISTORY_CACHE
