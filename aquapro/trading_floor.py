"""AquaPro Trading Floor — Multi-Persona Autonomous Traders + Portfolio OHLCV Candles.

Combines and optimizes TradeAgents' autonomous multi-persona floor with
AquaPro's SQLite persistence, NSE ticker safety, shared market_cache,
20+ DEV_14 indicators, and 8-layer capital protection rules.
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from typing import Any, Optional

import pandas as pd

from aquapro.indicators import analyze_symbol_technicals
from aquapro.protection import PositionIntel, evaluate_protection
from backend.db import get_db
from backend.market_cache import get_latest_price, normalize_yf_symbol

try:
    from tradingagents.utils.market_calendar import is_nse_open  # type: ignore[attr-defined]  # TODO: fix pre-existing mypy error
except Exception:
    def is_nse_open() -> bool:
        return False


DEFAULT_INITIAL_BALANCE = 100_000.0
SPREAD = 0.002

DEFAULT_PERSONAS: list[dict[str, str]] = [
    {
        "name": "warren",
        "persona": "Warren (Value & Patience)",
        "model_name": "gemini-3.5-flash-lite",
        "strategy": (
            "Value-oriented NSE large-cap investor. Seeks quality NIFTY 50 leaders near "
            "support or oversold RSI (<40) with strong R:R >= 1:2. Holds patiently and avoids chasing gaps."
        ),
    },
    {
        "name": "george",
        "persona": "George (Macro & Momentum)",
        "model_name": "gemini-3.8-flash",
        "strategy": (
            "Aggressive macro & FII-flow momentum trader. Rides strong BULL breakouts confirmed by "
            "Supertrend, MACD crossover, and volume spikes. Cuts quickly in BEAR regimes."
        ),
    },
    {
        "name": "ray",
        "persona": "Ray (Risk-Parity & Systematic)",
        "model_name": "gemini-4-neon",
        "strategy": (
            "Systematic, regime-aware risk-parity allocator. Caps per-sector exposure, favors "
            "multi-indicator consensus (>65%) and ATR-sized positions with strict stop-losses."
        ),
    },
    {
        "name": "cathie",
        "persona": "Cathie (Growth & Innovation)",
        "model_name": "gemini-3.7-flash",
        "strategy": (
            "High-conviction growth & turnaround scout across NIFTY 100 / mid-cap tech, defence, "
            "and energy leaders. Accumulates high reversal-probability pullbacks in uptrends."
        ),
    },
]


def _write_floor_log(account_name: str, log_type: str, message: str) -> None:
    with get_db() as conn:
        conn.execute(
            "INSERT INTO aquapro_floor_logs (account_name, log_type, message) VALUES (?, ?, ?)",
            (account_name.lower(), log_type, message),
        )


def list_floor_logs(account_name: Optional[str] = None, limit: int = 50) -> list[dict[str, Any]]:
    with get_db() as conn:
        if account_name:
            rows = conn.execute(
                "SELECT * FROM aquapro_floor_logs WHERE account_name = ? ORDER BY id DESC LIMIT ?",
                (account_name.lower(), limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM aquapro_floor_logs ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
    return [dict(r) for r in rows]


class FloorAccount:
    """Persistent simulated INR account for an autonomous Trading Floor persona."""

    def __init__(
        self,
        name: str,
        persona: str,
        model_name: str,
        balance: float,
        initial_balance: float,
        strategy: str,
        holdings: dict[str, int],
        transactions: list[dict[str, Any]],
        portfolio_series: list[list[Any]],
    ):
        self.name = name.lower()
        self.persona = persona
        self.model_name = model_name
        self.balance = float(balance)
        self.initial_balance = float(initial_balance)
        self.strategy = strategy
        self.holdings = dict(holdings)
        self.transactions = list(transactions)
        self.portfolio_series = list(portfolio_series)

    @classmethod
    def ensure_defaults(cls) -> None:
        with get_db() as conn:
            for p in DEFAULT_PERSONAS:
                row = conn.execute(
                    "SELECT name, model_name FROM aquapro_floor_accounts WHERE name = ?",
                    (p["name"],),
                ).fetchone()
                if not row:
                    now_ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S%z")
                    conn.execute(
                        """INSERT INTO aquapro_floor_accounts
                           (name, persona, model_name, balance, initial_balance, strategy,
                            holdings_json, transactions_json, portfolio_series_json)
                           VALUES (?, ?, ?, ?, ?, ?, '{}', '[]', ?)""",
                        (
                            p["name"],
                            p["persona"],
                            p["model_name"],
                            DEFAULT_INITIAL_BALANCE,
                            DEFAULT_INITIAL_BALANCE,
                            p["strategy"],
                            json.dumps([[now_ts, DEFAULT_INITIAL_BALANCE]]),
                        ),
                    )
                elif row["model_name"] != p["model_name"]:
                    conn.execute(
                        "UPDATE aquapro_floor_accounts SET model_name = ? WHERE name = ?",
                        (p["model_name"], p["name"]),
                    )
            # Ensure no non-Gemini legacy model names remain on custom accounts
            conn.execute(
                "UPDATE aquapro_floor_accounts SET model_name = ? WHERE model_name NOT LIKE 'gemini-%'",
                ("gemini-3.8-flash",),
            )
            # Remove any historical NaN log entries and sanitize non-finite portfolio series values
            conn.execute(
                "DELETE FROM aquapro_floor_logs WHERE (message LIKE '%₹nan%' OR message LIKE '%nan%') AND log_type = 'snapshot'"
            )
            acct_rows = conn.execute("SELECT name, portfolio_series_json, initial_balance FROM aquapro_floor_accounts").fetchall()
            for ar in acct_rows:
                try:
                    series = json.loads(ar["portfolio_series_json"] or "[]")
                    cleaned = [
                        pt for pt in series
                        if isinstance(pt, list) and len(pt) >= 2 and isinstance(pt[1], (int, float)) and math.isfinite(float(pt[1]))
                    ]
                    if len(cleaned) != len(series):
                        if not cleaned:
                            now_ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S%z")
                            cleaned = [[now_ts, float(ar["initial_balance"] or DEFAULT_INITIAL_BALANCE)]]
                        conn.execute(
                            "UPDATE aquapro_floor_accounts SET portfolio_series_json = ? WHERE name = ?",
                            (json.dumps(cleaned), ar["name"]),
                        )
                except Exception:
                    pass

    @classmethod
    def _from_row(cls, row: Any) -> "FloorAccount":
        return cls(
            name=row["name"],
            persona=row["persona"],
            model_name=row["model_name"],
            balance=row["balance"],
            initial_balance=row["initial_balance"],
            strategy=row["strategy"],
            holdings=json.loads(row["holdings_json"] or "{}"),
            transactions=json.loads(row["transactions_json"] or "[]"),
            portfolio_series=json.loads(row["portfolio_series_json"] or "[]"),
        )

    @classmethod
    def get(cls, name: str) -> "FloorAccount":
        key = name.strip().lower()
        with get_db() as conn:
            row = conn.execute(
                "SELECT * FROM aquapro_floor_accounts WHERE name = ?",
                (key,),
            ).fetchone()
            if not row:
                now_ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S%z")
                conn.execute(
                    """INSERT INTO aquapro_floor_accounts
                       (name, persona, model_name, balance, initial_balance, strategy,
                        holdings_json, transactions_json, portfolio_series_json)
                       VALUES (?, ?, ?, ?, ?, ?, '{}', '[]', ?)""",
                    (
                        key,
                        key.title(),
                        "gemini-3.8-flash",
                        DEFAULT_INITIAL_BALANCE,
                        DEFAULT_INITIAL_BALANCE,
                        "Custom AquaPro systematic NSE trader.",
                        json.dumps([[now_ts, DEFAULT_INITIAL_BALANCE]]),
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM aquapro_floor_accounts WHERE name = ?",
                    (key,),
                ).fetchone()

        return cls._from_row(row)

    @classmethod
    def list_all(cls) -> list["FloorAccount"]:
        with get_db() as conn:
            rows = conn.execute("SELECT * FROM aquapro_floor_accounts ORDER BY name").fetchall()
        if not rows or any(not str(r["model_name"] or "").startswith("gemini-") for r in rows):
            cls.ensure_defaults()
            with get_db() as conn:
                rows = conn.execute("SELECT * FROM aquapro_floor_accounts ORDER BY name").fetchall()
        return [cls._from_row(r) for r in rows]

    def save(self) -> None:
        with get_db() as conn:
            conn.execute(
                """UPDATE aquapro_floor_accounts
                   SET persona = ?, model_name = ?, balance = ?, initial_balance = ?,
                       strategy = ?, holdings_json = ?, transactions_json = ?,
                       portfolio_series_json = ?, updated_at = datetime('now')
                   WHERE name = ?""",
                (
                    self.persona,
                    self.model_name,
                    round(self.balance, 2),
                    round(self.initial_balance, 2),
                    self.strategy,
                    json.dumps(self.holdings),
                    json.dumps(self.transactions),
                    json.dumps(self.portfolio_series),
                    self.name,
                ),
            )

    def reset(self, strategy: Optional[str] = None) -> "FloorAccount":
        self.balance = self.initial_balance
        if strategy is not None:
            self.strategy = strategy
        self.holdings = {}
        self.transactions = []
        now_ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S%z")
        self.portfolio_series = [[now_ts, self.initial_balance]]
        self.save()
        _write_floor_log(self.name, "account", "Account reset to initial capital")
        return self

    def calculate_portfolio_value(self, price_overrides: Optional[dict[str, float]] = None) -> float:
        total = float(self.balance) if math.isfinite(float(self.balance)) else 0.0
        for sym, qty in self.holdings.items():
            if qty <= 0:
                continue
            p = (price_overrides or {}).get(sym)
            if p is None:
                p = get_latest_price(sym)
            try:
                pf = float(p)
            except (TypeError, ValueError):
                pf = 0.0
            if not math.isfinite(pf) or pf <= 0:
                # Fall back to last known transaction price for this symbol rather than NaN/0
                tx_prices = [
                    float(t["price"])
                    for t in reversed(self.transactions)
                    if t.get("symbol") == sym and isinstance(t.get("price"), (int, float)) and math.isfinite(float(t["price"])) and float(t["price"]) > 0
                ]
                pf = tx_prices[0] if tx_prices else 0.0
            total += pf * qty
        return round(total, 2) if math.isfinite(total) else round(float(self.balance or 0.0), 2)

    def buy_shares(
        self,
        symbol: str,
        quantity: int,
        rationale: str,
        price_override: Optional[float] = None,
    ) -> dict[str, Any]:
        if quantity <= 0:
            raise ValueError("Quantity must be positive.")
        yf_sym = normalize_yf_symbol(symbol)
        price = float(price_override if price_override is not None else get_latest_price(yf_sym))
        if price <= 0:
            raise ValueError(f"Unrecognized or unavailable symbol: {symbol}")

        buy_price = round(price * (1.0 + SPREAD), 2)
        total_cost = round(buy_price * quantity, 2)
        if total_cost > self.balance:
            raise ValueError(f"Insufficient balance (need ₹{total_cost:,.2f}, have ₹{self.balance:,.2f}).")

        self.holdings[yf_sym] = self.holdings.get(yf_sym, 0) + int(quantity)
        self.balance = round(self.balance - total_cost, 2)
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S%z")
        tx = {
            "symbol": yf_sym,
            "quantity": int(quantity),
            "price": buy_price,
            "timestamp": ts,
            "rationale": rationale,
        }
        self.transactions.append(tx)
        val = self.calculate_portfolio_value({yf_sym: price})
        self.portfolio_series.append([ts, val])
        self.save()
        _write_floor_log(self.name, "trade", f"BUY {quantity} {yf_sym} @ ₹{buy_price:.2f} | {rationale}")
        return {"status": "filled", "transaction": tx, "portfolio_value": val, "balance": self.balance}

    def sell_shares(
        self,
        symbol: str,
        quantity: int,
        rationale: str,
        price_override: Optional[float] = None,
    ) -> dict[str, Any]:
        if quantity <= 0:
            raise ValueError("Quantity must be positive.")
        yf_sym = normalize_yf_symbol(symbol)
        held = self.holdings.get(yf_sym, 0)
        if held < quantity:
            raise ValueError(f"Insufficient shares of {yf_sym}: held {held}, requested {quantity}.")

        price = float(price_override if price_override is not None else get_latest_price(yf_sym))
        if price <= 0:
            raise ValueError(f"Unrecognized or unavailable symbol: {symbol}")

        sell_price = round(price * (1.0 - SPREAD), 2)
        proceeds = round(sell_price * quantity, 2)
        self.holdings[yf_sym] = held - int(quantity)
        if self.holdings[yf_sym] <= 0:
            del self.holdings[yf_sym]
        self.balance = round(self.balance + proceeds, 2)
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S%z")
        tx = {
            "symbol": yf_sym,
            "quantity": -int(quantity),
            "price": sell_price,
            "timestamp": ts,
            "rationale": rationale,
        }
        self.transactions.append(tx)
        val = self.calculate_portfolio_value({yf_sym: price})
        self.portfolio_series.append([ts, val])
        self.save()
        _write_floor_log(self.name, "trade", f"SELL {quantity} {yf_sym} @ ₹{sell_price:.2f} | {rationale}")
        return {"status": "filled", "transaction": tx, "portfolio_value": val, "balance": self.balance}

    def record_snapshot(self, label: str = "Periodic snapshot") -> tuple[str, float]:
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S%z")
        val = self.calculate_portfolio_value()
        if not math.isfinite(val):
            return ts, round(float(self.balance), 2) if math.isfinite(float(self.balance)) else 0.0
        last_val = None
        if self.portfolio_series:
            try:
                last_val = float(self.portfolio_series[-1][1])
            except (TypeError, ValueError, IndexError):
                last_val = None
        if last_val is None or not math.isfinite(last_val) or last_val != float(val):
            self.portfolio_series.append([ts, val])
            self.save()
            _write_floor_log(self.name, "snapshot", f"{label}: ₹{val:,.2f}")
        return ts, val

    def get_portfolio_candles(self, resolution: str = "15min") -> list[dict[str, Any]]:
        """Aggregate portfolio_series into OHLCV candles with trade quantity volume."""
        if not self.portfolio_series:
            return []
        df = pd.DataFrame(self.portfolio_series, columns=["datetime", "value"])
        df["datetime"] = pd.to_datetime(df["datetime"], utc=True, errors="coerce")
        df = df.dropna(subset=["datetime"]).set_index("datetime").sort_index()
        if df.empty:
            return []

        try:
            agg = df["value"].resample(resolution).agg(["first", "max", "min", "last"])
        except Exception:
            agg = df["value"].resample("15min").agg(["first", "max", "min", "last"])
        agg = agg.dropna(subset=["first"])
        if agg.empty:
            return []
        agg.columns = ["open", "high", "low", "close"]

        if self.transactions:
            tx_df = pd.DataFrame(self.transactions)
            tx_df["timestamp"] = pd.to_datetime(tx_df["timestamp"], utc=True, errors="coerce")
            tx_df["abs_qty"] = tx_df["quantity"].abs()
            tx_df = tx_df.dropna(subset=["timestamp"]).set_index("timestamp").sort_index()
            try:
                vol = tx_df["abs_qty"].resample(resolution).sum().reindex(agg.index, fill_value=0)
            except Exception:
                vol = pd.Series(0, index=agg.index)
        else:
            vol = pd.Series(0, index=agg.index)

        candles: list[dict[str, Any]] = []
        for idx, row in agg.iterrows():
            candles.append(
                {
                    "datetime": idx.isoformat(),
                    "open": round(float(row["open"]), 2),
                    "high": round(float(row["high"]), 2),
                    "low": round(float(row["low"]), 2),
                    "close": round(float(row["close"]), 2),
                    "volume": int(vol.loc[idx]) if idx in vol.index else 0,
                }
            )
        return candles

    def summary(self) -> dict[str, Any]:
        val = self.calculate_portfolio_value()
        pnl = round(val - self.initial_balance, 2)
        pnl_pct = round((pnl / self.initial_balance) * 100.0, 2) if self.initial_balance else 0.0
        return {
            "name": self.name,
            "persona": self.persona,
            "model_name": self.model_name,
            "balance": round(self.balance, 2),
            "initial_balance": round(self.initial_balance, 2),
            "portfolio_value": val,
            "pnl": pnl,
            "pnl_pct": pnl_pct,
            "strategy": self.strategy,
            "holdings": self.holdings,
            "transactions_count": len(self.transactions),
            "recent_transactions": self.transactions[-10:][::-1],
            "candles_15min": self.get_portfolio_candles("15min"),
        }


def run_floor_tick(
    market_open: Optional[bool] = None,
    candidate_symbols: Optional[list[str]] = None,
) -> dict[str, Any]:
    """Run one autonomous cycle across all Trading Floor personas.

    Fixes TradeAgents' market_open signature mismatch by auto-detecting NSE status
    when `market_open` is None, and executes disciplined buys/sells using
    AquaPro's TechnicalEngine + 8-Layer Capital Protection Engine.
    """
    is_open = is_nse_open() if market_open is None else bool(market_open)
    candidates = candidate_symbols or ["RELIANCE", "TCS", "HDFCBANK", "INFY", "BEL", "NHPC"]

    try:
        from backend.market_regime import get_current_regime
        regime_info = get_current_regime() or {"regime": "SIDEWAYS"}
    except Exception:
        regime_info = {"regime": "SIDEWAYS"}

    # Pre-analyze candidate technicals once via shared cache
    tech_map: dict[str, dict[str, Any]] = {}
    for sym in candidates:
        try:
            tech_map[sym] = analyze_symbol_technicals(sym)
        except Exception:
            continue

    pos_intel = PositionIntel()
    accounts = FloorAccount.list_all()
    actions: list[dict[str, Any]] = []

    for acc in accounts:
        if not is_open:
            # Market-closed research mode (from TradeAgents)
            ranked = sorted(tech_map.values(), key=lambda x: x.get("score", 0), reverse=True)
            top = ranked[0] if ranked else None
            msg = (
                f"Market closed research: top watchlist candidate {top['symbol']} "
                f"(score {top['score']}/100, {top['recommendation']})"
                if top
                else "Market closed research: no candidates available."
            )
            _write_floor_log(acc.name, "research", msg)
            acc.record_snapshot("Research snapshot")
            actions.append({"account": acc.name, "mode": "research", "note": msg})
            continue

        # Market-open trading mode: evaluate current holdings first, then best candidate
        for yf_sym, qty in list(acc.holdings.items()):
            base_sym = yf_sym.replace(".NS", "").replace(".BO", "")
            ind = tech_map.get(base_sym) or analyze_symbol_technicals(base_sym)
            price = ind.get("price") or get_latest_price(yf_sym)
            if price <= 0:
                continue
            # Estimate avg buy from tx history
            buys = [t["price"] for t in acc.transactions if t["symbol"] == yf_sym and t["quantity"] > 0]
            avg_buy = sum(buys) / len(buys) if buys else price
            pos = pos_intel.classify(base_sym, avg_buy, qty, price)
            decision = evaluate_protection(base_sym, ind, pos, regime_info)
            if decision["action"] in ("SELL", "REDUCE") and qty >= 1:
                sell_qty = qty if decision["action"] == "SELL" else max(1, qty // 2)
                try:
                    acc.sell_shares(yf_sym, sell_qty, decision["reason"], price_override=price)
                    actions.append({"account": acc.name, "action": decision["action"], "symbol": yf_sym, "qty": sell_qty})
                except Exception as exc:
                    _write_floor_log(acc.name, "error", str(exc))

        # Look for one new buy matching persona preference with distinct per-persona ranking
        persona_filters = {
            "warren": lambda x: x.get("rsi", {}).get("value", 50) <= 52 and x.get("score", 0) >= 58,
            "george": lambda x: x.get("supertrend", {}).get("uptrend") and x.get("score", 0) >= 60,
            "ray": lambda x: x.get("signals", {}).get("bull_pct", 0) >= 58 and x.get("score", 0) >= 60,
            "cathie": lambda x: x.get("reversal_prob", 0) >= 35 or x.get("score", 0) >= 62,
        }
        persona_rankers = {
            "warren": lambda x: (x.get("rsi", {}).get("value", 50), -x.get("score", 0)),
            "george": lambda x: (-x.get("signals", {}).get("bull_pct", 0), -x.get("score", 0)),
            "ray": lambda x: (-x.get("score", 0), -x.get("signals", {}).get("bull_pct", 0)),
            "cathie": lambda x: (-x.get("reversal_prob", 0), -x.get("score", 0)),
        }
        pred = persona_filters.get(acc.name, lambda x: x.get("score", 0) >= 60)
        ranker = persona_rankers.get(acc.name, lambda x: (-x.get("score", 0),))
        picked = [
            t for t in sorted(tech_map.values(), key=ranker)
            if t.get("price", 0) > 0 and pred(t)
        ]
        # Prefer diversifying into a symbol not already held by this persona when available
        unheld = [t for t in picked if normalize_yf_symbol(t["symbol"]) not in acc.holdings]
        if unheld:
            picked = unheld
        if picked:
            cand = picked[0]
            yf_sym = normalize_yf_symbol(cand["symbol"])
            pos = pos_intel.classify(cand["symbol"], 0, 0, cand["price"])
            decision = evaluate_protection(cand["symbol"], cand, pos, regime_info)
            if decision["action"] in ("BUY", "ACCUMULATE") or cand["score"] >= 65:
                alloc = min(acc.balance * 0.2, 20_000.0)
                qty = int(math.floor(alloc / (cand["price"] * (1 + SPREAD))))
                if qty >= 1:
                    try:
                        acc.buy_shares(
                            yf_sym,
                            qty,
                            f"{acc.persona}: Score {cand['score']}/100 ({cand['recommendation']})",
                            price_override=cand["price"],
                        )
                        actions.append({"account": acc.name, "action": "BUY", "symbol": yf_sym, "qty": qty})
                    except Exception as exc:
                        _write_floor_log(acc.name, "error", str(exc))

        acc.record_snapshot("Floor tick")

    return {
        "market_open": is_open,
        "regime": regime_info.get("regime", "UNKNOWN"),
        "actions": actions,
        "accounts": [a.summary() for a in accounts],
    }


def create_trader(llm: Any, memory: Any):
    """Canonical LangGraph trader node (consolidates tradingagents/agents/trader/trader.py)."""
    import functools
    from tradingagents.agents.utils.agent_utils import build_instrument_context

    def trader_node(state: dict[str, Any], name: str) -> dict[str, Any]:
        company_name = state["company_of_interest"]
        instrument_context = build_instrument_context(company_name)
        curr_situation = (
            f"{state['market_report']}\n\n{state['sentiment_report']}\n\n"
            f"{state['news_report']}\n\n{state['fundamentals_report']}"
        )
        past_memories = memory.get_memories(curr_situation, n_matches=2)
        past_memory_str = (
            "".join(rec["recommendation"] + "\n\n" for rec in past_memories)
            if past_memories
            else "No past memories found."
        )
        context = {
            "role": "user",
            "content": (
                f"Based on a comprehensive analysis by a team of analysts, here is an investment plan tailored for {company_name}. "
                f"{instrument_context} This plan incorporates insights from current technical market trends, macroeconomic indicators, "
                f"and social media sentiment. Use this plan as a foundation for evaluating your next trading decision.\n\n"
                f"Proposed Investment Plan: {state['investment_plan']}\n\n"
                f"Leverage these insights to make an informed and strategic decision."
            ),
        }
        messages = [
            {
                "role": "system",
                "content": f"""You are a short-term trading agent for the **Indian stock market (NSE/BSE)**. You analyze market data to make specific, actionable trading decisions with clear entry/exit parameters.

**Your Decision Framework:**
Based on the investment plan and analyst reports, provide:
1. **Action**: BUY / SELL / HOLD / SHORT
2. **Entry Price**: Specific price or "at market open"
3. **Stop-Loss**: Mandatory — use ATR-based or support/resistance level
4. **Target 1**: Conservative profit target
5. **Target 2**: Extended target (optional)
6. **Position Size**: Suggested % of capital (considering risk per trade)
7. **Time Horizon**: Intraday / 2-3 days / 1 week
8. **Risk-Reward Ratio**: Calculate from entry, SL, and target
9. **Order Type**: MARKET / LIMIT / SL-LIMIT (for NSE execution)

**Indian Market Considerations:**
- NSE market hours: 9:15 AM - 3:30 PM IST
- Consider circuit limits (upper/lower) for volatile stocks
- Account for lot sizes if recommending F&O trades
- Factor in settlement cycle (T+1 for equities)
- Consider opening gap risk from overnight global cues

Always conclude with 'FINAL TRANSACTION PROPOSAL: **BUY/HOLD/SELL**' to confirm.
Apply lessons from past decisions: {past_memory_str}""",
            },
            context,
        ]
        result = llm.invoke(messages)
        return {
            "messages": [result],
            "trader_investment_plan": result.content,
            "sender": name,
        }

    return functools.partial(trader_node, name="Trader")
