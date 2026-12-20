"""AquaPro Capital Protection — Position Intelligence, 8-Layer Guard & 50/50 Savings Ledger.

Combines DEV_14 v4's position classification + 8-layer capital preservation hierarchy
with IndianTradingAgent's sector map, market regime classifier, and SQLite persistence.
"""

from __future__ import annotations

from datetime import datetime
import math
from typing import Any, Optional

from backend.db import get_db

_BASE_SECTORS: dict[str, str]
try:
    from backend.concentration import TICKER_TO_SECTOR as _IMPORTED_SECTORS
    _BASE_SECTORS = _IMPORTED_SECTORS
except Exception:
    _BASE_SECTORS = {}

EXTENDED_SECTORS: dict[str, str] = {
    **_BASE_SECTORS,
    "NHPC": "Power",
    "MAHABANK": "Banking",
    "CANBK": "Banking",
    "BANKBARODA": "Banking",
    "TATAPOWER": "Power",
    "IDFCFIRSTB": "Banking",
    "SUZLON": "Energy",
    "IDBI": "Banking",
    "IRFC": "Finance",
    "RVNL": "Infra",
    "BEL": "Defence",
    "HAL": "Defence",
    "POWERGRID": "Power",
    "NTPC": "Power",
}


class PositionIntel:
    """Classifies positions into risk tiers and computes sector-level health."""

    STRATEGIES = {
        "PROFIT": "Let winners run. Book 50% near target (+12%), trail rest with ATR SL.",
        "NEW_LOSS": "Monitor closely. Dynamic 2x ATR SL or -10% max stop. Watch reversal cues.",
        "MID_LOSS": "Wait for RSI oversold turn + MACD bullish crossover before exiting.",
        "DEEP_LOSS": "HOLD in BEAR/weak market. Never panic-sell deep drawdown at bottom.",
        "VERY_DEEP": "HOLD FIRMLY or reassess thesis only on confirmed structural breakdown.",
        "SHORT": "Short position active — block new long entries; respect 2x ATR / -10% cover stop.",
        "NO_POSITION": "Evaluate entry only if R:R >= 1:2 and market regime allows.",
    }

    def classify(
        self,
        symbol: str,
        avg_buy: float,
        qty: float,
        current_price: float,
    ) -> dict[str, Any]:
        sym = symbol.upper().replace(".NS", "").replace(".BO", "")
        sector = EXTENDED_SECTORS.get(sym, "Other")

        if qty == 0 or avg_buy <= 0:
            return {
                "symbol": sym,
                "sector": sector,
                "side": "FLAT",
                "category": "NO_POSITION",
                "pnl_pct": 0.0,
                "pnl_inr": 0.0,
                "cur_val": 0.0,
                "inv_val": 0.0,
                "qty": 0.0,
                "avg_buy": 0.0,
                "cur_price": round(current_price, 2),
                "strategy": self.STRATEGIES["NO_POSITION"],
            }

        if qty < 0:
            abs_qty = abs(float(qty))
            pnl_pct = ((avg_buy - current_price) / avg_buy) * 100.0
            pnl_inr = (avg_buy - current_price) * abs_qty
            return {
                "symbol": sym,
                "sector": sector,
                "side": "SHORT",
                "category": "SHORT",
                "pnl_pct": round(pnl_pct, 2),
                "pnl_inr": round(pnl_inr, 2),
                "cur_val": round(current_price * qty, 2),
                "inv_val": round(avg_buy * abs_qty, 2),
                "qty": qty,
                "avg_buy": round(avg_buy, 2),
                "cur_price": round(current_price, 2),
                "strategy": self.STRATEGIES["SHORT"],
            }

        pnl_pct = ((current_price - avg_buy) / avg_buy) * 100.0
        pnl_inr = (current_price - avg_buy) * qty
        if pnl_pct >= 0:
            cat = "PROFIT"
        elif pnl_pct >= -10:
            cat = "NEW_LOSS"
        elif pnl_pct >= -20:
            cat = "MID_LOSS"
        elif pnl_pct >= -30:
            cat = "DEEP_LOSS"
        else:
            cat = "VERY_DEEP"

        return {
            "symbol": sym,
            "sector": sector,
            "side": "LONG",
            "category": cat,
            "pnl_pct": round(pnl_pct, 2),
            "pnl_inr": round(pnl_inr, 2),
            "cur_val": round(current_price * qty, 2),
            "inv_val": round(avg_buy * qty, 2),
            "qty": qty,
            "avg_buy": round(avg_buy, 2),
            "cur_price": round(current_price, 2),
            "strategy": self.STRATEGIES[cat],
        }

    def sector_health(self, classified: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        sectors: dict[str, list[float]] = {}
        for c in classified:
            if c["qty"] == 0 or c.get("category") == "NO_POSITION":
                continue
            sectors.setdefault(c["sector"], []).append(c["pnl_pct"])

        health: dict[str, dict[str, Any]] = {}
        for sec, pnls in sectors.items():
            avg = sum(pnls) / len(pnls)
            all_red = all(p < 0 for p in pnls)
            health[sec] = {
                "avg_pnl": round(avg, 2),
                "all_red": all_red,
                "stocks": len(pnls),
                "assessment": (
                    "SECTOR_WEAKNESS"
                    if all_red and avg < -8
                    else "MIXED"
                    if avg < 0
                    else "HEALTHY"
                ),
            }
        return health


def evaluate_protection(
    symbol: str,
    ind: dict[str, Any],
    position: dict[str, Any],
    market: dict[str, Any],
    ai_consensus: Optional[dict[str, Any]] = None,
    sec_health: Optional[dict[str, dict[str, Any]]] = None,
    day_pnl_pct: Optional[float] = None,
    day_trades: Optional[int] = None,
    max_daily_loss_pct: float = 3.0,
    max_trades_day: int = 4,
    profit_target_pct: float = 12.0,
    partial_sell_pct: float = 6.0,
    min_ai_confidence: int = 65,
    enforce_hard_stop: bool = True,
    hard_stop_loss_pct: float = 10.0,
    atr: Optional[float] = None,
    account_id: str = "default",
) -> dict[str, Any]:
    """8-Layer Capital-Protection Decision Engine."""
    if day_pnl_pct is None or day_trades is None:
        try:
            from aquapro.risk_state import RiskStateStore

            persisted = RiskStateStore(account_id).get(account_id)
            if day_pnl_pct is None:
                day_pnl_pct = float(persisted.get("day_pnl_pct", 0.0))
            if day_trades is None:
                day_trades = int(persisted.get("day_trades", 0))
        except Exception:
            if day_pnl_pct is None:
                day_pnl_pct = 0.0
            if day_trades is None:
                day_trades = 0

    pp = float(position.get("pnl_pct", 0.0))
    cat = position.get("category", "NO_POSITION")
    regime = (market.get("regime") or "SIDEWAYS").upper()
    nifty_chg = float(market.get("nifty_change", 0.0) or 0.0)
    sector = position.get("sector", "Other")
    sec_h = (sec_health or {}).get(sector, {})

    rev = float(ind.get("reversal_prob", 0) or 0)
    score = int(ind.get("score", 50) or 50)
    rsi_v = float(ind.get("rsi", {}).get("value", 50) or 50)
    sigs = ind.get("signals", {})
    bp = float(sigs.get("bull_pct", 50) or 50)
    rec = ind.get("recommendation", "HOLD")

    def out(action: str, confidence: int, reason: str, layer: str) -> dict[str, Any]:
        return {
            "symbol": symbol.upper(),
            "action": action,
            "confidence": confidence,
            "reason": reason,
            "layer": layer,
            "regime": regime,
            "position_category": cat,
            "technical_score": score,
            "reversal_prob": rev,
            "trade_plan": ind.get("trade_plan", {}),
            "timestamp": datetime.now().isoformat(),
        }

    # Reject NaN inputs to risk breakers instead of letting comparisons silently fail
    day_pnl_val = float(day_pnl_pct)
    if not math.isfinite(day_pnl_val) or not math.isfinite(pp):
        return out("HALT", 100, "NaN input in protection breaker", "L0_INVALID_INPUT")

    # L3 Hard Stop (runs before L1/L2 so stop-loss exits are never blocked by breakers)
    avg_buy = float(position.get("avg_buy") or 0.0)
    stop_cap_pct = -abs(float(hard_stop_loss_pct))
    if atr is not None and math.isfinite(float(atr)) and float(atr) > 0 and avg_buy > 0:
        atr_stop_pct = -200.0 * float(atr) / avg_buy
        stop_threshold_pct = max(atr_stop_pct, stop_cap_pct)
    else:
        stop_threshold_pct = stop_cap_pct

    if enforce_hard_stop and cat != "NO_POSITION" and pp <= stop_threshold_pct:
        return out(
            "SELL",
            90,
            f"L3 Hard Stop — {symbol} drawdown ({pp:.1f}%) breached {stop_threshold_pct:.1f}% max stop-loss cap.",
            "L3_HARD_STOP",
        )

    # L1 & L2: Daily Circuit Breaker & Volatility Zone apply to new entries only (must not block exits)
    l1_breached = day_pnl_pct <= -abs(max_daily_loss_pct)
    l1_trade_cap = day_trades >= max_trades_day
    l2_no_trade = bool(market.get("no_trade_zone") or regime == "HIGH_VOL" or abs(nifty_chg) >= 2.0)
    entry_blocked = l1_breached or l1_trade_cap or l2_no_trade
    if cat == "NO_POSITION":
        if l1_breached:
            return out(
                "WAIT",
                95,
                f"L1 Circuit Breaker — Daily portfolio loss ({day_pnl_pct:.1f}%) breached -{max_daily_loss_pct:.1f}% limit.",
                "L1_CIRCUIT_BREAKER",
            )
        if l1_trade_cap:
            return out("HOLD", 85, f"L1 Trade Cap — Max {max_trades_day} trades executed today.", "L1_TRADE_CAP")
        if l2_no_trade:
            return out(
                "WAIT",
                92,
                f"L2 No-Trade Zone — Extreme market volatility ({regime}, NIFTY {nifty_chg:+.2f}%).",
                "L2_NO_TRADE_ZONE",
            )

    # L3 Deep-Loss Bear Market / Reversal Protection
    if cat in ("DEEP_LOSS", "VERY_DEEP"):
        if regime == "BEAR":
            return out(
                "HOLD",
                95,
                f"L3 Deep-Loss Shield — {symbol} at {pp:.1f}% in BEAR regime"
                + (f" (RSI oversold {rsi_v:.0f})" if rsi_v < 35 else "")
                + ". Never panic-sell deep drawdowns in bear markets.",
                "L3_DEEP_BEAR",
            )
        if rev >= 60:
            return out(
                "HOLD",
                88,
                f"L3 Reversal Shield — {symbol} at {pp:.1f}% with {rev:.0f}% reversal probability. Wait for confirmation.",
                "L3_REVERSAL",
            )

    # L4: Sector-Wide Weakness Shield
    if sec_h.get("assessment") == "SECTOR_WEAKNESS" and cat in ("MID_LOSS", "NEW_LOSS"):
        return out(
            "HOLD",
            80,
            f"L4 Sector Shield — {sector} sector-wide pullback ({sec_h.get('stocks', 0)} holdings red, avg {sec_h.get('avg_pnl', 0):+.1f}%).",
            "L4_SECTOR",
        )

    # L5: Reversal Zone Hold Guard
    if rev >= 60 and pp < 0 and cat != "NO_POSITION":
        return out(
            "HOLD",
            85,
            f"L5 Reversal Hold — Loss ({pp:.1f}%) with {rev:.0f}% bounce probability. Wait for trend confirmation.",
            "L5_REVERSAL",
        )

    # L6: Profit Management
    if cat == "PROFIT":
        if pp >= profit_target_pct:
            return out(
                "SELL",
                90,
                f"L6 Profit Target — {symbol} up +{pp:.1f}% (target {profit_target_pct:.1f}%). Book gains & sweep 50% to savings.",
                "L6_TARGET",
            )
        if pp >= partial_sell_pct and regime == "BEAR":
            return out(
                "REDUCE",
                78,
                f"L6 Profit Protect — {symbol} +{pp:.1f}% in BEAR regime. Trim 50% to lock gains.",
                "L6_PROTECT",
            )
        if not entry_blocked and regime == "BULL" and score >= 65 and bp >= 65:
            return out(
                "ACCUMULATE",
                74,
                f"L6 Pyramid — +{pp:.1f}% in BULL market with {score}/100 score & {bp:.0f}% bullish consensus.",
                "L6_ACCUMULATE",
            )
        return out("HOLD", 68, f"L6 Trail Winner — In profit +{pp:.1f}%. Let winner run with ATR stop.", "L6_HOLD")

    # L7: Strong Technical Signal
    rr = float(ind.get("trade_plan", {}).get("rr_ratio", 0) or 0)
    if not entry_blocked and cat != "SHORT" and rec == "STRONG_BUY" and regime != "BEAR" and (rr >= 1.5 or rr == 0):
        return out(
            "BUY",
            87,
            f"L7 Strong Technicals — {bp:.0f}% bullish consensus, score {score}/100, R:R 1:{rr:.1f}.",
            "L7_STRONG_BUY",
        )
    if rec == "STRONG_SELL" and regime != "BULL" and rev < 30 and cat != "NO_POSITION":
        return out(
            "SELL",
            82,
            f"L7 Breakdown — {sigs.get('bearish', 0)} bearish indicators, score {score}/100, low reversal odds ({rev:.0f}%).",
            "L7_STRONG_SELL",
        )

    # L8: AI Council Consensus
    ai = ai_consensus or {}
    ai_act = str(ai.get("action", "HOLD")).upper()
    ai_conf = int(ai.get("confidence", 50) or 50)
    if cat == "SHORT" and ai_act in ("BUY", "ACCUMULATE"):
        return out(
            "HOLD",
            70,
            "L8 Short Position Guard — blocking new BUY entry while SHORT position is active.",
            "L8_SHORT_BLOCK_BUY",
        )
    if ai_act in ("SELL", "REDUCE") and cat == "NO_POSITION":
        return out(
            "WAIT",
            70,
            "no_position_cannot_sell: cannot emit SELL/REDUCE without an active holding.",
            "L8_NO_POSITION",
        )
    if ai_act == "BUY" and regime == "BEAR":
        return out("WAIT", 75, "L8 Bear Caution — AI Council favors BUY, but BEAR market active. Wait for stabilization.", "L8_BEAR_WAIT")
    if ai_act in ("SELL", "REDUCE") and rev >= 40 and cat != "NO_POSITION":
        return out("HOLD", 70, f"L8 Reversal Override — AI suggests {ai_act}, but reversal odds are {rev:.0f}%.", "L8_REVERSAL_OVR")
    if ai_conf >= min_ai_confidence and ai_act in ("BUY", "SELL", "ACCUMULATE", "REDUCE"):
        if entry_blocked and ai_act in ("BUY", "ACCUMULATE"):
            return out("HOLD", 75, "L8 Entry Blocked — L1/L2 guard active; skipping new entry addition.", "L8_ENTRY_BLOCKED")
        reasons = " | ".join(ai.get("reasons", [])[:2])
        return out(ai_act, ai_conf, f"L8 AI Council — {ai_act} ({ai_conf}%): {reasons}", "L8_AI")

    # Default Wait / Hold
    default_act = "WAIT" if cat == "NO_POSITION" else "HOLD"
    return out(
        default_act,
        55,
        f"L8 Neutral — No high-conviction edge (Score {score}/100, {bp:.0f}% bullish, Regime {regime}).",
        "L8_DEFAULT",
    )


class SavingsLedger:
    """50/50 Profit-to-Savings Sweep Engine backed by SQLite."""

    def record_realized_profit(self, symbol: str, realized_profit_inr: float, notes: str = "") -> dict[str, Any]:
        if realized_profit_inr <= 0:
            return {
                "symbol": symbol.upper(),
                "realized_profit_inr": round(realized_profit_inr, 2),
                "savings_transferred_inr": 0.0,
                "trading_reinvested_inr": 0.0,
                "swept": False,
            }
        half = round(realized_profit_inr * 0.5, 2)
        reinvest = round(realized_profit_inr - half, 2)
        with get_db() as conn:
            conn.execute(
                """INSERT INTO aquapro_savings_ledger
                   (symbol, realized_profit_inr, savings_transferred_inr, trading_reinvested_inr, notes)
                   VALUES (?, ?, ?, ?, ?)""",
                (symbol.upper(), round(realized_profit_inr, 2), half, reinvest, notes),
            )
        return {
            "symbol": symbol.upper(),
            "realized_profit_inr": round(realized_profit_inr, 2),
            "savings_transferred_inr": half,
            "trading_reinvested_inr": reinvest,
            "swept": True,
        }

    def summary(self, limit: int = 25) -> dict[str, Any]:
        with get_db() as conn:
            totals = conn.execute(
                """SELECT COALESCE(SUM(realized_profit_inr), 0) AS total_profit,
                          COALESCE(SUM(savings_transferred_inr), 0) AS total_saved,
                          COALESCE(SUM(trading_reinvested_inr), 0) AS total_reinvested,
                          COUNT(*) AS sweep_count
                   FROM aquapro_savings_ledger"""
            ).fetchone()
            rows = conn.execute(
                "SELECT * FROM aquapro_savings_ledger ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return {
            "total_profit_inr": round(float(totals["total_profit"]), 2),
            "total_saved_inr": round(float(totals["total_saved"]), 2),
            "total_reinvested_inr": round(float(totals["total_reinvested"]), 2),
            "sweep_count": int(totals["sweep_count"]),
            "entries": [dict(r) for r in rows],
        }


# ---------------------------------------------------------------------------
# Parameterized LangGraph Risk Debate Nodes (canonical owner replacing tradingagents/agents/risk_mgmt)
# ---------------------------------------------------------------------------

_RISK_DEBATOR_SPECS: dict[str, dict[str, Any]] = {
    "aggressive": {
        "speaker": "Aggressive",
        "prefix": "Aggressive Analyst",
        "history_key": "aggressive_history",
        "current_key": "current_aggressive_response",
        "peer_keys": [("Conservative view", "current_conservative_response"), ("Neutral view", "current_neutral_response")],
        "intro": "champion the high-reward opportunity. Focus on why acting boldly on this trade is the right call for the short-term horizon.",
        "body": """**Indian Market Aggressive Arguments:**
- Momentum is king in NSE short-term trades — strong momentum setups reward aggressive position sizing
- FII flows can sustain moves for days — if FIIs are buying, ride the trend aggressively
- Volatile stocks with high ATR offer better risk-reward for short-term trades
- Counter conservative concerns about overnight gaps with bracket order protection
- In Indian markets, stocks near 52-week highs often continue (breakout momentum)
- NIFTY trending days offer high probability setups — use these for aggressive entries

Challenge conservative caution and neutral hesitation with data. Argue for:
- Larger position sizes when setup quality is high
- Wider targets when momentum is strong
- Using the full allocated risk budget rather than being timid""",
        "closing": "If no prior responses exist, present your aggressive case based on available data. Debate conversationally, no special formatting.",
    },
    "conservative": {
        "speaker": "Conservative",
        "prefix": "Conservative Analyst",
        "history_key": "conservative_history",
        "current_key": "current_conservative_response",
        "peer_keys": [("Aggressive view", "current_aggressive_response"), ("Neutral view", "current_neutral_response")],
        "intro": "your priority is capital preservation and risk mitigation. Critically examine the trade for excessive risk.",
        "body": """**Indian Market Conservative Arguments:**
- NSE circuit limits (5%/10%/20%) can trap positions — especially in mid/small caps
- Overnight gap risk: SGX Nifty, US market moves, and global events cause unpredictable gaps
- FII sudden selling can reverse momentum in a single session
- RBI policy surprises (rate changes, liquidity measures) cause sector-wide moves
- Indian market volatility around F&O expiry (weekly Thursday for NIFTY/BANKNIFTY) is treacherous
- Settlement risk in T+1 — capital gets locked
- Operator-driven stocks on NSE can create false breakouts — verify with delivery percentage
- Crude oil spikes directly hurt Indian markets (import dependency)
- INR depreciation events can trigger broad sell-offs

Advocate for:
- Strict stop-losses — never risk more than 1-2% of capital per trade
- Smaller position sizes in volatile market conditions
- Avoiding trades before major events (RBI policy, Union Budget, earnings)
- Using bracket orders to automate risk management""",
        "closing": "If no prior responses exist, present your conservative risk assessment. Debate conversationally, no special formatting.",
    },
    "neutral": {
        "speaker": "Neutral",
        "prefix": "Neutral Analyst",
        "history_key": "neutral_history",
        "current_key": "current_neutral_response",
        "peer_keys": [("Aggressive view", "current_aggressive_response"), ("Conservative view", "current_conservative_response")],
        "intro": "provide a balanced risk assessment. Weigh both upside potential and downside risks for this specific trade.",
        "body": """**Your Balanced Framework for Indian Markets:**
- Evaluate the trade on its risk-reward ratio — is it at least 1:2?
- Consider position sizing as a risk tool — partial position entry allows scaling
- Factor in the current NIFTY/BANKNIFTY trend — trading against the broad market is riskier
- Assess liquidity — average daily volume should support the position size
- Consider timing — avoid entries right before F&O expiry, major events, or end-of-session
- Suggest a staggered approach if both sides have merit — enter 50% now, 50% on confirmation
- Recommend time-based stop-loss — exit if target not hit within planned horizon

Challenge:
- The aggressive analyst where they ignore genuine Indian market risks (gap risk, circuit limits, operator activity)
- The conservative analyst where they let fear of loss prevent capturing genuine short-term opportunities""",
        "closing": "If no prior responses exist, present your balanced assessment. Debate conversationally, no special formatting.",
    },
}


def create_risk_debator(llm: Any, stance: str):
    """Build a parameterized LangGraph risk-analyst node for aggressive/conservative/neutral stances."""
    spec = _RISK_DEBATOR_SPECS[stance]

    def risk_debator_node(state: dict[str, Any]) -> dict[str, Any]:
        risk_debate_state = state["risk_debate_state"]
        history = risk_debate_state.get("history", "")
        role_history = risk_debate_state.get(spec["history_key"], "")
        peer_lines = "\n".join(
            f"{label}: {risk_debate_state.get(key, '')}" for label, key in spec["peer_keys"]
        )
        prompt = f"""As the {spec['speaker']} Risk Analyst for an **Indian market (NSE/BSE) short-term trading desk**, {spec['intro']}

Trader's decision: {state['trader_investment_plan']}

{spec['body']}

Market Research: {state['market_report']}
Sentiment: {state['sentiment_report']}
News: {state['news_report']}
Fundamentals: {state['fundamentals_report']}
Debate history: {history}
{peer_lines}

{spec['closing']}"""

        response = llm.invoke(prompt)
        argument = f"{spec['prefix']}: {response.content}"
        new_risk_debate_state = {
            "history": history + "\n" + argument,
            "aggressive_history": risk_debate_state.get("aggressive_history", ""),
            "conservative_history": risk_debate_state.get("conservative_history", ""),
            "neutral_history": risk_debate_state.get("neutral_history", ""),
            "latest_speaker": spec["speaker"],
            "current_aggressive_response": risk_debate_state.get("current_aggressive_response", ""),
            "current_conservative_response": risk_debate_state.get("current_conservative_response", ""),
            "current_neutral_response": risk_debate_state.get("current_neutral_response", ""),
            "count": risk_debate_state["count"] + 1,
        }
        new_risk_debate_state[spec["history_key"]] = role_history + "\n" + argument
        new_risk_debate_state[spec["current_key"]] = argument
        return {"risk_debate_state": new_risk_debate_state}

    return risk_debator_node


def create_aggressive_debator(llm: Any):
    return create_risk_debator(llm, "aggressive")


def create_conservative_debator(llm: Any):
    return create_risk_debator(llm, "conservative")


def create_neutral_debator(llm: Any):
    return create_risk_debator(llm, "neutral")
