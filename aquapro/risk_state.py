"""Persistent per-account daily risk state (day_pnl_pct, day_trades) in SQLite.

Ensures L1 circuit-breaker counters survive backend restarts and automatically
roll over to zero whenever `expected_latest_trading_day` advances.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Optional

from backend.db import ensure_db, get_db


def _resolve_trading_day(trading_day: Optional[date | str] = None) -> str:
    if isinstance(trading_day, datetime):
        return trading_day.date().isoformat()
    if isinstance(trading_day, date):
        return trading_day.isoformat()
    if isinstance(trading_day, str) and trading_day.strip():
        return trading_day.strip()[:10]
    from backend.market_cache import expected_latest_trading_day

    return expected_latest_trading_day().isoformat()


def _ensure_table() -> None:
    ensure_db()
    with get_db() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS risk_daily_state (
                account_id TEXT NOT NULL,
                trading_day TEXT NOT NULL,
                day_pnl_pct REAL NOT NULL DEFAULT 0.0,
                day_trades INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT DEFAULT (datetime('now')),
                PRIMARY KEY (account_id, trading_day)
            )
            """
        )


class RiskStateStore:
    """SQLite-backed store for daily L1 circuit breaker state per account."""

    def __init__(self, account_id: str = "default") -> None:
        self.account_id = (account_id or "default").strip() or "default"
        _ensure_table()

    def get(
        self,
        account_id: Optional[str] = None,
        *,
        trading_day: Optional[date | str] = None,
    ) -> dict[str, Any]:
        """Load active trading day's risk state, rolling over to 0.0 if the day changed."""
        acc = (account_id or self.account_id).strip() or "default"
        today_str = _resolve_trading_day(trading_day)
        _ensure_table()
        with get_db() as conn:
            row = conn.execute(
                "SELECT account_id, trading_day, day_pnl_pct, day_trades, updated_at "
                "FROM risk_daily_state WHERE account_id = ? AND trading_day = ?",
                (acc, today_str),
            ).fetchone()
            if row is not None:
                return dict(row)

            # New trading day (or brand-new account): roll over cleanly to fresh zero row
            conn.execute(
                """
                INSERT INTO risk_daily_state (account_id, trading_day, day_pnl_pct, day_trades, updated_at)
                VALUES (?, ?, 0.0, 0, datetime('now'))
                ON CONFLICT(account_id, trading_day) DO NOTHING
                """,
                (acc, today_str),
            )
            created = conn.execute(
                "SELECT account_id, trading_day, day_pnl_pct, day_trades, updated_at "
                "FROM risk_daily_state WHERE account_id = ? AND trading_day = ?",
                (acc, today_str),
            ).fetchone()
            return dict(created) if created is not None else {
                "account_id": acc,
                "trading_day": today_str,
                "day_pnl_pct": 0.0,
                "day_trades": 0,
            }

    def set(
        self,
        *,
        day_pnl_pct: Optional[float] = None,
        day_trades: Optional[int] = None,
        account_id: Optional[str] = None,
        trading_day: Optional[date | str] = None,
    ) -> dict[str, Any]:
        """Persist updated day_pnl_pct / day_trades immediately to SQLite."""
        acc = (account_id or self.account_id).strip() or "default"
        today_str = _resolve_trading_day(trading_day)
        current = self.get(acc, trading_day=today_str)
        new_pnl = float(day_pnl_pct) if day_pnl_pct is not None else float(current["day_pnl_pct"])
        new_trades = int(day_trades) if day_trades is not None else int(current["day_trades"])
        with get_db() as conn:
            conn.execute(
                """
                INSERT INTO risk_daily_state (account_id, trading_day, day_pnl_pct, day_trades, updated_at)
                VALUES (?, ?, ?, ?, datetime('now'))
                ON CONFLICT(account_id, trading_day) DO UPDATE SET
                    day_pnl_pct = excluded.day_pnl_pct,
                    day_trades = excluded.day_trades,
                    updated_at = datetime('now')
                """,
                (acc, today_str, new_pnl, new_trades),
            )
        return {
            "account_id": acc,
            "trading_day": today_str,
            "day_pnl_pct": new_pnl,
            "day_trades": new_trades,
        }

    def record_trade(
        self,
        *,
        delta_pnl_pct: float = 0.0,
        delta_trades: int = 1,
        account_id: Optional[str] = None,
        trading_day: Optional[date | str] = None,
    ) -> dict[str, Any]:
        current = self.get(account_id, trading_day=trading_day)
        return self.set(
            day_pnl_pct=float(current["day_pnl_pct"]) + float(delta_pnl_pct),
            day_trades=int(current["day_trades"]) + int(delta_trades),
            account_id=account_id,
            trading_day=trading_day,
        )


def rollover_risk_states(trading_day: Optional[date | str] = None) -> int:
    """Startup check: ensure every tracked account has a fresh row when trading day advances."""
    today_str = _resolve_trading_day(trading_day)
    _ensure_table()
    rolled = 0
    with get_db() as conn:
        accounts = [r["account_id"] for r in conn.execute("SELECT DISTINCT account_id FROM risk_daily_state").fetchall()]
        if not accounts:
            accounts = ["default"]
        for acc in accounts:
            existing = conn.execute(
                "SELECT 1 FROM risk_daily_state WHERE account_id = ? AND trading_day = ?",
                (acc, today_str),
            ).fetchone()
            if existing is None:
                conn.execute(
                    """
                    INSERT INTO risk_daily_state (account_id, trading_day, day_pnl_pct, day_trades, updated_at)
                    VALUES (?, ?, 0.0, 0, datetime('now'))
                    ON CONFLICT(account_id, trading_day) DO NOTHING
                    """,
                    (acc, today_str),
                )
                rolled += 1
    return rolled
