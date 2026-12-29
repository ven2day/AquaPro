"""AquaPro Self-Learning AI Council — Gemini-Only Multi-Persona Voting with SQLite Weight Calibration.

Runs 3 specialized Google Gemini model personas concurrently using GOOGLE_API_KEY
and updates each persona's voting weight in SQLite (`aquapro_council_weights`)
from realized trade outcomes.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

import requests

from backend.db import get_db

_logger = logging.getLogger("aquapro.ai_council")
_GEMINI_KEY_RE = re.compile(r"AIza[0-9A-Za-z_\-]{35}")


def redact_key(s: str) -> str:
    """Redact Google/Gemini API keys matching AIza... from strings and logs."""
    return _GEMINI_KEY_RE.sub("AIza***", str(s))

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
                    safe_err = redact_key(str(exc))
                    _logger.warning("AI council member %s failed: %s", mid, safe_err)
                    votes[mid] = {"action": "HOLD", "confidence": 20, "reason": f"error: {safe_err[:40]}"}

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
        except Exception as exc:
            _logger.warning("Failed parsing AI vote JSON: %s", redact_key(str(exc)))
        return None

    def _query_gemini(self, model_id: str, prompt: str) -> dict[str, Any] | None:
        key = self._get_key(model_id)
        if not key:
            return None
        model_name = DEFAULT_COUNCIL_MEMBERS[model_id]["model_name"]
        try:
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
        except Exception as exc:
            safe_msg = redact_key(str(exc))
            _logger.error("Gemini request failed for %s: %s", model_id, safe_msg)
            raise RuntimeError(safe_msg) from None


# ---------------------------------------------------------------------------
# LangGraph Researchers & Managers (consolidates tradingagents/agents/researchers & managers)
# ---------------------------------------------------------------------------

_RESEARCHER_SPECS: dict[str, dict[str, str]] = {
    "bull": {
        "title": "Bull Analyst",
        "history_key": "bull_history",
        "peer_label": "Last bear argument",
        "advocacy": "advocating for a **short-term bullish trade** on this Indian market (NSE/BSE) stock. Build a strong, evidence-based case for entering a long position with a 1-day to 2-week horizon.",
        "points": """- **Short-term Momentum**: Highlight bullish technical signals — breakouts, volume surges, moving average crossovers, RSI recovery from oversold
- **Catalyst Identification**: Upcoming results, sector rotation into the stock's sector, FII buying, positive news flow
- **Indian Market Tailwinds**: Strong NIFTY/BANKNIFTY trend, FII net buyers, RBI supportive stance, sector-specific policy benefits
- **Risk-Reward Setup**: Show why the upside potential justifies the short-term risk with specific price levels
- **Bear Counterpoints**: Critically counter the bear's concerns with data — address why risks are priced in or overstated
- **Engagement**: Debate style, not data dump. Directly engage the bear analyst's points.""",
        "closing": "Deliver a compelling short-term bull case. Address past mistakes. Focus on actionable short-term catalysts, not long-term investment thesis.",
    },
    "bear": {
        "title": "Bear Analyst",
        "history_key": "bear_history",
        "peer_label": "Last bull argument",
        "advocacy": "arguing against a **short-term long trade** on this Indian market (NSE/BSE) stock. Present a well-reasoned case highlighting risks and negative signals for the next 1-day to 2-week period.",
        "points": """- **Short-term Risk Signals**: Bearish technical patterns — breakdown below key MAs, RSI divergence, declining volume on rallies, distribution patterns
- **Immediate Threats**: Upcoming negative catalysts — weak results expected, sector under pressure, regulatory headwinds from SEBI/RBI
- **Indian Market Headwinds**: FII selling, NIFTY weakness, INR depreciation, crude oil spike, global risk-off sentiment
- **Overvaluation for Short-term**: High PE relative to sector, recent sharp rally without consolidation, gap-up exhaustion
- **Bull Counterpoints**: Expose weaknesses in the bull case — over-optimistic assumptions, ignoring sector rotation away from this stock
- **Engagement**: Debate style. Directly counter the bull analyst's points with specific data.""",
        "closing": "Deliver a compelling short-term bear case. Focus on immediate risks and why this is not the right time to enter. Address past mistakes.",
    },
}


def create_researcher(llm: Any, memory: Any, stance: str):
    """Build parameterized Bull/Bear researcher node."""
    spec = _RESEARCHER_SPECS[stance]

    def researcher_node(state: dict[str, Any]) -> dict[str, Any]:
        debate = state["investment_debate_state"]
        history = debate.get("history", "")
        own_hist = debate.get(spec["history_key"], "")
        curr_situation = (
            f"{state['market_report']}\n\n{state['sentiment_report']}\n\n"
            f"{state['news_report']}\n\n{state['fundamentals_report']}"
        )
        past_memory_str = "".join(
            rec["recommendation"] + "\n\n" for rec in memory.get_memories(curr_situation, n_matches=2)
        )
        prompt = f"""You are a {spec['title']} {spec['advocacy']}

Key points to focus on:
{spec['points']}

Resources available:
Market research report: {state['market_report']}
Social media sentiment report: {state['sentiment_report']}
Latest news (Indian & global): {state['news_report']}
Company fundamentals report: {state['fundamentals_report']}
Conversation history: {history}
{spec['peer_label']}: {debate.get('current_response', '')}
Past reflections and lessons: {past_memory_str}

{spec['closing']}
"""
        response = llm.invoke(prompt)
        argument = f"{spec['title']}: {response.content}"
        new_debate = {
            "history": history + "\n" + argument,
            "bull_history": debate.get("bull_history", ""),
            "bear_history": debate.get("bear_history", ""),
            "current_response": argument,
            "count": debate["count"] + 1,
        }
        new_debate[spec["history_key"]] = own_hist + "\n" + argument
        return {"investment_debate_state": new_debate}

    return researcher_node


def create_bull_researcher(llm: Any, memory: Any):
    return create_researcher(llm, memory, "bull")


def create_bear_researcher(llm: Any, memory: Any):
    return create_researcher(llm, memory, "bear")


def create_research_manager(llm: Any, memory: Any):
    from tradingagents.agents.utils.agent_utils import build_instrument_context

    def research_manager_node(state: dict[str, Any]) -> dict[str, Any]:
        instrument_context = build_instrument_context(state["company_of_interest"])
        debate = state["investment_debate_state"]
        curr_situation = (
            f"{state['market_report']}\n\n{state['sentiment_report']}\n\n"
            f"{state['news_report']}\n\n{state['fundamentals_report']}"
        )
        past_memory_str = "".join(
            rec["recommendation"] + "\n\n" for rec in memory.get_memories(curr_situation, n_matches=2)
        )
        prompt = f"""As the Research Manager for an **Indian market (NSE/BSE) short-term trading desk**, critically evaluate this debate round and make a definitive decision for a short-term trade (intraday to 2 weeks).

Your recommendation — Buy, Sell, or Hold — must be clear, actionable, and specific to the short-term horizon. Avoid defaulting to Hold unless both sides present equally compelling arguments with no clear edge. Commit to the stance with the strongest short-term evidence.

Develop a detailed trading plan for the trader:

1. **Recommendation**: Buy / Sell / Hold — decisive, with the strongest debate arguments supporting it
2. **Rationale**: Why these arguments win for the SHORT-TERM (not long-term investment thesis)
3. **Entry Strategy**: Specific entry price/zone, or conditions for entry (e.g., "buy on pullback to 2800 support")
4. **Stop-Loss Level**: Specific price — non-negotiable for short-term trades
5. **Profit Targets**: Target 1 (conservative) and Target 2 (extended)
6. **Time Horizon**: How long to hold — intraday / 2-3 days / 1 week
7. **Key Risks**: Top 2-3 risks to monitor during the trade

**Indian Market Context**: Consider NIFTY trend, FII/DII flows, sector momentum, and upcoming events (RBI policy, earnings, expiry) when making your decision.

Past reflections on mistakes:
"{past_memory_str}"

{instrument_context}

Debate History:
{debate.get('history', '')}"""
        response = llm.invoke(prompt)
        new_debate = {
            "judge_decision": response.content,
            "history": debate.get("history", ""),
            "bear_history": debate.get("bear_history", ""),
            "bull_history": debate.get("bull_history", ""),
            "current_response": response.content,
            "count": debate["count"],
        }
        return {"investment_debate_state": new_debate, "investment_plan": response.content}

    return research_manager_node


def create_portfolio_manager(llm: Any, memory: Any):
    from tradingagents.agents.utils.agent_utils import build_instrument_context, get_language_instruction

    def portfolio_manager_node(state: dict[str, Any]) -> dict[str, Any]:
        instrument_context = build_instrument_context(state["company_of_interest"])
        risk = state["risk_debate_state"]
        curr_situation = (
            f"{state['market_report']}\n\n{state['sentiment_report']}\n\n"
            f"{state['news_report']}\n\n{state['fundamentals_report']}"
        )
        past_memory_str = "".join(
            rec["recommendation"] + "\n\n" for rec in memory.get_memories(curr_situation, n_matches=2)
        )
        prompt = f"""As the Portfolio Manager for an **Indian market (NSE/BSE) short-term trading desk**, synthesize the risk analysts' debate and deliver the final trading decision.

{instrument_context}

---

**Rating Scale** (use exactly one — NSE cash delivery, no naked overnight shorts):
- **Strong Buy**: High conviction — enter immediately with full planned position
- **Buy**: Favorable setup — enter with partial position, scale in on dips
- **Hold**: No new action — maintain existing position if any
- **Sell**: Exit existing holding or avoid new entry
- **Strong Sell**: Urgent exit of existing holding — high downside risk, do not buy

**Context:**
- Research Manager's investment plan: **{state['investment_plan']}**
- Trader's transaction proposal: **{state['trader_investment_plan']}**
- Lessons from past decisions: **{past_memory_str}**

**Required Output Structure:**
1. **Rating**: One of Strong Buy / Buy / Hold / Sell / Strong Sell
2. **Entry Price**: Specific price level or "at market"
3. **Stop-Loss**: Mandatory — specific price with reasoning
4. **Target 1**: First profit-taking level
5. **Target 2**: Extended target (if momentum sustains)
6. **Position Size**: % of trading capital to deploy
7. **Time Horizon**: Intraday / 2-3 days / 1 week / 2 weeks
8. **Risk-Reward Ratio**: Computed from entry/SL/target
9. **Executive Summary**: Concise action plan with key risk levels
10. **Investment Thesis**: Detailed reasoning from the debate and reflections

**Indian Market Risk Factors to Consider:**
- NIFTY/BANKNIFTY trend and level (broader market context)
- FII/DII flow direction (institutional sentiment)
- RBI policy stance and upcoming announcements
- INR/USD movement impact on the stock
- Global cues: US markets, SGX Nifty, crude oil prices
- NSE circuit limits and liquidity of the stock
- Upcoming results/events that could cause gaps

---

**Risk Analysts Debate History:**
{risk['history']}

---

Be decisive. Every price level must be specific (not vague ranges). Ground conclusions in evidence from the analysts.{get_language_instruction()}"""
        response = llm.invoke(prompt)
        new_risk = {
            "judge_decision": response.content,
            "history": risk["history"],
            "aggressive_history": risk["aggressive_history"],
            "conservative_history": risk["conservative_history"],
            "neutral_history": risk["neutral_history"],
            "latest_speaker": "Judge",
            "current_aggressive_response": risk["current_aggressive_response"],
            "current_conservative_response": risk["current_conservative_response"],
            "current_neutral_response": risk["current_neutral_response"],
            "count": risk["count"],
        }
        return {"risk_debate_state": new_risk, "final_trade_decision": response.content}

    return portfolio_manager_node
