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
    mc._ensure_hydrated()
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
    db_mod.ensure_db()
    mc._ensure_hydrated()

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


def _reference_merge(base_df: pd.DataFrame, delta_df: pd.DataFrame, normalizer, max_rows: int) -> pd.DataFrame | None:
    base = normalizer(mc._sanitize_ohlcv_df(base_df))
    delta = normalizer(mc._sanitize_ohlcv_df(delta_df))
    if base.empty or delta.empty:
        return base if not base.empty else delta
    overlap = base.index.intersection(delta.index)
    for dt in overlap:
        b_close = float(base.loc[dt, "Close"])
        d_close = float(delta.loc[dt, "Close"])
        if b_close > 0 and abs(d_close - b_close) / b_close > 0.25:
            return None
    cols = ["Open", "High", "Low", "Close", "Volume"]
    combined = pd.concat([base[cols], delta[cols]])
    combined = combined[~combined.index.duplicated(keep="last")].sort_index()
    if max_rows is not None and len(combined) > max_rows:
        combined = combined.iloc[-max_rows:]
    return mc._sanitize_ohlcv_df(combined)


def test_task6_vectorized_merge_byte_for_byte_parity():
    # 200-bar daily base + 20-bar tail overlapping on last 5 bars
    full_daily = _make_ohlcv(215, start="2026-01-01", freq="B")
    base_d = full_daily.iloc[:200].copy()
    tail_d = full_daily.iloc[195:].copy()
    tail_d["Close"] = tail_d["Close"] * 1.01
    tail_d["Volume"] = tail_d["Volume"] + 1234.0

    got_d = mc._merge_incremental_tail(base_d, tail_d, max_rows=320)
    ref_d = _reference_merge(base_d, tail_d, mc._normalize_daily_index, max_rows=320)
    assert got_d is not None and ref_d is not None
    pd.testing.assert_frame_equal(got_d, ref_d)
    assert got_d.to_json() == ref_d.to_json()

    # Intraday 200-bar base + 20-bar tail overlapping on last 5 bars
    full_1h = _make_ohlcv(215, start="2026-01-01 09:15", freq="1h")
    base_h = full_1h.iloc[:200].copy()
    tail_h = full_1h.iloc[195:].copy()
    tail_h["Close"] = tail_h["Close"] * 0.995

    got_h = mc._merge_intraday_incremental_tail(base_h, tail_h, max_rows=205)
    ref_h = _reference_merge(base_h, tail_h, mc._normalize_intraday_index, max_rows=205)
    assert got_h is not None and ref_h is not None
    pd.testing.assert_frame_equal(got_h, ref_h)
    assert got_h.to_json() == ref_h.to_json()

    # >25% split divergence returns None
    split_tail = tail_d.copy()
    split_tail.iloc[0, split_tail.columns.get_loc("Close")] *= 1.5
    assert mc._merge_incremental_tail(base_d, split_tail) is None
    split_h = tail_h.copy()
    split_h.iloc[0, split_h.columns.get_loc("Close")] *= 0.5
    assert mc._merge_intraday_incremental_tail(base_h, split_h) is None


def test_task13_hoist_calendar_dedupe_sanitize_and_consolidate_overlays(tmp_path, monkeypatch):
    from datetime import date, datetime, timedelta, timezone
    from unittest.mock import MagicMock, patch

    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    mc.clear_cache()
    db_mod.ensure_db()
    mc._ensure_hydrated()

    # 1. Second _sanitize_ohlcv_df pass skips re-work via aquapro_sanitized attr
    raw_df = _make_ohlcv(25)
    s1 = mc._sanitize_ohlcv_df(raw_df)
    assert s1.attrs.get("aquapro_sanitized") is True
    s2 = mc._sanitize_ohlcv_df(s1)
    assert s2 is s1

    # 2. _parse_dhan_quote_date dispatches to _parse_dhan_quote_datetime_ist
    dt_ist = mc._parse_dhan_quote_datetime_ist("07/12/2026 15:45:12")
    assert dt_ist.year == 2026 and dt_ist.month == 12 and dt_ist.day == 7 and dt_ist.hour == 15
    assert mc._parse_dhan_quote_date("07/12/2026 15:45:12") == pd.Timestamp("2026-12-07")

    # 3. Calendar calls hoisted to 1 per batch across 40 symbols in _prefetch_histories_impl & get_data_freshness_report
    syms = [f"H{i:02d}" for i in range(40)]
    old_ts = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    for sym in syms:
        k = (f"{sym}.NS", "1y", "1d")
        mc._HISTORY_META[k] = {
            "source": "test",
            "fetched_at": old_ts,
            "fetched_at_ist": "2026-12-19 16:00:00 IST",
            "latest_bar": "2026-12-18",
            "bars": 200,
            "mono_ts": 0.0,  # forces post-close TTL branch which checks is_nse_open/expected_latest_trading_day
            "is_stale_bar": False,
        }
        mc._HISTORY_CACHE[k] = (0.0, s1.copy())

    cal_counts = {"open": 0, "exp": 0}

    def counted_open():
        cal_counts["open"] += 1
        return False

    def counted_exp():
        cal_counts["exp"] += 1
        return date(2026, 12, 18)

    with (
        patch("backend.market_cache.is_nse_open", side_effect=counted_open),
        patch("backend.market_cache.expected_latest_trading_day", side_effect=counted_exp),
        patch("backend.universe_store.resolve_universe_tickers", return_value=syms),
    ):
        report = mc.get_data_freshness_report(universe="mini", period="1y", interval="1d")
        assert report["universe_coverage"]["total_symbols"] == 40
        assert cal_counts["open"] <= 4  # O(1), not O(N=40)
        assert cal_counts["exp"] <= 4

        cal_counts["open"] = 0
        cal_counts["exp"] = 0
        prefetched = mc.prefetch_histories(syms, period="1y", interval="1d", max_workers=2)
        assert len(prefetched) == 40
        assert cal_counts["open"] <= 2
        assert cal_counts["exp"] == 1

    # 4. Shared _overlay_dhan_live_quotes_common powers both daily & intraday overlays
    from backend.brokers.dhan_instruments import DhanInstrument, register_instruments

    register_instruments([DhanInstrument("RELIANCE", "2885", "NSE_EQ", "EQUITY", "Reliance")])
    mock_client = MagicMock()
    mock_client._resolve.return_value = DhanInstrument("RELIANCE", "2885", "NSE_EQ", "EQUITY", "Reliance")
    mock_client.get_quote.return_value = {
        "data": {
            "NSE_EQ": {
                "2885": {
                    "last_price": 146.0,
                    "volume": 500000,
                    "last_trade_time": "20/02/2026 14:20:00",
                    "ohlc": {"open": 125.0, "high": 147.0, "low": 124.0, "close": 145.0},
                }
            }
        }
    }
    daily_base = _make_ohlcv(10, start="2026-02-05", freq="B", base=100.0)
    with (
        patch("backend.brokers.dhan.dhan_ready", return_value=True),
        patch("backend.brokers.dhan.get_dhan_client", return_value=mock_client),
    ):
        patched_d = mc.overlay_dhan_live_quotes({"RELIANCE.NS": daily_base})
        assert "RELIANCE.NS" in patched_d and float(patched_d["RELIANCE.NS"]["Close"].iloc[-1]) == 146.0

        h1 = _make_ohlcv(5, start="2026-02-20 09:15", freq="1h", base=120.0)
        patched_h = mc.overlay_dhan_live_quotes_intraday({"RELIANCE.NS": h1})
        assert "RELIANCE.NS" in patched_h and float(patched_h["RELIANCE.NS"]["Close"].iloc[-1]) == 146.0
