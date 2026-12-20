"""Tests for Task 16 router consolidation and 308 Permanent Redirects."""

from __future__ import annotations

from unittest.mock import patch

from tests._support import csrf_headers, fresh_test_client, login


def _setup_isolated_db(tmp_path, monkeypatch):
    import backend.db as db

    db_file = str(tmp_path / "trading_agent.db")
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_DB_PATH", db_file)
    monkeypatch.setattr(db, "DB_PATH", db_file)


def test_consolidated_calibration_routes_and_308_redirects(tmp_path, monkeypatch):
    _setup_isolated_db(tmp_path, monkeypatch)

    with fresh_test_client() as client:
        login(client)
        headers = csrf_headers(client)

        with patch(
            "backend.routers.signal_performance.compute_confidence_calibration",
            return_value={"brier": 0.12, "bins": []},
        ) as mock_conf:
            r_new = client.get("/api/signal-performance/confidence-calibration?window_days=90&source=paper")
            assert r_new.status_code == 200
            assert r_new.json() == {"brier": 0.12, "bins": []}

            r_old = client.get("/api/confidence-calibration/?window_days=90&source=paper", follow_redirects=False)
            assert r_old.status_code == 308
            assert r_old.headers["location"] == "/api/signal-performance/confidence-calibration?window_days=90&source=paper"

            r_follow = client.get("/api/confidence-calibration/?window_days=90&source=paper", follow_redirects=True)
            assert r_follow.status_code == 200
            assert mock_conf.call_count == 2

        with patch(
            "backend.routers.signal_performance.compute_verdict_calibration",
            return_value={"accuracy": 0.65, "snapshots": []},
        ), patch("backend.routers.signal_performance.backfill_verdict_outcomes", return_value={"updated": 0}), patch(
            "backend.routers.signal_performance.snapshot_verdict_today", return_value={"ok": True}
        ):
            assert client.get("/api/signal-performance/verdict-calibration?window_days=30").status_code == 200
            r_old_v = client.get("/api/verdict-calibration/?window_days=30", follow_redirects=False)
            assert r_old_v.status_code == 308
            assert r_old_v.headers["location"] == "/api/signal-performance/verdict-calibration?window_days=30"

            r_snap_old = client.post("/api/verdict-calibration/snapshot", headers=headers, follow_redirects=False)
            assert r_snap_old.status_code == 308
            assert r_snap_old.headers["location"] == "/api/signal-performance/verdict-calibration/snapshot"
            assert client.post("/api/verdict-calibration/snapshot", headers=headers, follow_redirects=True).status_code == 200

            r_back_old = client.post("/api/verdict-calibration/backfill?max_age_days=14", headers=headers, follow_redirects=False)
            assert r_back_old.status_code == 308
            assert r_back_old.headers["location"] == "/api/signal-performance/verdict-calibration/backfill?max_age_days=14"


def test_consolidated_threshold_scan_and_308_redirect(tmp_path, monkeypatch):
    _setup_isolated_db(tmp_path, monkeypatch)

    with fresh_test_client() as client:
        login(client)
        headers = csrf_headers(client)

        with patch("backend.routers.auto_scanner.run_scan", return_value={"hits": ["TCS"], "count": 1}) as mock_scan:
            payload = {"universe": "nifty50", "strategies": ["gap"]}
            r_new = client.post("/api/auto-scanner/threshold-scan", json=payload, headers=headers)
            assert r_new.status_code == 200
            assert r_new.json() == {"hits": ["TCS"], "count": 1}

            r_old = client.post("/api/scanner/run", json=payload, headers=headers, follow_redirects=False)
            assert r_old.status_code == 308
            assert r_old.headers["location"] == "/api/auto-scanner/threshold-scan"

            r_follow = client.post("/api/scanner/run", json=payload, headers=headers, follow_redirects=True)
            assert r_follow.status_code == 200
            assert r_follow.json() == {"hits": ["TCS"], "count": 1}
            assert mock_scan.call_count == 2
