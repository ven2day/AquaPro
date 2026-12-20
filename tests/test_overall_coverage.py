"""Additional unit coverage for daily_verdict, calendar_data, fii_dii, verdict_calibration."""

from __future__ import annotations

from datetime import date
from unittest.mock import patch


def test_daily_verdict_decision_branches(tmp_path, monkeypatch):
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))

    from backend.db import ensure_db
    from backend.daily_verdict import compute_daily_verdict

    ensure_db()

    with (
        patch("backend.fast_store.fast_get", return_value=None),
        patch("backend.fast_store.fast_set", return_value=None),
        patch("backend.market_cache._ttl_seconds", return_value=300),
        patch("backend.fii_dii.get_market_bias", return_value={"bias": "BEARISH", "confidence": "HIGH", "today_fii_net": -9000.0}),
        patch(
            "backend.calendar_data.get_market_events_in_range",
            return_value=[
                {"date": date.today().isoformat(), "type": "BUDGET"},
                {"date": date.today().isoformat(), "type": "RBI_POLICY"},
                {"date": date.today().isoformat(), "type": "FOMC"},
                {"date": date.today().isoformat(), "type": "FNO_EXPIRY"},
            ],
        ),
        patch("backend.concentration.get_concentration_summary", return_value={"risk_level": "HIGH", "concentrated_sectors": ["IT"]}),
        patch("backend.recommender.recommend", return_value={"strong_buys": [], "buys": [], "sells": []}),
    ):
        v_red = compute_daily_verdict(force_refresh=True, universe="nifty50")
        assert v_red["verdict"] == "RED"

    with (
        patch("backend.fast_store.fast_get", return_value=None),
        patch("backend.fast_store.fast_set", return_value=None),
        patch("backend.market_cache._ttl_seconds", return_value=300),
        patch("backend.fii_dii.get_market_bias", return_value={"bias": "BULLISH", "confidence": "HIGH", "today_fii_net": 5000.0}),
        patch("backend.calendar_data.get_market_events_in_range", return_value=[]),
        patch("backend.concentration.get_concentration_summary", return_value={"risk_level": "LOW"}),
        patch(
            "backend.recommender.recommend",
            return_value={"strong_buys": [{"confidence": "HIGH"}] * 4, "buys": [], "sells": []},
        ),
    ):
        v_green = compute_daily_verdict(force_refresh=True, universe="nifty100_plus_csv")
        assert v_green["verdict"] == "GREEN"

    with (
        patch("backend.fast_store.fast_get", return_value=None),
        patch("backend.fast_store.fast_set", return_value=None),
        patch("backend.market_cache._ttl_seconds", return_value=300),
        patch("backend.fii_dii.get_market_bias", return_value={"bias": "MIXED", "confidence": "LOW"}),
        patch("backend.calendar_data.get_market_events_in_range", return_value=[]),
        patch("backend.concentration.get_concentration_summary", return_value={"risk_level": "LOW"}),
        patch(
            "backend.recommender.recommend",
            return_value={"strong_buys": [{"confidence": "HIGH"}] * 3, "buys": [], "sells": []},
        ),
    ):
        v_yellow = compute_daily_verdict(force_refresh=True, universe="midcap")
        assert v_yellow["verdict"] == "YELLOW"

    with (
        patch("backend.fast_store.fast_get", return_value=None),
        patch("backend.fast_store.fast_set", return_value=None),
        patch("backend.market_cache._ttl_seconds", return_value=300),
        patch("backend.fii_dii.get_market_bias", return_value={"bias": "NEUTRAL", "confidence": "LOW"}),
        patch("backend.calendar_data.get_market_events_in_range", return_value=[]),
        patch("backend.concentration.get_concentration_summary", return_value={"risk_level": "LOW"}),
        patch(
            "backend.recommender.recommend",
            return_value={"strong_buys": [{"confidence": "HIGH"}], "buys": [], "sells": []},
        ),
    ):
        v_quiet = compute_daily_verdict(force_refresh=True, universe="niftynext50")
        assert v_quiet["verdict"] == "YELLOW"


def test_calendar_and_fii_dii_helpers(tmp_path, monkeypatch):
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    from backend.db import ensure_db
    from backend.calendar_data import get_event_filter_for_ticker, get_market_events_in_range, get_today_events, get_upcoming_events
    from backend.fii_dii import get_market_bias

    ensure_db()
    today_ev = get_today_events()
    rng_ev = get_market_events_in_range(date(2026, 1, 1), date(2026, 12, 31))
    up_ev = get_upcoming_events(days_ahead=30)
    flt_ev = get_event_filter_for_ticker("RELIANCE", days_ahead=5)
    assert isinstance(today_ev, list)
    assert isinstance(rng_ev, list)
    assert isinstance(up_ev, dict) and "market_events" in up_ev
    assert isinstance(flt_ev, dict) and "has_event" in flt_ev

    with patch(
        "backend.fii_dii.get_recent_history",
        return_value=[
            {"date": "2026-12-18", "fii_net": 3200.0, "dii_net": 1100.0},
            {"date": "2026-12-17", "fii_net": 2100.0, "dii_net": 900.0},
        ],
    ):
        b = get_market_bias()
        assert b["bias"] in {"BULLISH", "BEARISH", "MIXED", "NEUTRAL"}
