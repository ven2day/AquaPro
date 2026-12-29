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


def test_task12_staggered_warmup_skips_populated_and_spaces_calls(tmp_path, monkeypatch):
    import asyncio
    import time

    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))

    from backend.db import ensure_db
    import backend.app as app_mod
    from backend import cyclical, daily_verdict, decision_desk, nse_delivery, recommender, sector_radar, sr_scanner, symbol_backtest
    from backend.routers import orderblocks

    ensure_db()

    # Pre-populate cyclical & sector_radar caches so those 2 tasks MUST be skipped cleanly
    cyclical._OPPORTUNITIES_CACHE[("k", 1, 2, 3)] = (time.monotonic(), {"ok": True})
    cyclical._SECTOR_ROTATION_CACHE[("k", 3)] = (time.monotonic(), {"ok": True})
    sector_radar._RADAR_CACHE["populated"] = (time.monotonic(), {"ok": True})
    symbol_backtest._UNIVERSE_AUDIT_CACHE.clear()
    daily_verdict._VERDICT_MEM_CACHE.clear()
    decision_desk.clear_decision_cache()
    nse_delivery._LAST_SYNC_MONO = 0.0

    called: list[str] = []

    with (
        patch("backend.cyclical.warm_cyclical_caches", side_effect=lambda: called.append("cyclical")),
        patch.object(sr_scanner, "scan_universe_support_resistance", side_effect=lambda **kw: called.append("sr_scan")),
        patch("backend.nse_delivery.ensure_delivery_cache_warm", side_effect=lambda min_dates=10: called.append("delivery")),
        patch("backend.sector_radar.warm_sector_radar_cache", side_effect=lambda: called.append("sector")),
        patch.object(recommender, "recommend", side_effect=lambda **kw: called.append("recommend")),
        patch.object(daily_verdict, "compute_daily_verdict", side_effect=lambda **kw: called.append("daily_verdict")),
        patch.object(decision_desk, "build_decision_board", side_effect=lambda **kw: called.append("decision_board")),
        patch.object(orderblocks, "get_orderblock_terminal", side_effect=lambda **kw: called.append(f"ob:{kw['interval']}")),
        patch("backend.symbol_backtest.warm_universe_audit_cache", side_effect=lambda: called.append("audit")),
        patch("backend.fast_store.fast_get", side_effect=lambda k: {"cached": True} if k.endswith(":15m:1") else None),
    ):
        asyncio.run(app_mod._run_staggered_warmup(spacing_seconds=0.01))

    assert "cyclical" not in called
    assert "sector" not in called
    assert "ob:15m" not in called
    assert called == ["sr_scan", "delivery", "recommend", "daily_verdict", "decision_board", "ob:1d", "audit"]


def test_health_and_auth_status_are_async_and_nonblocking(tmp_path, monkeypatch):
    import inspect

    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_ENV", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_MODE", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_SECRET", "test-auth-secret-not-for-production")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_USERNAME", "test-user")

    import backend.app as app_mod
    import backend.auth as auth_mod
    import backend.routers.auth as auth_router_mod
    from tests._support import fresh_test_client, login

    assert inspect.iscoroutinefunction(app_mod.health)
    assert inspect.iscoroutinefunction(auth_router_mod.status)
    assert inspect.iscoroutinefunction(auth_mod.valid_session_async)

    with fresh_test_client() as client:
        r_health = client.get("/api/health")
        assert r_health.status_code == 200
        assert r_health.json()["status"] == "ok"

        r_deep = client.get("/api/health?deep=true")
        assert r_deep.status_code == 200
        assert r_deep.json()["database"]["ok"] is True

        r_unauth = client.get("/api/auth/status")
        assert r_unauth.status_code == 200
        assert r_unauth.json() == {"authenticated": False, "csrf_token": None}

        login(client)
        r_auth = client.get("/api/auth/status")
        assert r_auth.status_code == 200
        assert r_auth.json()["authenticated"] is True
        assert r_auth.json()["csrf_token"]


def test_lifespan_survives_dhan_startup_failure(tmp_path, monkeypatch):
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_ENV", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_MODE", "local")
    monkeypatch.delenv("TRADINGAGENTS_AUTH_PASSWORD", raising=False)
    monkeypatch.delenv("TRADINGAGENTS_AUTH_SECRET", raising=False)
    monkeypatch.delenv("TRADINGAGENTS_LOCAL_AUTH_SECRET", raising=False)

    from tests._support import fresh_test_client

    with patch("backend.brokers.dhan_auth.ensure_dhan_token_on_startup", side_effect=RuntimeError("dhan hung")):
        with fresh_test_client() as client:
            r = client.get("/api/health")
            assert r.status_code == 200
            assert r.json()["status"] == "ok"
