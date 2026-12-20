"""Tests for Task 1 NSE holiday calendar extension and fail-closed loading."""

from __future__ import annotations

import builtins
import importlib
import logging
import sys
from datetime import date

import pytest


def test_republic_day_2027_is_closed():
    from tradingagents.utils.market_calendar import is_trading_day

    assert is_trading_day(date(2027, 1, 26)) is False


def test_regular_weekday_2027_is_open():
    from tradingagents.utils.market_calendar import is_trading_day

    # Tuesday, Feb 9, 2027 — regular non-holiday trading day
    assert is_trading_day(date(2027, 2, 9)) is True


def test_calendar_covers_2028():
    from tradingagents.utils.market_calendar import NSE_HOLIDAYS

    assert max(NSE_HOLIDAYS) >= date(2028, 1, 1)


def test_fallback_is_removed(monkeypatch):
    import backend.market_cache as mc

    real_import = builtins.__import__

    def _failing_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "tradingagents.utils.market_calendar":
            raise ImportError("simulated calendar load failure")
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.delitem(sys.modules, "tradingagents.utils.market_calendar", raising=False)
    monkeypatch.setattr(builtins, "__import__", _failing_import)
    try:
        with pytest.raises(ImportError, match="simulated calendar load failure"):
            importlib.reload(mc)
    finally:
        monkeypatch.undo()
        importlib.reload(mc)


def test_startup_calendar_horizon_warns_and_refuses_short_window(caplog):
    from backend.app import check_nse_holiday_calendar
    from tradingagents.utils.market_calendar import NSE_HOLIDAYS

    max_h = max(NSE_HOLIDAYS)
    # Within 60 days (<90d, >=14d): logs WARNING, does not raise
    with caplog.at_level(logging.WARNING):
        from datetime import timedelta

        check_nse_holiday_calendar(today=max_h - timedelta(days=60))
    assert any("NSE_HOLIDAYS coverage ends" in r.message for r in caplog.records)

    # Under 14 days: raises RuntimeError to refuse startup
    with pytest.raises(RuntimeError, match="minimum 14d required"):
        check_nse_holiday_calendar(today=max_h - timedelta(days=10))
