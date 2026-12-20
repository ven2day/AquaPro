"""Tests for Task 2 forming bar handling across indicators, overlays, and Dhan fetch."""

from __future__ import annotations

from datetime import datetime
from unittest.mock import MagicMock, patch

import pandas as pd


def _sample_df(n: int = 50, *, forming_spike: float = 9999.0) -> pd.DataFrame:
    idx = pd.date_range("2026-10-01", periods=n, freq="B")
    closes = [100.0 + i * 0.5 for i in range(n - 1)] + [forming_spike]
    return pd.DataFrame(
        {
            "Open": [c - 0.3 for c in closes],
            "High": [c + 1.0 for c in closes],
            "Low": [c - 1.0 for c in closes],
            "Close": closes,
            "Volume": [100_000.0] * n,
        },
        index=idx,
    )


def test_compute_drops_forming_bar():
    from aquapro.indicators import TechnicalEngine

    df = _sample_df(50, forming_spike=9999.0)
    df.attrs["is_forming"] = True
    res = TechnicalEngine().compute(df, symbol="TEST.NS")

    expected_last_closed_date = df.index[-2].strftime("%Y-%m-%d")
    assert res["forming_dropped"] is True
    assert res["bars"] == 49
    assert res["latest_bar"] == expected_last_closed_date
    assert res["price"] == round(float(df["Close"].iloc[-2]), 2)
    assert res["price"] < 200.0

    # When fewer than minimum bars remain after dropping forming bar, return _empty with forming_dropped=True
    short_df = _sample_df(14, forming_spike=500.0)
    short_df.attrs["is_forming"] = True
    short_res = TechnicalEngine().compute(short_df, symbol="SHORT.NS")
    assert short_res["bars"] == 0
    assert short_res["forming_dropped"] is True


def test_compute_keeps_closed_bar():
    from aquapro.indicators import TechnicalEngine

    df = _sample_df(50, forming_spike=185.0)
    df.attrs["is_forming"] = False
    res = TechnicalEngine().compute(df, symbol="TEST.NS")

    assert res["forming_dropped"] is False
    assert res["bars"] == 50
    assert res["latest_bar"] == df.index[-1].strftime("%Y-%m-%d")
    assert res["price"] == 185.0


def _run_daily_overlay_at(fake_now_ist: datetime) -> pd.DataFrame:
    from types import SimpleNamespace
    from backend.market_cache import overlay_dhan_live_quotes

    idx = pd.date_range("2026-12-10", periods=5, freq="B")
    df = pd.DataFrame(
        {
            "Open": [100.0] * 5,
            "High": [102.0] * 5,
            "Low": [99.0] * 5,
            "Close": [101.0] * 5,
            "Volume": [50_000.0] * 5,
        },
        index=idx,
    )

    class FakeDhan:
        def _resolve(self, sym):
            return SimpleNamespace(exchange_segment="NSE_EQ", security_id="2885")

        def get_quote(self, syms):
            return {
                "data": {
                    "NSE_EQ": {
                        "2885": {
                            "last_price": 103.5,
                            "last_trade_time": fake_now_ist.strftime("%d/%m/%Y %H:%M:%S"),
                            "ohlc": {"open": 102.0, "high": 104.0, "low": 101.0, "close": 103.5},
                            "volume": 90_000,
                        }
                    }
                }
            }

    real_datetime = datetime

    class FrozenDatetime:
        @staticmethod
        def now(tz=None):
            return fake_now_ist

        @staticmethod
        def strptime(s, fmt):
            return real_datetime.strptime(s, fmt)

    with (
        patch("backend.brokers.dhan.dhan_ready", return_value=True),
        patch("backend.brokers.dhan.get_dhan_client", return_value=FakeDhan()),
        patch("backend.market_cache.datetime", FrozenDatetime),
    ):
        updated = overlay_dhan_live_quotes({"RELIANCE.NS": df})
    return updated["RELIANCE.NS"]


def test_overlay_marks_forming_before_1530():
    from backend.market_cache import _localize_ist

    t_10am = _localize_ist(datetime(2026, 12, 17, 10, 0, 0))  # Thursday trading day before 15:30
    patched = _run_daily_overlay_at(t_10am)
    assert patched.attrs.get("is_forming") is True


def test_overlay_marks_closed_after_1530():
    from backend.market_cache import _localize_ist

    t_1545 = _localize_ist(datetime(2026, 12, 17, 15, 45, 0))  # Thursday trading day after 15:30
    patched = _run_daily_overlay_at(t_1545)
    assert patched.attrs.get("is_forming") is False
