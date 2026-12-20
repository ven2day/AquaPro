"""Tests for aquapro.ai_council memoization & header auth (Task 14)."""

from __future__ import annotations

from unittest.mock import MagicMock, patch


def test_task14_ai_council_memoized_and_api_key_in_header(tmp_path, monkeypatch):
    monkeypatch.setenv("AQUAPRO_HOME", str(tmp_path))
    monkeypatch.setenv("TRADINGAGENTS_HOME", str(tmp_path))
    monkeypatch.setenv("GOOGLE_API_KEY", "secret-gemini-key-should-not-leak")

    from backend.db import ensure_db
    from aquapro import ai_council

    ensure_db()
    ai_council.clear_consensus_cache()

    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.json.return_value = {
        "candidates": [
            {"content": {"parts": [{"text": '{"action": "BUY", "confidence": 82, "reason": "Trend strong"}'}]}}
        ]
    }
    fake_resp.raise_for_status.return_value = None

    council = ai_council.AICouncil()
    ind = {"price": 1200.0, "score": 72, "rsi": {"value": 55}, "macd": {"signal": "BUY"}, "supertrend": {"signal": "BUY"}, "ichimoku": {"signal": "BUY"}, "reversal_prob": 20}
    pos = {"category": "NO_POSITION", "pnl_pct": 0.0}
    mkt = {"regime": "BULL", "nifty_change": 0.5}

    with patch("aquapro.ai_council.requests.post", return_value=fake_resp) as mpost:
        r1 = council.get_consensus("RELIANCE", ind, pos, mkt, ttl_seconds=900)
        r2 = council.get_consensus("RELIANCE", ind, pos, mkt, ttl_seconds=900)

    assert r1["action"] == "BUY"
    assert r2 == r1
    # First call hits 3 Gemini models concurrently; second call hits TTL cache (0 HTTP calls)
    assert mpost.call_count == 3

    for call in mpost.call_args_list:
        url = call.args[0]
        headers = call.kwargs["headers"]
        assert "key=" not in url
        assert "secret-gemini-key" not in url
        assert headers["x-goog-api-key"] == "secret-gemini-key-should-not-leak"

    # Overriding ttl_seconds=0 bypasses cache
    with patch("aquapro.ai_council.requests.post", return_value=fake_resp) as mpost2:
        council.get_consensus("RELIANCE", ind, pos, mkt, ttl_seconds=0)
    assert mpost2.call_count == 3
