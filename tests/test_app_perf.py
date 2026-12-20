"""Tests for FastAPI app compression, ORJSONResponse, and startup (Tasks 11-12)."""

from __future__ import annotations

from unittest.mock import patch

from fastapi.responses import ORJSONResponse


def test_task11_gzip_and_orjson_compression_ratio(tmp_path, monkeypatch):
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    monkeypatch.delenv("TRADINGAGENTS_AUTH_PASSWORD", raising=False)
    monkeypatch.delenv("TRADINGAGENTS_LOCAL_AUTH_SECRET", raising=False)
    monkeypatch.setenv("TRADINGAGENTS_ENV", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_MODE", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_SECRET", "test-auth-secret-not-for-production")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_USERNAME", "test-user")

    import backend.app as app_mod
    from tests._support import fresh_test_client, login

    assert app_mod.app.router.default_response_class is ORJSONResponse

    # Build >200KB realistic OHLCV payload served through /api/market-data/history/RELIANCE
    import numpy as np
    import pandas as pd

    n = 2500
    idx = pd.date_range("2016-01-01", periods=n, freq="B")
    close = 1000.0 + np.cumsum(np.sin(np.arange(n)) * 2.0)
    big_df = pd.DataFrame(
        {"Open": close - 1.0, "High": close + 2.0, "Low": close - 2.0, "Close": close, "Volume": np.full(n, 500_000.0)},
        index=idx,
    )
    meta = {"source": "test", "fetched_at": "2026-12-20T00:00:00Z", "fetched_at_ist": "2026-12-20 05:30:00 IST", "latest_bar": "2026-12-20", "bars": n, "cache_hit": True, "is_stale_bar": False}

    with fresh_test_client() as client:
        login(client)
        with patch("backend.routers.market_data.get_history_meta", return_value=(big_df, meta)):
            r_raw = client.get(
                "/api/market-data/chart/RELIANCE",
                headers={"Accept-Encoding": "identity"},
            )
            r_gzip = client.get(
                "/api/market-data/chart/RELIANCE",
                headers={"Accept-Encoding": "gzip"},
            )
            assert r_raw.status_code == 200
            assert r_gzip.status_code == 200
            assert r_gzip.headers.get("content-encoding") == "gzip"
            raw_len = len(r_raw.content)
            # httpx decodes r_gzip.content automatically; check Content-Length header from GZipMiddleware
            wire_len_hdr = int(r_gzip.headers.get("content-length") or 0)
            assert raw_len > 200_000, f"Expected >200KB raw OHLCV JSON, got {raw_len}"
            assert 0 < wire_len_hdr < 40_000, f"Expected wire size <40KB, got {wire_len_hdr}"
