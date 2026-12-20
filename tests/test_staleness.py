"""Task 4: Bar staleness by bar age (intraday) and session expectations (daily/closed)."""

from __future__ import annotations

import time
from datetime import date, datetime

import pandas as pd

from backend.market_cache import IST, _is_meta_within_ttl, is_bar_stale


def test_1h_bar_stale_3h_later_during_session():
    bar_ts = pd.Timestamp("2026-12-18 10:15", tz=IST)
    now_ist = pd.Timestamp("2026-12-18 15:00", tz=IST)  # Friday 15:00 (NSE open)
    assert is_bar_stale(bar_ts, "1h", now_ist) is True


def test_1h_bar_fresh_30min_later():
    bar_ts = pd.Timestamp("2026-12-18 10:15", tz=IST)
    now_ist = pd.Timestamp("2026-12-18 10:45", tz=IST)  # Friday 10:45 (NSE open)
    assert is_bar_stale(bar_ts, "1h", now_ist) is False


def test_1h_bar_weekend_after_session():
    friday_midday_bar = pd.Timestamp("2026-12-18 10:15", tz=IST)
    friday_closing_bar = pd.Timestamp("2026-12-18 15:15", tz=IST)
    saturday = pd.Timestamp("2026-12-19 11:00", tz=IST)  # NSE closed

    assert is_bar_stale(friday_midday_bar, "1h", saturday) is True
    assert is_bar_stale(friday_closing_bar, "1h", saturday) is False


def test_daily_bar_fresh_after_1530():
    d_minus_1 = pd.Timestamp("2026-12-17", tz=IST)  # Thursday
    before_close = pd.Timestamp("2026-12-18 10:00", tz=IST)  # Friday 10:00
    after_close = pd.Timestamp("2026-12-18 15:45", tz=IST)  # Friday 15:45

    assert is_bar_stale(d_minus_1, "1d", before_close) is False
    assert is_bar_stale(d_minus_1, "1d", after_close) is True


def test_meta_within_ttl_still_rejects_stale_bar():
    now_mono = time.monotonic()
    stale_bar_meta = {
        "mono_ts": now_mono - 10.0,  # within 300s TTL, but bar is 4h45m old during open session
        "latest_bar": "2026-12-18 10:15",
        "interval": "1h",
    }
    fresh_bar_meta = {
        "mono_ts": now_mono - 10.0,
        "latest_bar": "2026-12-18 14:15",
        "interval": "1h",
    }
    now_open = pd.Timestamp("2026-12-18 15:00", tz=IST)
    assert _is_meta_within_ttl(stale_bar_meta, 300.0, now_mono, interval="1h", now_ist=now_open) is False
    assert _is_meta_within_ttl(fresh_bar_meta, 300.0, now_mono, interval="1h", now_ist=now_open) is True
