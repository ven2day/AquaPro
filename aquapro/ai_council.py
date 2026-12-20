"""AquaPro Self-Learning AI Council — Gemini-Only Multi-Persona Voting with SQLite Weight Calibration.

Runs 3 specialized Google Gemini model personas concurrently using GOOGLE_API_KEY
and updates each persona's voting weight in SQLite (`aquapro_council_weights`)
from realized trade outcomes.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

import requests

from backend.db import get_db

_IST_TZ = timezone(timedelta(hours=5, minutes=30))
_DEFAULT_CONSENSUS_TTL_SECONDS = 900.0
_CONSENSUS_CACHE_LOCK = threading.Lock()
_CONSENSUS_CACHE: dict[tuple[str, str, str], tuple[float, dict[str, Any]]] = {}


def clear_consensus_cache() -> None:
    """Clear the AICouncil.get_consensus TTL cache (for tests)."""
    with _CONSENSUS_CACHE_LOCK:
        _CONSENSUS_CACHE.clear()


def _consensus_ttl_seconds(override: float | None = None) -> float:
    if override is not None:
        return max(0.0, float(override))
    try:
        return max(0.0, float(os.environ.get("AQUAPRO_AI_COUNCIL_TTL", str(_DEFAULT_CONSENSUS_TTL_SECONDS)) or _DEFAULT_CONSENSUS_TTL_SECONDS))
    except (TypeError, ValueError):
        return _DEFAULT_CONSENSUS_TTL_SECONDS

VALID_ACTIONS = {"BUY", "SELL", "HOLD", "WAIT", "REDUCE", "ACCUMULATE"}

DEFAULT_COUNCIL_MEMBERS: dict[str, dict[str, str]] = {
    "gemini_flash": {
        "provider": "google",
        "model_name": "gemini-3.8-flash",
        "env_key": "GOOGLE_API_KEY",
        "angle": "Momentum & Technical Tape Specialist",
    },
    "gemini_pro": {
        "provider": "google",
        "model_name": "gemini-4-neon",
        "env_key": "GOOGLE_API_KEY",
        "angle": "Risk-Adjusted Trend & Fundamentals Judge",
    },
    "gemini_lite": {
        "provider": "google",
        "model_name": "gemini-3.5-flash-lite",
        "env_key": "GOOGLE_API_KEY",
        "angle": "Mean-Reversion & Capital-Preservation Guard",
    },
}


class AICouncil:
    """Weighted Gemini multi-model consensus voter that learns from realized outcomes."""

    def _ensure_weights(self) -> dict[str, dict[str, Any]]:
        valid_ids = set(DEFAULT_COUNCIL_MEMBERS.keys())
        with get_db() as conn:
            conn.execute("DELETE FROM aquapro_council_weights WHERE provider != 'google'")
            rows = conn.execute("SELECT * FROM aquapro_council_weights").fetchall()
            existing = {r["model_id"]: dict(r) for r in rows if r["model_id"] in valid_ids}
            for model_id, meta in DEFAULT_COUNCIL_MEMBERS.items():
                if model_id not in existing:
                    conn.execute(
                        """INSERT OR IGNORE INTO aquapro_council_weights
                           (model_id, provider, model_name, weight, wins, total)
                           VALUES (?, ?, ?, 1.0, 0, 0)""",
                        (model_id, meta["provider"], meta["model_name"]),
                    )
                    existing[model_id] = {
                        "model_id": model_id,
                        "provider": meta["provider"],
                        "model_name": meta["model_name"],
                        "weight": 1.0,
                        "wins": 0,
                        "total": 0,
                    }
                elif existing[model_id].get("model_name") != meta["model_name"]:
                    conn.execute(
                        "UPDATE aquapro_council_weights SET model_name = ? WHERE model_id = ?",
                        (meta["model_name"], model_id),
                    )
                    existing[model_id]["model_name"] = meta["model_name"]
        return existing

    def get_weights(self) -> dict[str, dict[str, Any]]:
        weights = self._ensure_weights()
        for mid, w in weights.items():
            total = int(w.get("total", 0))
            wins = int(w.get("wins", 0))
            w["win_rate_pct"] = round((wins / total) * 100, 1) if total > 0 else None
            w["configured"] = self._is_configured(mid)
            w["angle"] = DEFAULT_COUNCIL_MEMBERS.get(mid, {}).get("angle", "")
        return weights

    def _get_key(self, model_id: str) -> str:
        return (os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY") or "").strip()

    def _is_configured(self, model_id: str) -> bool:
        k = self._get_key(model_id)
        return bool(k and "YOUR_" not in k.upper())

    def available_models(self) -> list[str]:
        return [mid for mid in DEFAULT_COUNCIL_MEMBERS if self._is_configured(mid)]

    def get_consensus(
        self,
        symbol: str,
        ind: dict[str, Any],
        position: dict[str, Any],
        market: dict[str, Any],
        ttl_seconds: float | None = None,
    ) -> dict[str, Any]:
        weights = self._ensure_weights()
        active = self.available_models()
        if not active:
            rec = ind.get("recommendation", "HOLD").replace("STRONG_", "")
            if rec not in VALID_ACTIONS:
                rec = "HOLD"
            score = int(ind.get("score", 50))
            return {
                "symbol": symbol.upper(),
                "action": rec,
                "confidence": max(45, min(85, score if rec == "BUY" else 100 - score if rec == "SELL" else 55)),
                "scores": {rec: 1.0},
                "reasons": ["Technical fallback (GOOGLE_API_KEY not configured)"],
                "votes": {},
                "buy_count": 1 if rec == "BUY" else 0,
                "sell_count": 1 if rec == "SELL" else 0,
                "active_models": 0,
            }

        ttl = _consensus_ttl_seconds(ttl_seconds)
        norm_sym = symbol.upper()
        date_ist = datetime.now(_IST_TZ).strftime("%Y-%m-%d")
        model_spec = "|".join(
            f"{mid}:{DEFAULT_COUNCIL_MEMBERS[mid]['model_name']}:{weights.get(mid, {}).get('weight', 1.0)}"
            for mid in sorted(active)
        )
        model_set_hash = hashlib.sha256(model_spec.encode("utf-8")).hexdigest()[:16]
        cache_key = (norm_sym, date_ist, model_set_hash)

        if ttl > 0:
            now = time.monotonic()
            with _CONSENSUS_CACHE_LOCK:
                hit = _CONSENSUS_CACHE.get(cache_key)
                if hit is not None and (now - hit[0]) < ttl:
                    return dict(hit[1])

        votes: dict[str, dict[str, Any]] = {}
        with ThreadPoolExecutor(max_workers=len(active)) as pool:
            futs = {
                pool.submit(
                    self._query_gemini,
                    mid,
                    self._build_prompt(symbol, ind, position, market, DEFAULT_COUNCIL_MEMBERS[mid]["angle"]),
                ): mid
                for mid in active
            }
            for fut in as_completed(futs):
                mid = futs[fut]
                try:
                    res = fut.result()
                    votes[mid] = res or {"action": "HOLD", "confidence": 30, "reason": "no valid JSON"}
                except Exception as exc:
                    votes[mid] = {"action": "HOLD", "confidence": 20, "reason": f"error: {str(exc)[:40]}"}

        result = self._judge(symbol, votes, weights)
        if ttl > 0:
            with _CONSENSUS_CACHE_LOCK:
                _CONSENSUS_CACHE[cache_key] = (time.monotonic(), dict(result))
        return result

    def _judge(
        self,
        symbol: str,
        votes: dict[str, dict[str, Any]],
        weights: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        scores = {act: 0.0 for act in VALID_ACTIONS}
        reasons: list[str] = []
        for mid, v in votes.items():
            act = str(v.get("action", "HOLD")).upper()
            if act not in VALID_ACTIONS:
                act = "HOLD"
            conf = float(v.get("confidence", 50)) / 100.0
            w = float(weights.get(mid, {}).get("weight", 1.0))
            scores[act] += conf * w
            if v.get("reason"):
                reasons.append(f"{mid}: {v['reason']}")

        winner = max(scores, key=lambda k: scores[k])
        total = sum(scores.values())
        conf_pct = int(round((scores[winner] / total) * 100)) if total > 0 else 50
        bc = sum(1 for v in votes.values() if v.get("action") in ("BUY", "ACCUMULATE"))
        sc = sum(1 for v in votes.values() if v.get("action") in ("SELL", "REDUCE"))
        return {
            "symbol": symbol.upper(),
            "action": winner,
            "confidence": conf_pct,
            "scores": {k: round(val, 3) for k, val in scores.items() if val > 0},
            "reasons": reasons[:3],
            "votes": votes,
            "buy_count": bc,
            "sell_count": sc,
            "active_models": len(votes),
        }

    def record_outcome(self, votes: dict[str, dict[str, Any]], was_profitable: bool) -> dict[str, dict[str, Any]]:
        weights = self._ensure_weights()
        with get_db() as conn:
            for mid, v in (votes or {}).items():
                if mid not in weights or not isinstance(v, dict):
                    continue
                voted = str(v.get("action", "HOLD")).upper()
                ok = (was_profitable and voted in ("BUY", "ACCUMULATE")) or (
                    not was_profitable and voted in ("HOLD", "WAIT", "REDUCE", "SELL")
                )
                cur_w = float(weights[mid]["weight"])
                new_w = min(2.0, cur_w + 0.05) if ok else max(0.1, cur_w - 0.05)
                new_wins = int(weights[mid]["wins"]) + (1 if ok else 0)
                new_total = int(weights[mid]["total"]) + 1
                conn.execute(
                    """UPDATE aquapro_council_weights
                       SET weight = ?, wins = ?, total = ?, updated_at = datetime('now')
                       WHERE model_id = ?""",
                    (round(new_w, 4), new_wins, new_total, mid),
                )
        return self.get_weights()

    def _build_prompt(
        self,
        symbol: str,
        ind: dict[str, Any],
        pos: dict[str, Any],
        mkt: dict[str, Any],
        angle: str,
    ) -> str:
        return (
            f"You are an NSE India equity trading analyst acting as: {angle}.\n"
            f"STOCK: {symbol.upper()} | Price: ₹{ind.get('price', 0):.2f} | "
            f"Position: {pos.get('category', 'NO_POSITION')} (PnL {pos.get('pnl_pct', 0):+.1f}%)\n"
            f"REGIME: {mkt.get('regime', 'SIDEWAYS')} | NIFTY: {mkt.get('nifty_change', 0):+.2f}%\n"
            f"TECH: Score={ind.get('score', 50)}/100 | RSI={ind.get('rsi', {}).get('value', 50)} | "
            f"MACD={ind.get('macd', {}).get('signal', 'NEUTRAL')} | Supertrend={ind.get('supertrend', {}).get('signal', 'NEUTRAL')} | "
            f"Ichimoku={ind.get('ichimoku', {}).get('signal', 'NEUTRAL')} | ReversalProb={ind.get('reversal_prob', 0)}%\n"
            f"ALLOWED ACTIONS: BUY, SELL, HOLD, WAIT, REDUCE, ACCUMULATE\n"
            f'Reply strictly with JSON only: {{"action":"HOLD","confidence":70,"reason":"concise <=60 chars"}}'
        )

    def _parse_json_vote(self, text: str) -> dict[str, Any] | None:
        try:
            t = text.strip()
            if "```" in t:
                parts = t.split("```")
                t = parts[1].replace("json", "", 1).strip() if len(parts) > 1 else t
            s, e = t.find("{"), t.rfind("}") + 1
            if s >= 0 and e > s:
                d = json.loads(t[s:e])
                act = str(d.get("action", "HOLD")).upper()
                if act not in VALID_ACTIONS:
                    act = "HOLD"
                conf = max(10, min(100, int(d.get("confidence", 50))))
                return {"action": act, "confidence": conf, "reason": str(d.get("reason", ""))[:80]}
        except Exception:
            pass
        return None

    def _query_gemini(self, model_id: str, prompt: str) -> dict[str, Any] | None:
        key = self._get_key(model_id)
        if not key:
            return None
        model_name = DEFAULT_COUNCIL_MEMBERS[model_id]["model_name"]
        resp = requests.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent",
            headers={
                "x-goog-api-key": key,
                "Content-Type": "application/json",
            },
            json={"contents": [{"parts": [{"text": prompt}]}]},
            timeout=15,
        )
        resp.raise_for_status()
        text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
        return self._parse_json_vote(text)
