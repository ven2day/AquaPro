"""AquaPro Capital Protection — Position Intelligence, 8-Layer Guard & 50/50 Savings Ledger.

Combines DEV_14 v4's position classification + 8-layer capital preservation hierarchy
with IndianTradingAgent's sector map, market regime classifier, and SQLite persistence.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from backend.db import get_db

try:
    from backend.concentration import SECTOR_MAP as _BASE_SECTORS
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

        if qty <= 0 or avg_buy <= 0:
            return {
                "symbol": sym,
                "sector": sector,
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
            if c["qty"] <= 0:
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
    day_pnl_pct: float = 0.0,
    day_trades: int = 0,
    max_daily_loss_pct: float = 3.0,
    max_trades_day: int = 4,
    profit_target_pct: float = 12.0,
    partial_sell_pct: float = 6.0,
    min_ai_confidence: int = 65,
    enforce_hard_stop: bool = False,
    hard_stop_loss_pct: float = 15.0,
) -> dict[str, Any]:
    """8-Layer Capital-Protection Decision Engine."""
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

    # L1: Daily Circuit Breaker
    if day_pnl_pct <= -abs(max_daily_loss_pct):
        return out(
            "WAIT",
            95,
            f"L1 Circuit Breaker — Daily portfolio loss ({day_pnl_pct:.1f}%) breached -{max_daily_loss_pct:.1f}% limit.",
            "L1_CIRCUIT_BREAKER",
        )
    if day_trades >= max_trades_day:
        return out("HOLD", 85, f"L1 Trade Cap — Max {max_trades_day} trades executed today.", "L1_TRADE_CAP")

    # L2: Volatility / No-Trade Zone
    if market.get("no_trade_zone") or regime == "HIGH_VOL" or abs(nifty_chg) >= 2.0:
        return out(
            "WAIT",
            92,
            f"L2 No-Trade Zone — Extreme market volatility ({regime}, NIFTY {nifty_chg:+.2f}%).",
            "L2_NO_TRADE_ZONE",
        )

    # L3: Hard Stop-Loss (when enabled) or Deep-Loss Bear Market Protection
    if enforce_hard_stop and cat != "NO_POSITION" and pp <= -abs(hard_stop_loss_pct):
        return out(
            "SELL",
            90,
            f"L3 Hard Stop — {symbol} drawdown ({pp:.1f}%) breached -{abs(hard_stop_loss_pct):.1f}% max stop-loss cap.",
            "L3_HARD_STOP",
        )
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
        if regime == "BULL" and score >= 65 and bp >= 65:
            return out(
                "ACCUMULATE",
                74,
                f"L6 Pyramid — +{pp:.1f}% in BULL market with {score}/100 score & {bp:.0f}% bullish consensus.",
                "L6_ACCUMULATE",
            )
        return out("HOLD", 68, f"L6 Trail Winner — In profit +{pp:.1f}%. Let winner run with ATR stop.", "L6_HOLD")

    # L7: Strong Technical Signal
    rr = float(ind.get("trade_plan", {}).get("rr_ratio", 0) or 0)
    if rec == "STRONG_BUY" and regime != "BEAR" and (rr >= 1.5 or rr == 0):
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
    if ai_act == "BUY" and regime == "BEAR":
        return out("WAIT", 75, "L8 Bear Caution — AI Council favors BUY, but BEAR market active. Wait for stabilization.", "L8_BEAR_WAIT")
    if ai_act in ("SELL", "REDUCE") and rev >= 40 and cat != "NO_POSITION":
        return out("HOLD", 70, f"L8 Reversal Override — AI suggests {ai_act}, but reversal odds are {rev:.0f}%.", "L8_REVERSAL_OVR")
    if ai_conf >= min_ai_confidence and ai_act in ("BUY", "SELL", "ACCUMULATE", "REDUCE"):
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
