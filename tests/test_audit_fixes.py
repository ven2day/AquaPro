"""Regression tests for the 3-phase AquaPro audit & fix pass."""

from __future__ import annotations

import tempfile
from unittest.mock import MagicMock, patch

import numpy as np
import pandas as pd
import pytest


def _sample_ohlcv(days: int = 400) -> pd.DataFrame:
    idx = pd.date_range("2022-01-03", periods=days, freq="B")
    base = 1000.0 + np.arange(days, dtype=float) * 1.25
    return pd.DataFrame(
        {
            "Open": base - 3.0,
            "High": base + 8.0,
            "Low": base - 7.0,
            "Close": base,
            "Volume": np.full(days, 125_000.0),
        },
        index=idx,
    )


def test_cyclical_monthly_seasonality_no_nameerror():
    from backend.cyclical import analyze_monthly_seasonality

    df = _sample_ohlcv(500)
    with patch("backend.cyclical.get_history", return_value=df):
        out = analyze_monthly_seasonality("RELIANCE", years=5)

    assert "error" not in out
    assert out["ticker"] == "RELIANCE.NS"
    assert out["years_analyzed"] == 5
    assert isinstance(out["months"], list) and len(out["months"]) > 0
    assert "best_months" in out and "worst_months" in out
    assert "current_month" in out


def test_dhan_invalid_token_marks_invalid_and_prefetch_falls_back(monkeypatch):
    with tempfile.TemporaryDirectory() as tmp:
        monkeypatch.setenv("AQUAPRO_HOME", tmp)
        monkeypatch.setenv("TRADINGAGENTS_HOME", tmp)
        monkeypatch.setenv("ATLASPRO_DHAN_CLIENT_ID", "1000001234")
        monkeypatch.setenv("ATLASPRO_DHAN_ACCESS_TOKEN", "bad-expired-jwt-token")
        monkeypatch.delenv("ATLASPRO_DHAN_PIN", raising=False)
        monkeypatch.delenv("ATLASPRO_DHAN_TOTP_SECRET", raising=False)

        from backend.brokers.dhan import DhanApiError, DhanClient, dhan_ready
        from backend.brokers.dhan_instruments import DhanInstrument, register_instruments
        from backend.db import ensure_db
        from backend.market_cache import clear_cache, prefetch_histories

        clear_cache()
        ensure_db()
        register_instruments([
            DhanInstrument("RELIANCE", "2885", "NSE_EQ", "EQUITY", "Reliance Industries"),
            DhanInstrument("TCS", "11536", "NSE_EQ", "EQUITY", "TCS"),
        ])

        bad_resp = MagicMock()
        bad_resp.status_code = 400
        bad_resp.json.return_value = {
            "errorType": "Invalid_Authentication",
            "errorCode": "DH-906",
            "errorMessage": "Invalid Token",
        }

        import asyncio
        from unittest.mock import AsyncMock

        client = DhanClient()
        mock_http = MagicMock()
        mock_http.request = AsyncMock(return_value=bad_resp)
        with patch("backend.brokers.dhan.get_dhan_http_client", return_value=mock_http):
            with pytest.raises(DhanApiError, match="Invalid Token"):
                asyncio.run(client.request("POST", "/charts/historical", {"symbol": "RELIANCE"}))

        # Invalid token must be persisted & reflected immediately by dhan_ready()
        assert dhan_ready() is False

        # Even if dhan_ready starts True and the first probe fails with 400 Invalid Token,
        # prefetch_histories falls back to yf.download rather than spamming dead Dhan calls.
        from backend.brokers.dhan_config import clear_dhan_token_verification_cache
        clear_dhan_token_verification_cache()

        yf_df = pd.concat(
            {
                "RELIANCE.NS": _sample_ohlcv(30),
                "TCS.NS": _sample_ohlcv(30),
            },
            axis=1,
        )
        probe_calls = 0

        def failing_dhan_probe(*args, **kwargs):
            nonlocal probe_calls
            probe_calls += 1
            from backend.brokers.dhan_config import mark_dhan_token_invalid
            mark_dhan_token_invalid("bad-expired-jwt-token", "Dhan API error 400: Invalid Token", "1000001234")
            raise DhanApiError("Dhan API error 400: Invalid Token")

        with (
            patch("backend.brokers.dhan.DhanClient.fetch_ohlcv_dataframe", side_effect=failing_dhan_probe),
            patch("backend.market_cache.yf.download", return_value=yf_df) as mock_yf,
            patch("backend.market_cache.yf.Ticker") as mock_ticker,
        ):
            mock_ticker.return_value.history.return_value = _sample_ohlcv(30)
            res = prefetch_histories(["RELIANCE", "TCS"], period="1mo", interval="1d", force_refresh=True)

        assert "RELIANCE.NS" in res and "TCS.NS" in res
        assert mock_yf.called
        assert probe_calls == 1


def test_canonical_daily_pivot_parity(monkeypatch):
    import backend.app  # noqa: F401
    from tests._support import csrf_headers, fresh_test_client, login

    with tempfile.TemporaryDirectory() as tmp:
        monkeypatch.setenv("AQUAPRO_HOME", tmp)
        monkeypatch.setenv("TRADINGAGENTS_HOME", tmp)
        monkeypatch.delenv("TRADINGAGENTS_AUTH_PASSWORD", raising=False)
        monkeypatch.delenv("TRADINGAGENTS_LOCAL_AUTH_SECRET", raising=False)
        monkeypatch.setenv("TRADINGAGENTS_ENV", "local")
        monkeypatch.setenv("TRADINGAGENTS_AUTH_MODE", "local")
        monkeypatch.setenv("TRADINGAGENTS_AUTH_SECRET", "test-auth-secret-not-for-production")
        monkeypatch.setenv("TRADINGAGENTS_AUTH_USERNAME", "test-user")

        hist = _sample_ohlcv(60)
        with patch("backend.routers.strategies.get_history", return_value=hist):
            with fresh_test_client() as client:
                login(client)
                headers = csrf_headers(client)
                sr_res = client.get("/api/strategies/support-resistance/RELIANCE?period=3mo", headers=headers)
                pp_res = client.get("/api/strategies/pivot-points/RELIANCE", headers=headers)

        assert sr_res.status_code == 200
        assert pp_res.status_code == 200
        sr_json = sr_res.json()
        pp_json = pp_res.json()
        assert sr_json["pivot_points"] == pp_json["pivot_points"]
        assert sr_json["pivot_based_on"] == pp_json["based_on"]


def test_daily_verdict_universe_and_fii_dii_formatting(monkeypatch):
    import backend.app  # noqa: F401
    from tests._support import csrf_headers, fresh_test_client, login

    with tempfile.TemporaryDirectory() as tmp:
        monkeypatch.setenv("AQUAPRO_HOME", tmp)
        monkeypatch.setenv("TRADINGAGENTS_HOME", tmp)
        monkeypatch.delenv("TRADINGAGENTS_AUTH_PASSWORD", raising=False)
        monkeypatch.delenv("TRADINGAGENTS_LOCAL_AUTH_SECRET", raising=False)
        monkeypatch.setenv("TRADINGAGENTS_ENV", "local")
        monkeypatch.setenv("TRADINGAGENTS_AUTH_MODE", "local")
        monkeypatch.setenv("TRADINGAGENTS_AUTH_SECRET", "test-auth-secret-not-for-production")
        monkeypatch.setenv("TRADINGAGENTS_AUTH_USERNAME", "test-user")

        from backend.fii_dii import get_market_bias

        sample_rows = [
            {"date": "2026-12-08", "fii_net": -10230.0, "dii_net": 14879.0},
        ]
        with patch("backend.fii_dii.get_recent_history", return_value=sample_rows):
            bias = get_market_bias()

        assert bias["history_days"] == 1
        assert "₹" in bias["reasoning"]
        assert "−₹10,230 Cr" in bias["reasoning"]
        assert "Rs." not in bias["reasoning"]

        with (
            patch("backend.routers.daily_verdict.compute_daily_verdict", return_value={"verdict": "SELECTIVE", "universe": "nifty50"}) as mock_cv,
            patch("backend.verdict_calibration.snapshot_today"),
            patch("backend.verdict_calibration.backfill_outcomes"),
        ):
            with fresh_test_client() as client:
                login(client)
                headers = csrf_headers(client)
                resp = client.get("/api/daily-verdict/?universe=nifty50", headers=headers)

        assert resp.status_code == 200
        mock_cv.assert_called_once_with(universe="nifty50")
        assert resp.json()["universe"] == "nifty50"


def test_news_rss_cleaning_and_noise_filtering():
    from backend.news_sources import _clean_text, _parse_rss

    assert _clean_text("<b>HDFC Bank &amp; ICICI</b> &nbsp; Q3 profit &ldquo;up&rdquo;") == 'HDFC Bank & ICICI Q3 profit “up”'

    rss_xml = b"""<?xml version="1.0" encoding="UTF-8" ?>
    <rss version="2.0">
      <channel>
        <title>Test Feed</title>
        <item>
          <title>Bollywood Actress Wedding Photos Go Viral &amp; Break Internet</title>
          <description>&lt;p&gt;Celebrity fashion week glamour highlights.&lt;/p&gt;</description>
          <link>https://example.com/fluff</link>
        </item>
        <item>
          <title>RBI holds repo rate; Nifty &amp;amp; Bank Nifty rally &lt;b&gt;1.4%&lt;/b&gt;</title>
          <description>&lt;p&gt;Quarterly FII inflows boost NSE banking stocks.&lt;/p&gt;</description>
          <link>https://example.com/rbi-nifty</link>
        </item>
      </channel>
    </rss>"""

    with patch("backend.news_sources._fetch_feed", return_value=(rss_xml, "application/rss+xml")):
        articles = _parse_rss("test_feed", {"name": "Test Feed", "url": "https://example.com/rss", "enabled": True}, max_items=10)

    assert len(articles) == 1
    assert "RBI holds repo rate" in articles[0]["title"]
    assert "&amp;" not in articles[0]["title"]
    assert "<b>" not in articles[0]["title"]
    assert "<p>" not in articles[0]["summary"]


def test_merged_nifty100_plus_csv_universe_and_canonical_signals(monkeypatch):
    import backend.app  # noqa: F401
    from tests._support import csrf_headers, fresh_test_client, login

    with tempfile.TemporaryDirectory() as tmp:
        monkeypatch.setenv("AQUAPRO_HOME", tmp)
        monkeypatch.setenv("TRADINGAGENTS_HOME", tmp)
        monkeypatch.delenv("TRADINGAGENTS_AUTH_PASSWORD", raising=False)
        monkeypatch.delenv("TRADINGAGENTS_LOCAL_AUTH_SECRET", raising=False)
        monkeypatch.setenv("TRADINGAGENTS_ENV", "local")
        monkeypatch.setenv("TRADINGAGENTS_AUTH_MODE", "local")
        monkeypatch.setenv("TRADINGAGENTS_AUTH_SECRET", "test-auth-secret-not-for-production")
        monkeypatch.setenv("TRADINGAGENTS_AUTH_USERNAME", "test-user")

        from backend.db import ensure_db
        from backend.market_cache import clear_cache

        clear_cache()
        ensure_db()

        df = _sample_ohlcv(240)

        with fresh_test_client() as client:
            login(client)
            headers = csrf_headers(client)

            # Upload a custom CSV containing one Nifty 100 overlap (RELIANCE) and one outside ticker (DIXON)
            c_res = client.post(
                "/api/universes/custom",
                json={"name": "My Swing CSV", "csv_text": "Symbol\nRELIANCE\nDIXON\n"},
                headers=headers,
            )
            assert c_res.status_code == 200

            u_res = client.get("/api/universes/", headers=headers)
            assert u_res.status_code == 200
            u_body = u_res.json()
            assert u_body["items"][0]["slug"] == "nifty100_plus_csv"
            combined_meta = u_body["nifty100_plus_csv"]
            assert combined_meta["is_combined"] is True
            assert combined_meta["csv_total_symbols"] == 2
            assert combined_meta["csv_unique_added"] == 1
            assert combined_meta["count"] == combined_meta["nifty100_count"] + 1

            with (
                patch(
                    "backend.recommender.UNIVERSES",
                    {"nifty50": ["RELIANCE"], "nifty100": ["RELIANCE", "TCS"], "bse250": ["RELIANCE", "TCS"]},
                ),
                patch("backend.recommender.get_history", return_value=df),
            ):
                rec_res = client.get("/api/recommend/?universe=nifty100_plus_csv&min_signals=1", headers=headers)
                assert rec_res.status_code == 200
                rec = rec_res.json()
                assert rec["universe"] == "nifty100_plus_csv"
                assert rec["total_analyzed"] == 3  # RELIANCE, TCS + DIXON
                assert rec["universe_breakdown"] == {
                    "total_symbols": 3,
                    "nifty50_symbols": 1,
                    "nifty100_symbols": 2,
                    "custom_csv_symbols": 2,
                    "custom_lists_count": 1,
                }
                csv_stocks = {row["ticker"]: row for row in rec["csv_stocks"]}
                assert set(csv_stocks.keys()) == {"RELIANCE", "DIXON"}
                assert csv_stocks["RELIANCE"]["in_nifty100"] is True
                assert csv_stocks["RELIANCE"]["in_custom_csv"] is True
                assert csv_stocks["DIXON"]["in_nifty100"] is False
                assert csv_stocks["DIXON"]["in_custom_csv"] is True
                assert csv_stocks["DIXON"]["csv_lists"] == ["My Swing CSV"]
                assert isinstance(csv_stocks["DIXON"]["strategy_tags"], list)
                assert isinstance(csv_stocks["DIXON"]["plain_summary"], str)

