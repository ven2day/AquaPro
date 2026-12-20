"""Task 16: Gemini API key in header only and key redaction in logs/exceptions."""

from __future__ import annotations

import logging
from unittest.mock import MagicMock, patch

from aquapro.ai_council import AICouncil, clear_consensus_cache, redact_key


def test_api_key_in_header_not_url(tmp_path, monkeypatch):
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    fake_key = "AIzaSyD1234567890abcdef1234567890_XYZ98"
    monkeypatch.setenv("GOOGLE_API_KEY", fake_key)

    from backend.db import ensure_db

    ensure_db()
    clear_consensus_cache()

    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.raise_for_status.return_value = None
    fake_resp.json.return_value = {
        "candidates": [
            {"content": {"parts": [{"text": '{"action": "HOLD", "confidence": 65, "reason": "Sideways"}'}]}}
        ]
    }

    council = AICouncil()
    with patch("aquapro.ai_council.requests.post", return_value=fake_resp) as mpost:
        res = council._query_gemini("gemini_flash", "prompt")

    assert res is not None and res["action"] == "HOLD"
    assert mpost.call_count == 1
    called_url = mpost.call_args.args[0]
    called_headers = mpost.call_args.kwargs["headers"]
    assert "key=" not in called_url
    assert fake_key not in called_url
    assert called_headers["x-goog-api-key"] == fake_key


def test_exception_log_redacts_key(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    fake_key = "AIzaSyD1234567890abcdef1234567890_XYZ98"
    assert len(fake_key) == 39
    monkeypatch.setenv("GOOGLE_API_KEY", fake_key)

    from backend.db import ensure_db

    ensure_db()
    clear_consensus_cache()

    assert redact_key(f"upstream failed for ?key={fake_key} on host") == "upstream failed for ?key=AIza*** on host"

    council = AICouncil()
    ind = {"price": 1200.0, "score": 60, "rsi": {"value": 50}, "macd": {"signal": "NEUTRAL"}, "supertrend": {"signal": "NEUTRAL"}, "ichimoku": {"signal": "NEUTRAL"}, "reversal_prob": 20}
    pos = {"category": "NO_POSITION", "pnl_pct": 0.0}
    mkt = {"regime": "SIDEWAYS", "nifty_change": 0.0}

    caplog.set_level(logging.WARNING, logger="aquapro.ai_council")
    with patch("aquapro.ai_council.requests.post", side_effect=RuntimeError(f"403 for url https://example.com?key={fake_key}")):
        out = council.get_consensus("RELIANCE", ind, pos, mkt, ttl_seconds=0)

    assert out["symbol"] == "RELIANCE"
    combined_logs = "\n".join(r.message for r in caplog.records)
    assert "AIza***" in combined_logs
    assert fake_key not in combined_logs
    for v in (out.get("votes") or {}).values():
        assert fake_key not in str(v.get("reason", ""))
