"""Tests for Task 3 daily history gap backfill before live quote overlay."""

from __future__ import annotations

from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd
import pytest


def _daily_frame(dates: list[date], base_price: float = 100.0) -> pd.DataFrame:
    idx = pd.DatetimeIndex([pd.Timestamp(d) for d in dates])
    closes = [base_price + i for i in range(len(dates))]
    return pd.DataFrame(
        {
            "Open": [c - 0.5 for c in closes],
            "High": [c + 1.5 for c in closes],
            "Low": [c - 1.5 for c in closes],
            "Close": closes,
            "Volume": [100_000.0] * len(dates),
        },
        index=idx,
    )


def _seed_cache(symbol: str, base_df: pd.DataFrame) -> None:
    from backend.db import ensure_db
    from backend.market_cache import _ensure_hydrated, _store_cached, clear_cache

    ensure_db()
    clear_cache()
    _ensure_hydrated()
    _store_cached((symbol, "1y", "1d"), 1.0, base_df, source="dhan", persist=True)


def _run_with_frozen_tuesday(tmp_path, monkeypatch, *, base_dates: list[date], delta_dates: list[date]):
    import backend.db as db
    import backend.market_cache as mc

    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_DB_PATH", str(tmp_path / "ta.db"))
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "ta.db"))

    # Pad history to >= 180 bars so incremental branch triggers
    earliest = base_dates[0]
    pad_dates = [d.date() for d in pd.bdate_range(end=pd.Timestamp(earliest) - pd.Timedelta(days=1), periods=185)]
    full_base = _daily_frame(pad_dates + base_dates, base_price=100.0)
    _seed_cache("RELIANCE.NS", full_base)

    # Tuesday Dec 15, 2026 @ 10:15 IST (D = 2026-12-15, D-1 = 2026-12-14 Mon, D-2 = 2026-12-11 Fri, D-3 = 2026-12-10 Thu, D-4 = 2026-12-09 Wed)
    tue_now = mc._localize_ist(datetime(2026, 12, 15, 10, 15, 0))
    real_dt = datetime

    class FrozenDT:
        @staticmethod
        def now(tz=None):
            return tue_now

        @staticmethod
        def strptime(s, fmt):
            return real_dt.strptime(s, fmt)

        combine = staticmethod(real_dt.combine)
        fromisoformat = staticmethod(real_dt.fromisoformat)

    delta_calls: list[str] = []

    class FakeDhan:
        def _resolve(self, sym):
            return SimpleNamespace(exchange_segment="NSE_EQ", security_id="2885")

        def get_quote(self, syms):
            return {
                "data": {
                    "NSE_EQ": {
                        "2885": {
                            "last_price": 325.0,
                            "last_trade_time": "15/12/2026 10:14:55",
                            "ohlc": {"open": 320.0, "high": 326.0, "low": 319.0, "close": 325.0},
                            "volume": 50_000,
                        }
                    }
                }
            }

        async def fetch_ohlcv_dataframe(self, sym, period="5d", interval="1d"):
            delta_calls.append(period)
            return _daily_frame(delta_dates, base_price=290.0)

    with (
        patch("backend.market_cache.datetime", FrozenDT),
        patch("backend.brokers.dhan.dhan_ready", return_value=True),
        patch("backend.brokers.dhan.get_dhan_client", return_value=FakeDhan()),
    ):
        df, _ = mc.get_history_meta("RELIANCE", period="1y", interval="1d", force_refresh=True)
    return df, delta_calls


def test_backfill_three_day_gap(tmp_path, monkeypatch):
    # Base stops at D-4 (Wed Dec 9); Tue morning must backfill Thu Dec 10, Fri Dec 11, Mon Dec 14 before Tue Dec 15 overlay
    base_tail = [date(2026, 12, 9)]
    delta = [date(2026, 12, 10), date(2026, 12, 11), date(2026, 12, 14)]
    df, delta_calls = _run_with_frozen_tuesday(tmp_path, monkeypatch, base_dates=base_tail, delta_dates=delta)

    assert len(delta_calls) == 1
    tail_dates = [pd.Timestamp(d).date() for d in df.index[-5:]]
    assert tail_dates == [
        date(2026, 12, 9),
        date(2026, 12, 10),
        date(2026, 12, 11),
        date(2026, 12, 14),
        date(2026, 12, 15),
    ]


def test_single_day_gap(tmp_path, monkeypatch):
    # Base ends at D-2 (Fri Dec 11); Mon Dec 14 is missing -> delta fills Dec 14 before Dec 15 overlay
    df, delta_calls = _run_with_frozen_tuesday(
        tmp_path, monkeypatch, base_dates=[date(2026, 12, 11)], delta_dates=[date(2026, 12, 14)]
    )
    assert delta_calls == ["5d"]
    assert [pd.Timestamp(d).date() for d in df.index[-3:]] == [
        date(2026, 12, 11),
        date(2026, 12, 14),
        date(2026, 12, 15),
    ]


def test_in_sync_no_gap(tmp_path, monkeypatch):
    # Base ends at D-1 (Mon Dec 14) -> ZERO delta call, overlay runs directly
    df, delta_calls = _run_with_frozen_tuesday(
        tmp_path, monkeypatch, base_dates=[date(2026, 12, 14)], delta_dates=[]
    )
    assert delta_calls == []
    assert [pd.Timestamp(d).date() for d in df.index[-2:]] == [date(2026, 12, 14), date(2026, 12, 15)]


def test_patch_daily_quote_raises_on_gap():
    from backend.market_cache import _patch_daily_quote

    base = _daily_frame([date(2026, 12, 9)])
    with pytest.raises(ValueError, match="Daily history gap"):
        _patch_daily_quote(
            base,
            {"last_trade_time": "15/12/2026 10:15:00", "volume": 1000},
            {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5},
            100.5,
        )
