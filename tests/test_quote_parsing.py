"""Task 6: Never synthesize phantom bars from unparseable Dhan quote timestamps."""

from __future__ import annotations

import logging
from datetime import datetime
from unittest.mock import patch

import pandas as pd
import pytest

from backend.brokers.dhan_instruments import DhanInstrument, register_instruments
from backend.market_cache import (
    IST,
    _localize_ist,
    _parse_dhan_quote_date,
    _parse_dhan_quote_datetime_ist,
    _patch_daily_quote,
    _patch_intraday_quote,
    overlay_dhan_live_quotes,
    overlay_dhan_live_quotes_intraday,
)


def _daily_base() -> pd.DataFrame:
    return pd.DataFrame(
        [{"Open": 100.0, "High": 102.0, "Low": 99.0, "Close": 101.0, "Volume": 1000.0}],
        index=pd.DatetimeIndex([pd.Timestamp("2026-12-17")]),
    )


def _intraday_base() -> pd.DataFrame:
    return pd.DataFrame(
        [{"Open": 100.0, "High": 102.0, "Low": 99.0, "Close": 101.0, "Volume": 1000.0}],
        index=pd.DatetimeIndex([_localize_ist(datetime(2026, 12, 18, 10, 15))]),
    )


def test_unparseable_timestamp_skips_overlay(caplog):
    iso_with_t = "2026-12-18T11:30:00Z"
    with pytest.raises(ValueError, match="unparseable Dhan quote timestamp"):
        _parse_dhan_quote_datetime_ist(iso_with_t)
    with pytest.raises(ValueError, match="unparseable Dhan quote timestamp"):
        _parse_dhan_quote_date(iso_with_t)
    with pytest.raises(ValueError):
        _parse_dhan_quote_datetime_ist("")

    daily_base = _daily_base()
    intraday_base = _intraday_base()
    quote = {"last_trade_time": iso_with_t, "last_price": 105.0, "ohlc": {"open": 102.0, "high": 106.0, "low": 101.0}}

    caplog.set_level(logging.WARNING, logger="aquapro.market_cache")
    assert _patch_daily_quote(daily_base, quote, quote["ohlc"], 105.0) is None
    assert _patch_intraday_quote(intraday_base, quote, quote["ohlc"], 105.0) is None
    assert any(iso_with_t in rec.message for rec in caplog.records if rec.levelno >= logging.WARNING)

    register_instruments([DhanInstrument("RELIANCE", "2885", "NSE_EQ", "EQUITY", "Reliance Industries")])

    class FakeClient:
        def _resolve(self, sym):
            return DhanInstrument("RELIANCE", "2885", "NSE_EQ", "EQUITY", "Reliance Industries")

        def get_quote(self, syms):
            return {"data": {"NSE_EQ": {"2885": quote}}}

    with (
        patch("backend.brokers.dhan.dhan_ready", return_value=True),
        patch("backend.brokers.dhan.get_dhan_client", return_value=FakeClient()),
    ):
        assert overlay_dhan_live_quotes({"RELIANCE.NS": daily_base}) == {}
        assert overlay_dhan_live_quotes_intraday({"RELIANCE.NS": intraday_base}) == {}
    assert len(daily_base) == 1 and float(daily_base["Close"].iloc[-1]) == 101.0
    assert len(intraday_base) == 1 and float(intraday_base["Close"].iloc[-1]) == 101.0


def test_valid_timestamp_still_works():
    dt = _parse_dhan_quote_datetime_ist("18/12/2026 11:30:00")
    assert dt.tzinfo is not None
    assert dt.year == 2026 and dt.month == 12 and dt.day == 18 and dt.hour == 11 and dt.minute == 30
    assert _parse_dhan_quote_date("18/12/2026 11:30:00") == pd.Timestamp("2026-12-18")

    daily_base = _daily_base()
    q_daily = {"last_trade_time": "18/12/2026 11:30:00", "last_price": 103.5, "volume": 2500}
    patched_d = _patch_daily_quote(daily_base, q_daily, {"open": 102.0, "high": 104.0, "low": 101.5}, 103.5)
    assert patched_d is not None
    assert len(patched_d) == 2
    assert pd.Timestamp(patched_d.index[-1]).date().isoformat() == "2026-12-18"

    intraday_base = _intraday_base()
    patched_i = _patch_intraday_quote(intraday_base, q_daily, {"open": 102.0}, 103.5)
    assert patched_i is not None
    assert len(patched_i) == 2
    assert pd.Timestamp(patched_i.index[-1]).hour == 11 and pd.Timestamp(patched_i.index[-1]).minute == 15
