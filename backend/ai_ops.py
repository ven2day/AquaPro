"""AI Ops & USD Spending Budget Tracker ($30 default limit).

Logs every LLM call (model, operation, ticker, input/output tokens, USD cost,
latency) into SQLite `ai_ops_calls` and tracks remaining budget in USD/INR.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import json
from typing import Any, Iterator, Optional

from backend.db import ensure_db, get_db, get_setting, set_setting
from backend.stats_callback import MODEL_COSTS, USD_TO_INR

_BUDGET_SETTINGS_KEY = "ai_ops_budget_config"
_OP_CTX: ContextVar[str] = ContextVar("ai_ops_operation", default="llm_call")
_TICKER_CTX: ContextVar[Optional[str]] = ContextVar("ai_ops_ticker", default=None)


class BudgetExceededError(RuntimeError):
    """Raised before an LLM call when hard_stop_on_limit is enabled and budget is exhausted."""


def _default_budget_config() -> dict[str, Any]:
    return {
        "budget_limit_usd": 30.0,
        "hard_stop_on_limit": True,
        "warn_at_pct": 80.0,
        "usd_to_inr": float(USD_TO_INR),
    }


def get_budget_config() -> dict[str, Any]:
    ensure_db()
    cfg = _default_budget_config()
    raw = get_setting(_BUDGET_SETTINGS_KEY)
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                cfg.update(parsed)
        except Exception:
            pass
    cfg["budget_limit_usd"] = max(0.0, round(float(cfg.get("budget_limit_usd") if cfg.get("budget_limit_usd") is not None else 30.0), 4))  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
    cfg["hard_stop_on_limit"] = bool(cfg.get("hard_stop_on_limit", True))
    cfg["warn_at_pct"] = max(10.0, min(99.0, float(cfg.get("warn_at_pct") or 80.0)))
    cfg["usd_to_inr"] = max(1.0, float(cfg.get("usd_to_inr") or USD_TO_INR))
    return cfg


def save_budget_config(updates: dict[str, Any]) -> dict[str, Any]:
    cfg = get_budget_config()
    if updates.get("budget_limit_usd") is not None:
        cfg["budget_limit_usd"] = max(0.0, round(float(updates["budget_limit_usd"]), 4))
    if updates.get("hard_stop_on_limit") is not None:
        cfg["hard_stop_on_limit"] = bool(updates["hard_stop_on_limit"])
    if updates.get("warn_at_pct") is not None:
        cfg["warn_at_pct"] = max(10.0, min(99.0, float(updates["warn_at_pct"])))
    set_setting(_BUDGET_SETTINGS_KEY, json.dumps(cfg))
    return get_budget_config()


@contextmanager
def ai_ops_scope(operation: str, ticker: Optional[str] = None) -> Iterator[None]:
    """Attach semantic operation/ticker labels to nested LLM calls cleanly."""
    t_op = _OP_CTX.set(operation or "llm_call")
    t_tk = _TICKER_CTX.set(ticker.upper() if ticker else None)
    try:
        yield
    finally:
        _OP_CTX.reset(t_op)
        _TICKER_CTX.reset(t_tk)


def current_ai_ops_context() -> dict[str, Optional[str]]:
    return {"operation": _OP_CTX.get(), "ticker": _TICKER_CTX.get()}


def resolve_model_pricing(model: str) -> dict[str, float]:
    """Look up per-1M-token USD pricing cleanly with sensible family fallback."""
    m = (model or "").strip().lower()
    if m in MODEL_COSTS:
        return MODEL_COSTS[m]
    for key, val in MODEL_COSTS.items():
        if m.startswith(key) or key in m:
            return val
    if "lite" in m:
        return {"input": 0.75, "output": 4.50}
    if "pro" in m or "neon" in m or "carbon" in m or "hydrogen" in m:
        return {"input": 1.25, "output": 5.00}
    return {"input": 0.75, "output": 3.75}


def calculate_call_cost_usd(model: str, tokens_in: int, tokens_out: int) -> float:
    rates = resolve_model_pricing(model)
    usd = (max(0, tokens_in) / 1_000_000.0) * rates["input"] + (max(0, tokens_out) / 1_000_000.0) * rates["output"]
    return round(usd, 6)


def _get_spent_usd_sync() -> float:
    ensure_db()
    with get_db() as conn:
        row = conn.execute(
            "SELECT COALESCE(SUM(cost_usd), 0.0) AS total FROM ai_ops_calls WHERE status = 'ok'"
        ).fetchone()
    return float(row["total"] if row else 0.0)


def check_budget_available(model: str = "") -> dict[str, Any]:
    """Verify spend has not exceeded budget_limit_usd; raises BudgetExceededError on hard cap."""
    cfg = get_budget_config()
    spent = _get_spent_usd_sync()
    limit_usd = float(cfg["budget_limit_usd"])
    remaining = max(0.0, round(limit_usd - spent, 6))
    if cfg["hard_stop_on_limit"] and limit_usd > 0 and spent >= limit_usd:
        try:
            with get_db() as conn:
                ctx = current_ai_ops_context()
                conn.execute(
                    """INSERT INTO ai_ops_calls
                       (provider, model, operation, ticker, tokens_in, tokens_out, total_tokens, cost_usd, cost_inr, status)
                       VALUES ('google', ?, ?, ?, 0, 0, 0, 0.0, 0.0, 'blocked_budget')""",
                    (model or "gemini", ctx["operation"], ctx["ticker"]),
                )
        except Exception:
            pass
        raise BudgetExceededError(
            f"AI budget limit (${limit_usd:.2f} USD) reached — spent ${spent:.4f} USD. "
            "Increase limit or disable hard stop in Settings -> AI Ops."
        )
    return {"limit_usd": limit_usd, "spent_usd": round(spent, 6), "remaining_usd": remaining}


def _extract_tokens_from_message(msg: Any) -> tuple[str, int, int]:
    model_name = ""
    tokens_in = 0
    tokens_out = 0
    if msg is None:
        return model_name, 0, 0

    um = getattr(msg, "usage_metadata", None)
    if isinstance(um, dict):
        tokens_in = int(um.get("input_tokens") or um.get("prompt_tokens") or um.get("prompt_token_count") or 0)
        tokens_out = int(um.get("output_tokens") or um.get("completion_tokens") or um.get("candidates_token_count") or 0)

    rm = getattr(msg, "response_metadata", None)
    if isinstance(rm, dict):
        model_name = str(rm.get("model_name") or rm.get("model") or "")
        usage = rm.get("token_usage") or rm.get("usage_metadata") or rm.get("usage") or {}
        if isinstance(usage, dict) and (tokens_in == 0 and tokens_out == 0):
            tokens_in = int(usage.get("prompt_tokens") or usage.get("input_tokens") or usage.get("prompt_token_count") or 0)
            tokens_out = int(usage.get("completion_tokens") or usage.get("output_tokens") or usage.get("candidates_token_count") or 0)

    return model_name, tokens_in, tokens_out


def record_llm_call(
    model: str,
    tokens_in: int,
    tokens_out: int,
    operation: str = "llm_call",
    ticker: Optional[str] = None,
    latency_ms: Optional[float] = None,
    provider: str = "google",
    status: str = "ok",
) -> dict[str, Any]:
    ensure_db()
    tin = max(0, int(tokens_in or 0))
    tout = max(0, int(tokens_out or 0))
    tot = tin + tout
    cost_usd = calculate_call_cost_usd(model, tin, tout) if status == "ok" else 0.0
    cost_inr = round(cost_usd * USD_TO_INR, 4)
    lat = round(float(latency_ms), 1) if latency_ms is not None else None

    with get_db() as conn:
        cur = conn.execute(
            """INSERT INTO ai_ops_calls
               (provider, model, operation, ticker, tokens_in, tokens_out, total_tokens,
                cost_usd, cost_inr, latency_ms, status)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (provider, model, operation, ticker, tin, tout, tot, cost_usd, cost_inr, lat, status),
        )
        call_id = cur.lastrowid

    return {
        "id": call_id,
        "provider": provider,
        "model": model,
        "operation": operation,
        "ticker": ticker,
        "tokens_in": tin,
        "tokens_out": tout,
        "total_tokens": tot,
        "cost_usd": cost_usd,
        "cost_inr": cost_inr,
        "latency_ms": lat,
        "status": status,
    }


def record_ai_call_from_message(
    model: str,
    message: Any,
    operation: Optional[str] = None,
    ticker: Optional[str] = None,
    latency_ms: Optional[float] = None,
) -> Optional[dict[str, Any]]:
    try:
        resolved_model, tin, tout = _extract_tokens_from_message(message)
        eff_model = resolved_model or model or "gemini"
        ctx = current_ai_ops_context()
        return record_llm_call(
            model=eff_model,
            tokens_in=tin,
            tokens_out=tout,
            operation=operation or ctx.get("operation") or "llm_call",
            ticker=ticker or ctx.get("ticker"),
            latency_ms=latency_ms,
        )
    except Exception:
        return None


def reset_ai_ops_ledger(new_limit_usd: Optional[float] = None) -> dict[str, Any]:
    ensure_db()
    with get_db() as conn:
        cur = conn.execute("DELETE FROM ai_ops_calls")
        deleted = cur.rowcount
    if new_limit_usd is not None:
        save_budget_config({"budget_limit_usd": float(new_limit_usd)})
    return {"ok": True, "deleted": deleted, "budget": get_ai_ops_summary(limit=10)["budget"]}


def get_ai_ops_summary(limit: int = 100) -> dict[str, Any]:
    ensure_db()
    cfg = get_budget_config()
    limit_usd = float(cfg["budget_limit_usd"])
    fx = float(cfg["usd_to_inr"])

    with get_db() as conn:
        agg = conn.execute(
            """SELECT COUNT(*) AS calls,
                      COALESCE(SUM(tokens_in), 0) AS tin,
                      COALESCE(SUM(tokens_out), 0) AS tout,
                      COALESCE(SUM(total_tokens), 0) AS ttot,
                      COALESCE(SUM(cost_usd), 0.0) AS usd
               FROM ai_ops_calls WHERE status = 'ok'"""
        ).fetchone()
        by_model_rows = conn.execute(
            """SELECT model,
                      COUNT(*) AS calls,
                      COALESCE(SUM(tokens_in), 0) AS tokens_in,
                      COALESCE(SUM(tokens_out), 0) AS tokens_out,
                      COALESCE(SUM(total_tokens), 0) AS total_tokens,
                      COALESCE(SUM(cost_usd), 0.0) AS cost_usd
               FROM ai_ops_calls
               WHERE status = 'ok'
               GROUP BY model
               ORDER BY cost_usd DESC"""
        ).fetchall()
        by_op_rows = conn.execute(
            """SELECT operation,
                      COUNT(*) AS calls,
                      COALESCE(SUM(total_tokens), 0) AS total_tokens,
                      COALESCE(SUM(cost_usd), 0.0) AS cost_usd
               FROM ai_ops_calls
               WHERE status = 'ok'
               GROUP BY operation
               ORDER BY cost_usd DESC"""
        ).fetchall()
        recent_rows = conn.execute(
            """SELECT id, provider, model, operation, ticker, tokens_in, tokens_out,
                      total_tokens, cost_usd, cost_inr, latency_ms, status, created_at
               FROM ai_ops_calls
               ORDER BY id DESC
               LIMIT ?""",
            (max(1, min(500, int(limit))),),
        ).fetchall()

    spent_usd = float(agg["usd"] if agg else 0.0)
    calls = int(agg["calls"] if agg else 0)
    remaining_usd = max(0.0, limit_usd - spent_usd)
    used_pct = round(min(100.0, (spent_usd / limit_usd) * 100.0), 2) if limit_usd > 0 else 0.0

    if limit_usd > 0 and spent_usd >= limit_usd:
        budget_status = "exhausted"
    elif used_pct >= cfg["warn_at_pct"]:
        budget_status = "warning"
    else:
        budget_status = "ok"

    return {
        "budget": {
            "limit_usd": round(limit_usd, 2),
            "spent_usd": round(spent_usd, 4),
            "remaining_usd": round(remaining_usd, 4),
            "spent_inr": round(spent_usd * fx, 2),
            "remaining_inr": round(remaining_usd * fx, 2),
            "used_pct": used_pct,
            "hard_stop_on_limit": cfg["hard_stop_on_limit"],
            "warn_at_pct": cfg["warn_at_pct"],
            "status": budget_status,
        },
        "totals": {
            "total_calls": calls,
            "tokens_in": int(agg["tin"] if agg else 0),
            "tokens_out": int(agg["tout"] if agg else 0),
            "total_tokens": int(agg["ttot"] if agg else 0),
            "avg_cost_per_call_usd": round(spent_usd / calls, 6) if calls else 0.0,
        },
        "by_model": [
            {
                "model": r["model"],
                "calls": int(r["calls"]),
                "tokens_in": int(r["tokens_in"]),
                "tokens_out": int(r["tokens_out"]),
                "total_tokens": int(r["total_tokens"]),
                "cost_usd": round(float(r["cost_usd"]), 6),
            }
            for r in by_model_rows
        ],
        "by_operation": [
            {
                "operation": r["operation"],
                "calls": int(r["calls"]),
                "total_tokens": int(r["total_tokens"]),
                "cost_usd": round(float(r["cost_usd"]), 6),
            }
            for r in by_op_rows
        ],
        "recent_calls": [
            {
                **dict(r),
                "cost_usd": round(float(r["cost_usd"] or 0.0), 6),
                "cost_inr": round(float(r["cost_inr"] or 0.0), 4),
            }
            for r in recent_rows
        ],
    }
