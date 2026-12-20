"""Unit and API tests for Live Mode auto-refresh, post-close settled TTL, and intraday quote overlays."""

from __future__ import annotations

import tempfile
import time
from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd
import pytest


@pytest.fixture()
def isolated_home(monkeypatch):
    with tempfile.TemporaryDirectory() as tmp:
        monkeypatch.setenv("AQUAPRO_HOME", tmp)
        monkeypatch.setenv("TRADINGAGENTS_HOME", tmp)
        from backend.db import ensure_db
        from backend.fast_store import fast_invalidate
        from backend.market_cache import clear_cache

        clear_cache()
        fast_invalidate()
        ensure_db()
        yield tmp


def test_active_watch_registry_normalizes_and_caps(isolated_home):
    from backend.market_cache import get_active_watch_targets, record_active_watch

    record_active_watch("nifty100_plus_csv", interval="4h", wake_if_needed=False)
    record_active_watch("nifty100_plus_csv", interval="2h", wake_if_needed=False)  # maps to same (nifty100_plus_csv, 6mo, 1h)
    record_active_watch("nifty50", interval="1d", wake_if_needed=False)
    record_active_watch("swinglist", interval="1d", wake_if_needed=False)
    record_active_watch("nifty100", interval="1d", wake_if_needed=False)
    record_active_watch("nifty200", interval="4h", wake_if_needed=False)  # 5th unique target -> caps to 4

    targets = get_active_watch_targets()
    assert len(targets) == 4
    assert ("nifty200", "6mo", "1h") == targets[0]
    assert ("nifty100_plus_csv", "6mo", "1h") not in targets  # oldest evicted


def test_extract_latest_bar_converts_utc_intraday_to_ist():
    from backend.market_cache import _extract_latest_bar

    utc_idx = pd.DatetimeIndex(["2026-12-11T09:45:00+00:00"])
    df = pd.DataFrame(
        [{"Open": 100.0, "High": 102.0, "Low": 99.5, "Close": 101.2, "Volume": 1000.0}],
        index=utc_idx,
    )
    assert _extract_latest_bar(df) == "2026-12-11 15:15"


def test_post_close_settled_ttl_logic(isolated_home):
    from backend.market_cache import IST, _is_meta_within_ttl, _localize_ist, expected_latest_trading_day

    now_mono = 10000.0
    exp_day = expected_latest_trading_day()
    # 17:11 IST = 11:41 UTC (post-close settled)
    settled_iso = _localize_ist(datetime(exp_day.year, exp_day.month, exp_day.day, 17, 11, 0)).astimezone(timezone.utc).isoformat()
    # 14:46 IST = 09:16 UTC (pre-close)
    preclose_iso = _localize_ist(datetime(exp_day.year, exp_day.month, exp_day.day, 14, 46, 0)).astimezone(timezone.utc).isoformat()

    settled_meta = {
        "mono_ts": now_mono - 5400.0,  # older than 1800s default TTL
        "fetched_at": settled_iso,
        "latest_bar": exp_day.isoformat(),
    }
    preclose_meta = {
        "mono_ts": now_mono - 5400.0,
        "fetched_at": preclose_iso,
        "latest_bar": exp_day.isoformat(),
    }

    with (
        patch("backend.market_cache.is_nse_open", return_value=False),
        patch("backend.market_cache.expected_latest_trading_day", return_value=exp_day),
        patch("backend.market_cache.is_bar_date_stale", return_value=False),
    ):
        assert _is_meta_within_ttl(settled_meta, 1800.0, now_mono, respect_explicit_ttl=False) is True
        assert _is_meta_within_ttl(preclose_meta, 1800.0, now_mono, respect_explicit_ttl=False) is False
        assert _is_meta_within_ttl(settled_meta, 55.0, now_mono, respect_explicit_ttl=True) is False


def test_overlay_dhan_live_quotes_intraday_patches_and_guards_outliers():
    from backend.market_cache import IST, _localize_ist, overlay_dhan_live_quotes_intraday

    idx = pd.DatetimeIndex(
        [
            _localize_ist(datetime(2026, 12, 11, 13, 15)),
            _localize_ist(datetime(2026, 12, 11, 14, 15)),
        ]
    )
    frames = {
        "INFY.NS": pd.DataFrame(
            [
                {"Open": 1500.0, "High": 1510.0, "Low": 1495.0, "Close": 1505.0, "Volume": 10000.0},
                {"Open": 1505.0, "High": 1512.0, "Low": 1502.0, "Close": 1508.0, "Volume": 12000.0},
            ],
            index=idx,
        ),
        "TCS.NS": pd.DataFrame(
            [
                {"Open": 4000.0, "High": 4020.0, "Low": 3990.0, "Close": 4010.0, "Volume": 5000.0},
                {"Open": 4010.0, "High": 4025.0, "Low": 4005.0, "Close": 4015.0, "Volume": 6000.0},
            ],
            index=idx,
        ),
    }

    class FakeDhan:
        def _resolve(self, sym):
            sec = "1594" if sym == "INFY.NS" else "11536"
            return SimpleNamespace(exchange_segment="NSE_EQ", security_id=sec)

        def get_quote(self, syms):
            return {
                "data": {
                    "NSE_EQ": {
                        # Adjacent next 1h slot (15:15) -> synthesizes forming 15:15 bar
                        "1594": {
                            "last_price": 1525.0,
                            "last_trade_time": "11/12/2026 15:22:00",
                            "ohlc": {"open": 1500.0, "high": 1526.0, "low": 1495.0, "close": 1505.0},
                        },
                        # >25% outlier -> ignored by guard
                        "11536": {
                            "last_price": 2000.0,
                            "last_trade_time": "11/12/2026 14:40:00",
                            "ohlc": {"open": 4000.0, "close": 4015.0},
                        },
                    }
                }
            }

    with (
        patch("backend.brokers.dhan.dhan_ready", return_value=True),
        patch("backend.brokers.dhan.get_dhan_client", return_value=FakeDhan()),
    ):
        updated = overlay_dhan_live_quotes_intraday(frames)

    assert "INFY.NS" in updated
    assert "TCS.NS" not in updated
    infy_df = updated["INFY.NS"]
    assert len(infy_df) == 3
    assert infy_df.index[-1].astimezone(IST).strftime("%H:%M") == "15:15"
    assert float(infy_df["Close"].iloc[-1]) == 1525.0


def test_freshness_report_4h_uses_1h_cache_and_newer_timestamp(isolated_home):
    from backend.market_cache import (
        IST,
        _HISTORY_META,
        _LAST_BULK_REFRESH,
        _ensure_hydrated,
        _localize_ist,
        expected_latest_trading_day,
        get_data_freshness_report,
    )

    _ensure_hydrated()
    exp_day = expected_latest_trading_day()
    settled_dt = _localize_ist(datetime(exp_day.year, exp_day.month, exp_day.day, 17, 15, 0)).astimezone(timezone.utc)
    older_bulk_dt = _localize_ist(datetime(exp_day.year, exp_day.month, exp_day.day, 14, 46, 44)).astimezone(timezone.utc)
    bar_str = f"{exp_day.isoformat()} 15:15"

    _HISTORY_META[("TCS.NS", "6mo", "1h")] = {
        "source": "dhan",
        "fetched_at": settled_dt.isoformat(),
        "fetched_at_ist": settled_dt.astimezone(IST).strftime("%Y-%m-%d %H:%M:%S IST"),
        "latest_bar": bar_str,
        "bars": 500,
        "mono_ts": time.monotonic() - 3600.0,
        "is_stale_bar": False,
    }
    _LAST_BULK_REFRESH["mini:6mo:1h"] = {
        "refreshed_at": older_bulk_dt.isoformat(),
        "refreshed_at_ist": older_bulk_dt.astimezone(IST).strftime("%Y-%m-%d %H:%M:%S IST"),
    }

    with (
        patch("backend.market_cache.is_nse_open", return_value=False),
        patch("backend.market_cache.expected_latest_trading_day", return_value=exp_day),
        patch("backend.market_cache.is_bar_date_stale", return_value=False),
        patch("backend.universe_store.resolve_universe_tickers", return_value=["TCS"]),
    ):
        report = get_data_freshness_report(universe="mini", period="6mo", interval="4h")

    assert report["interval"] == "4h"
    assert report["cache_interval"] == "1h"
    assert report["effective_refreshed_at"] == settled_dt.isoformat()
    cov = report["universe_coverage"]
    assert cov["fresh_symbols"] == 1
    assert cov["stale_symbols"] == 0
    assert cov["symbols"][0]["latest_bar"] == bar_str


def test_recommend_live_mode_bypasses_stale_fast_store(isolated_home, monkeypatch):
    import backend.app  # noqa: F401
    from backend.fast_store import fast_set
    from tests._support import csrf_headers, fresh_test_client, login

    monkeypatch.delenv("TRADINGAGENTS_AUTH_PASSWORD", raising=False)
    monkeypatch.delenv("TRADINGAGENTS_LOCAL_AUTH_SECRET", raising=False)
    monkeypatch.setenv("TRADINGAGENTS_ENV", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_MODE", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_SECRET", "test-auth-secret-not-for-production")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_USERNAME", "test-user")

    old_utc = datetime(2026, 12, 11, 4, 0, 0, tzinfo=timezone.utc).isoformat()
    fast_set(
        "recommend:nifty50:1:4h:1",
        {
            "universe": "nifty50",
            "interval": "4h",
            "strong_buys": [],
            "buys": [],
            "sells": [],
            "strong_sells": [],
            "total_analyzed": 1,
            "total_with_signals": 0,
            "data_freshness": {"refreshed_at": old_utc, "newest_fetched_at": old_utc},
        },
        ttl_seconds=600,
    )

    seen_calls: list[dict] = []

    def fake_prefetch(tickers, period="1y", interval="1d", ttl_seconds=None, max_workers=8, force_refresh=False):
        seen_calls.append({"period": period, "interval": interval, "ttl_seconds": ttl_seconds, "count": len(tickers)})
        return {}

    with fresh_test_client() as client:
        login(client)
        headers = csrf_headers(client)
        with (
            patch("backend.market_cache.is_nse_open", return_value=True),
            patch("backend.universe_store.resolve_universe_tickers", return_value=["RELIANCE"]),
            patch("backend.recommender.prefetch_histories", side_effect=fake_prefetch),
            patch("backend.recommender._analyze_stock", return_value=None),
            patch("backend.fii_dii.get_market_bias", return_value=None),
        ):
            resp = client.get(
                "/api/recommend/?universe=nifty50&interval=4h&live=true&apply_event_filter=false&apply_concentration_check=false",
                headers=headers,
            )

    assert resp.status_code == 200
    body = resp.json()
    assert len(seen_calls) == 1
    assert seen_calls[0]["interval"] == "4h"
    assert seen_calls[0]["period"] == "6mo"
    assert seen_calls[0]["ttl_seconds"] == 55
    assert body["data_freshness"]["live_mode"] is True
    assert body["data_freshness"]["market_open"] is True
