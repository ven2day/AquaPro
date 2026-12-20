"""Task 15: Refuse non-loopback bind without auth secret; warn on open loopback."""

from __future__ import annotations

from concurrent.futures import CancelledError
import logging

from fastapi.testclient import TestClient
import pytest


def _clear_auth_secrets(monkeypatch) -> None:
    for key in (
        "TRADINGAGENTS_AUTH_PASSWORD",
        "TRADINGAGENTS_AUTH_SECRET",
        "TRADINGAGENTS_LOCAL_AUTH_SECRET",
        "HOST",
        "UVICORN_HOST",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("TRADINGAGENTS_ENV", "local")
    monkeypatch.setenv("TRADINGAGENTS_AUTH_MODE", "local")


def test_boot_fails_without_secret_on_0_0_0_0(tmp_path, monkeypatch, caplog):
    from backend.app import app
    from backend.auth import validate_startup_auth

    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    _clear_auth_secrets(monkeypatch)
    monkeypatch.setenv("HOST", "0.0.0.0")

    caplog.set_level(logging.INFO, logger="aquapro.auth")
    with pytest.raises(SystemExit):
        validate_startup_auth()

    with pytest.raises((SystemExit, BaseExceptionGroup, CancelledError)):
        with TestClient(app):
            pass

    assert any("0.0.0.0" in r.message for r in caplog.records)
    assert any("REFUSING TO START" in r.message for r in caplog.records if r.levelno >= logging.ERROR)


def test_boot_ok_on_loopback_no_secret_with_warning(tmp_path, monkeypatch, caplog):
    from backend.app import app

    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    _clear_auth_secrets(monkeypatch)

    caplog.set_level(logging.INFO, logger="aquapro.auth")
    with TestClient(app, base_url="http://localhost:8000") as client:
        res = client.get("/api/health")
        assert res.status_code == 200

    assert any("127.0.0.1" in r.message for r in caplog.records if r.levelno == logging.INFO)
    assert any(
        "Auth is OPEN on loopback" in r.message
        for r in caplog.records
        if r.levelno >= logging.WARNING
    )
