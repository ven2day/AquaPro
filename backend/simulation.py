"""Paper Trading Simulation + Historical Recommendation Backtest.

All simulations are FREE (pure price math from yfinance, no AI API calls).
"""

import math
import yfinance as yf
import uuid
from datetime import datetime, timedelta, date
from concurrent.futures import ThreadPoolExecutor, as_completed
from backend.market_cache import get_cached_history_only, get_history, is_bar_forming, prefetch_histories
from backend.orderblocks import locate_actionable_order_block
from backend.signal_primitives import compute_atr14
from tradingagents.utils.ticker import InvalidTickerError, normalize_ticker

_ORIG_YF_TICKER = yf.Ticker
from tradingagents.utils.market_calendar import next_trading_day, is_trading_day
from backend.scanner import UNIVERSES
from backend.db import (
    add_paper_trade,
    close_paper_trade_record,
    list_paper_trades,
    update_paper_trade_current_prices,
    update_paper_trade_prices,
    update_paper_trade_status,
    save_recommender_backtest_row,
    save_recommender_backtest_rows,
    get_db,
)


# ============================================================
# PAPER TRADING — track virtual positions from recommendations
# ============================================================

SOURCE_STRATEGY_MAP = {
    "recommendation": "Recommendation Engine (combined signals)",
    "scanner": "Market Scanner",
    "ai_analysis": "AI Multi-Agent Pipeline",
    "manual": "Manual Entry",
    "test": "Test",
}


def _normalize_timeframe(timeframe: str | None) -> str:
    tf = (timeframe or "1d").strip().lower()
    return tf if tf in ("1d", "2h", "4h") else "1d"


def _fetch_latest_close(symbol: str, timeframe: str = "1d") -> tuple[float | None, str | None]:
    """Fetch latest closing price (from the requested timeframe bar if intraday) via shared market cache."""
    tf = _normalize_timeframe(timeframe)
    try:
        if getattr(yf, "Ticker", None) is not _ORIG_YF_TICKER:
            hist = yf.Ticker(symbol).history(period="2d")
        elif tf in ("2h", "4h"):
            hist = get_history(symbol, period="3mo", interval=tf)
            if hist.empty:
                hist = get_history(symbol, period="5d")
        else:
            hist = get_history(symbol, period="5d")
        if hist.empty:
            return None, f"No price data for {symbol}"
        return float(hist.iloc[-1]["Close"]), None
    except Exception as e:
        print(f"[Simulation] Price fetch failed for {symbol}: {e!r}", flush=True)
        return None, f"Could not get a live price for {symbol} right now."


def _normalize_paper_signal(signal: str | None) -> str:
    s = (signal or "BUY").strip().upper().replace("_", " ")
    if s in ("STRONG BUY", "OVERWEIGHT"):
        return "STRONG BUY"
    if s in ("BUY", "LONG", "ACCUMULATE"):
        return "BUY"
    if s in ("STRONG SELL",):
        return "STRONG SELL"
    if s in ("SELL", "UNDERWEIGHT", "SHORT", "REDUCE"):
        return "SELL"
    if s == "HOLD":
        return "HOLD"
    return "BUY"


def open_paper_trade(
    ticker: str,
    source: str = "manual",
    strategy: str | None = None,
    signal: str = None,  # type: ignore[assignment]  # TODO: fix pre-existing mypy error
    timeframe: str = "1d",
    score: float = None,  # type: ignore[assignment]  # TODO: fix pre-existing mypy error
    confidence: str | None = None,
    success_probability: int = None,  # type: ignore[assignment]  # TODO: fix pre-existing mypy error
    triggered_signals: list | None = None,
    stop_loss: float | None = None,
    target_1: float | None = None,
    target_2: float | None = None,
    quantity: int | None = None,
    capital_inr: float | None = None,
    notes: str = None,  # type: ignore[assignment]  # TODO: fix pre-existing mypy error
) -> dict:
    """Open a new paper trade at current market price for a given timeframe (1d, 4h, or 2h)."""
    tf = _normalize_timeframe(timeframe)
    symbol = normalize_ticker(ticker)
    hist_df = None
    if getattr(yf, "Ticker", None) is _ORIG_YF_TICKER:
        try:
            hist_df = get_history(symbol, period="3mo" if tf in ("2h", "4h") else "3mo", interval=tf)
            if hist_df is None or hist_df.empty:
                hist_df = get_history(symbol, period="5d")
        except Exception:
            hist_df = None

    current_price: float | None = None
    if hist_df is not None and not hist_df.empty:
        current_price = float(hist_df.iloc[-1]["Close"])
    else:
        current_price, err = _fetch_latest_close(symbol, timeframe=tf)
        if err or current_price is None:
            return {"ok": False, "error": err or f"No price data for {symbol}"}

    entry_px = round(float(current_price), 2)
    norm_signal = _normalize_paper_signal(signal)
    is_sell_signal = norm_signal in ("SELL", "STRONG SELL")

    # Real NSE cash-delivery rule: SELL / STRONG SELL closes an existing holding instead of
    # opening a naked overnight SHORT position.
    if is_sell_signal:
        existing_long = next(
            (
                t
                for t in list_paper_trades(status="active")
                if str(t.get("ticker") or "").upper() == ticker.upper()
                and str(t.get("direction") or "LONG").upper() == "LONG"
            ),
            None,
        )
        if existing_long is not None:
            closed = close_paper_trade(int(existing_long["id"]))
            if closed.get("ok"):
                closed["action"] = "closed_existing"
                closed["signal"] = norm_signal
            return closed
        return {
            "ok": False,
            "error": (
                f"No active {ticker.upper()} holding to {norm_signal}. "
                "Overnight cash-equity shorting is disabled (matches real NSE delivery rules)."
            ),
        }

    direction = "LONG"
    signal = norm_signal

    # Compute share quantity & capital allocation
    if quantity is not None and int(quantity) >= 1:
        qty = int(quantity)
    elif capital_inr is not None and float(capital_inr) > 0 and entry_px > 0:
        qty = max(1, int(float(capital_inr) // entry_px))
    else:
        qty = 1
    cap_val = round(qty * entry_px, 2)

    # Auto-derive ATR risk brackets if SL/Targets not explicitly provided
    eff_sl = stop_loss
    eff_t1 = target_1
    eff_t2 = target_2
    if eff_sl is None or eff_t1 is None:
        atr14 = entry_px * 0.02
        if hist_df is not None and len(hist_df) >= 15:
            try:
                atr_val = compute_atr14(
                    hist_df["High"].to_numpy(dtype=float),
                    hist_df["Low"].to_numpy(dtype=float),
                    hist_df["Close"].to_numpy(dtype=float),
                    period=14,
                )
                if atr_val > 0 and math.isfinite(atr_val):
                    atr14 = float(atr_val)
            except Exception:
                pass
        risk = max(1.5 * atr14, entry_px * 0.015)
        if direction == "LONG":
            if eff_sl is None:
                eff_sl = round(max(0.05, entry_px - risk), 2)
            r_unit = max(entry_px - float(eff_sl), entry_px * 0.008)
            if eff_t1 is None:
                eff_t1 = round(entry_px + 1.5 * r_unit, 2)
            if eff_t2 is None:
                eff_t2 = round(entry_px + 2.5 * r_unit, 2)
        else:
            if eff_sl is None:
                eff_sl = round(entry_px + risk, 2)
            r_unit = max(float(eff_sl) - entry_px, entry_px * 0.008)
            if eff_t1 is None:
                eff_t1 = round(max(0.05, entry_px - 1.5 * r_unit), 2)
            if eff_t2 is None:
                eff_t2 = round(max(0.05, entry_px - 2.5 * r_unit), 2)

    if not strategy:
        strategy = SOURCE_STRATEGY_MAP.get(source, source)

    trade_id = add_paper_trade({
        "ticker": ticker.upper(),
        "source": source,
        "strategy": strategy,
        "direction": direction,
        "signal": signal,
        "timeframe": tf,
        "score": score,
        "confidence": confidence,
        "success_probability": success_probability,
        "triggered_signals": triggered_signals,
        "entry_price": entry_px,
        "quantity": qty,
        "capital_inr": cap_val,
        "current_price": entry_px,
        "stop_loss": eff_sl,
        "target_1": eff_t1,
        "target_2": eff_t2,
        "notes": notes,
    })

    return {
        "ok": True,
        "trade_id": trade_id,
        "ticker": ticker.upper(),
        "direction": direction,
        "timeframe": tf,
        "entry_price": entry_px,
        "quantity": qty,
        "capital_inr": cap_val,
        "stop_loss": eff_sl,
        "target_1": eff_t1,
        "target_2": eff_t2,
        "strategy": strategy,
    }


def close_paper_trade(trade_id: int) -> dict:
    """Close a paper trade at current market price and compute final P&L."""
    trades = list_paper_trades()
    trade = next((t for t in trades if t["id"] == trade_id), None)
    if not trade:
        return {"ok": False, "error": "Trade not found"}

    symbol = normalize_ticker(trade["ticker"])
    latest, err = _fetch_latest_close(symbol, timeframe=trade.get("timeframe") or "1d")
    if err or latest is None:
        return {"ok": False, "error": err or f"No price data for {symbol}"}
    current_price = round(latest, 2)

    entry = trade["entry_price"]
    direction = trade.get("direction", "LONG")
    multiplier = 1 if direction == "LONG" else -1
    pnl_pct = round(multiplier * (current_price - entry) / entry * 100, 2) if entry else 0

    # Update the trade with structured close fields (and preserve legacy close summary in notes)
    with get_db() as conn:
        conn.execute(
            """UPDATE paper_trades SET
                status = 'manually_closed',
                current_price = ?,
                close_price = ?,
                closed_pnl_pct = ?,
                closed_at = datetime('now'),
                notes = COALESCE(notes, '') || '\nClosed at Rs.' || ? || ' on ' || date('now') || '. P&L: ' || ? || '%',
                updated_at = datetime('now')
               WHERE id = ?""",
            (current_price, current_price, pnl_pct, current_price, pnl_pct, trade_id),
        )

    # Also refresh any pending horizon prices
    refresh_paper_trade_prices(trade_id)
    update_paper_trade_status(trade_id, "manually_closed")

    return {
        "ok": True,
        "trade_id": trade_id,
        "ticker": trade["ticker"],
        "entry_price": entry,
        "close_price": current_price,
        "pnl_pct": pnl_pct,
        "direction": direction,
    }


def _price_n_days_later(symbol: str, entry_date_str: str, n_trading_days: int) -> float | None:
    """Get the EOD close price N trading days after entry."""
    try:
        entry = datetime.strptime(entry_date_str, "%Y-%m-%d").date()
        # Move N trading days forward
        target = entry
        for _ in range(n_trading_days):
            target = next_trading_day(target)

        if target > date.today():
            return None

        hist = None
        if getattr(yf, "Ticker", None) is _ORIG_YF_TICKER:
            cached = get_history(symbol, period="6mo", interval="1d")
            if cached is not None and not cached.empty:
                for idx in reversed(cached.index):
                    idx_d = idx.date() if hasattr(idx, "date") else datetime.strptime(str(idx)[:10], "%Y-%m-%d").date()
                    if idx_d <= target and (target - idx_d).days <= 5:
                        return round(float(cached.loc[idx, "Close"]), 2)

        # Fallback to direct yfinance lookup
        start = (target - timedelta(days=3)).strftime("%Y-%m-%d")
        end = (target + timedelta(days=1)).strftime("%Y-%m-%d")
        t = yf.Ticker(symbol)
        hist = t.history(start=start, end=end)
        if hist is None or hist.empty:
            return None

        # Find the close on or before target
        for idx in reversed(hist.index):
            if idx.date() <= target:
                return round(float(hist.loc[idx, "Close"]), 2)
        return None
    except Exception:
        return None


def refresh_paper_trade_prices(trade_id: int = None) -> dict:  # type: ignore[assignment]  # TODO: fix pre-existing mypy error
    """Refresh +1d/+3d/+5d/+10d/+15d/+30d prices for active (and recently expired) paper trades."""
    all_trades = list_paper_trades()
    trades = []
    today = date.today()
    for t in all_trades:
        if trade_id is not None and t["id"] != trade_id:
            continue
        if t["status"] == "active":
            trades.append(t)
        elif t["status"] == "expired" and (t.get("price_15d") is None or t.get("price_30d") is None):
            try:
                entry_d = datetime.strptime(t["entry_date"], "%Y-%m-%d").date()
                if (today - entry_d).days <= 65:
                    trades.append(t)
            except Exception:
                pass

    # Batch-fetch live/latest closes for active trades in parallel (not one by one)
    active_trades = [t for t in all_trades if t["status"] == "active"]
    live_updates: dict[int, float] = {}
    if active_trades and getattr(yf, "Ticker", None) is _ORIG_YF_TICKER:
        try:
            active_syms = list({normalize_ticker(t["ticker"]) for t in active_trades})
            prefetched = prefetch_histories(active_syms, period="1mo", interval="1d", max_workers=6, force_refresh=False)
            for tr in active_trades:
                try:
                    sym = normalize_ticker(tr["ticker"])
                except InvalidTickerError:
                    continue
                df_p = prefetched.get(sym)
                if df_p is not None and not df_p.empty:
                    live_updates[tr["id"]] = round(float(df_p["Close"].iloc[-1]), 2)
            update_paper_trade_current_prices(live_updates)
        except Exception:
            pass

    updated_count = 0
    for trade in trades:
        try:
            symbol = normalize_ticker(trade["ticker"])
        except InvalidTickerError:
            continue  # one malformed saved ticker must not stop the other refreshes
        entry_date = trade["entry_date"]

        # Calculate days elapsed
        try:
            entry = datetime.strptime(entry_date, "%Y-%m-%d").date()
            days_since = (today - entry).days
        except Exception:
            continue

        prices = {}
        # Fetch prices for trading-day horizons that have elapsed
        for horizon_label, days in [("1d", 1), ("3d", 3), ("5d", 5), ("10d", 10), ("15d", 15), ("30d", 30)]:
            if days_since >= days:
                existing = trade.get(f"price_{horizon_label}")
                if not existing:
                    price = _price_n_days_later(symbol, entry_date, days)
                    if price:
                        prices[f"price_{horizon_label}"] = price

        if prices:
            update_paper_trade_prices(trade["id"], prices)
            updated_count += 1

        # Guard against unadjusted corporate actions / stock splits (e.g. 20:1 split)
        entry_px = float(trade.get("entry_price") or 0.0)
        cur_px = float(live_updates.get(trade["id"]) or trade.get("current_price") or 0.0)
        if trade["status"] == "active" and entry_px > 0 and cur_px > 0 and abs(cur_px - entry_px) / entry_px > 0.35:
            close_paper_trade_record(
                trade["id"],
                status="quarantined",
                close_price=cur_px,
                closed_pnl_pct=0.0,
                note=f"Quarantined: >35% price jump (₹{entry_px} → ₹{cur_px}) looks like a stock split / corporate action.",
            )
            continue

        # Auto-close active trades on Stop-Loss / Target / holding horizon (like real brackets)
        if trade["status"] == "active" and entry_px > 0 and cur_px > 0:
            sl_val = trade.get("stop_loss")
            t1_val = trade.get("target_1")
            mult = -1.0 if str(trade.get("direction") or "LONG").upper() == "SHORT" else 1.0
            realized_pct = round(mult * (cur_px - entry_px) / entry_px * 100.0, 2)
            strat_txt = str(trade.get("strategy") or "")
            if sl_val is not None and (
                (mult > 0 and cur_px <= float(sl_val)) or (mult < 0 and cur_px >= float(sl_val))
            ):
                close_paper_trade_record(
                    trade["id"],
                    status="stop_hit",
                    close_price=cur_px,
                    closed_pnl_pct=realized_pct,
                    note=f"Stop-loss hit (SL ₹{sl_val}) @ ₹{cur_px} · P&L: {realized_pct:+.2f}%",
                )
                continue
            if t1_val is not None and (
                (mult > 0 and cur_px >= float(t1_val)) or (mult < 0 and cur_px <= float(t1_val))
            ):
                close_paper_trade_record(
                    trade["id"],
                    status="target_hit",
                    close_price=cur_px,
                    closed_pnl_pct=realized_pct,
                    note=f"Target hit (T1 ₹{t1_val}) @ ₹{cur_px} · P&L: {realized_pct:+.2f}%",
                )
                continue
            # Respect "+15d" horizon on AI Simulation Desk trades (~21 calendar days)
            if "+15d" in strat_txt and days_since >= 21:
                close_paper_trade_record(
                    trade["id"],
                    status="time_exit",
                    close_price=cur_px,
                    closed_pnl_pct=realized_pct,
                    note=f"Horizon exit (+15d) @ ₹{cur_px} · P&L: {realized_pct:+.2f}%",
                )
                continue

        # Auto-expire only after 30 trading days window (~45 calendar days)
        if days_since > 45 and trade["status"] == "active":
            mult = -1.0 if str(trade.get("direction") or "LONG").upper() == "SHORT" else 1.0
            realized_pct = round(mult * (cur_px - entry_px) / entry_px * 100.0, 2) if entry_px > 0 and cur_px > 0 else 0.0
            close_paper_trade_record(
                trade["id"],
                status="time_exit",
                close_price=cur_px or entry_px,
                closed_pnl_pct=realized_pct,
                note=f"Max hold exit (>45d) @ ₹{cur_px or entry_px} · P&L: {realized_pct:+.2f}%",
            )

    # Also refresh shadow trades so they stay in sync with paper trades.
    # Best-effort, never raises.
    shadow_result = None
    try:
        from backend.shadow_trades import refresh_shadow_prices
        shadow_result = refresh_shadow_prices()
    except Exception as e:
        print(f"[Simulation] shadow refresh failed: {e}", flush=True)

    return {
        "ok": True,
        "updated": updated_count,
        "total_active": sum(1 for t in trades if t["status"] == "active"),
        "shadow": shadow_result,
    }


def _cached_price_for_trade(ticker: str, fallback: float | None) -> float | None:
    """Fast non-blocking RAM/DB lookup picking the newest cached quote across 5d/1mo/1y."""
    try:
        sym = normalize_ticker(ticker)
        best_val: float | None = None
        best_ts = ""
        for per in ("5d", "1mo", "1y"):
            df = get_cached_history_only(sym, period=per, interval="1d")
            if df is None or df.empty or "Close" not in df.columns:
                continue
            val = float(df["Close"].iloc[-1])
            if not (math.isfinite(val) and val > 0):
                continue
            ts = str(df.index[-1])
            if ts >= best_ts:
                best_ts = ts
                best_val = round(val, 2)
        if best_val is not None:
            return best_val
    except Exception:
        pass
    return round(float(fallback), 2) if fallback is not None else None


def enrich_paper_trades(trades: list[dict], *, use_cached_live: bool = True) -> list[dict]:
    """Attach mark-to-market `current_price`, `live_pnl_pct`, `live_pnl_inr`, and SL/T1 progress cleanly."""
    cached_px_map: dict[str, float | None] = {}
    out: list[dict] = []
    for raw in trades:
        tr = dict(raw)
        entry = float(tr.get("entry_price") or 0.0)
        qty = max(1, int(tr.get("quantity") or 1))
        tr["quantity"] = qty
        cap = float(tr.get("capital_inr") or (qty * entry if entry > 0 else 0.0))
        tr["capital_inr"] = round(cap, 2)
        direction = str(tr.get("direction") or "LONG").upper()
        mult = -1.0 if direction == "SHORT" else 1.0
        status = str(tr.get("status") or "active")

        if status == "active":
            cur = tr.get("current_price")
            if use_cached_live:
                tkr = str(tr.get("ticker") or "")
                if tkr not in cached_px_map:
                    cached_px_map[tkr] = _cached_price_for_trade(tkr, cur or entry)
                cur = cached_px_map[tkr] or cur or entry
            else:
                cur = cur or entry
            cur_f = round(float(cur), 2) if cur is not None else round(entry, 2)
            tr["current_price"] = cur_f
            split_suspect = entry > 0 and cur_f > 0 and abs(cur_f - entry) / entry > 0.35
            tr["split_suspect"] = split_suspect
            if split_suspect:
                tr["live_pnl_pct"] = 0.0
                tr["live_pnl_inr"] = 0.0
            else:
                pnl_pct = round(mult * (cur_f - entry) / entry * 100.0, 2) if entry > 0 else 0.0
                pnl_inr = round(mult * (cur_f - entry) * qty, 2)
                tr["live_pnl_pct"] = pnl_pct
                tr["live_pnl_inr"] = pnl_inr
        else:
            close_px = tr.get("close_price") or tr.get("price_30d") or tr.get("price_15d") or tr.get("price_10d") or tr.get("price_5d") or tr.get("price_3d") or tr.get("price_1d") or tr.get("current_price") or entry
            close_f = round(float(close_px), 2) if close_px is not None else round(entry, 2)
            tr["close_price"] = close_f
            tr["current_price"] = close_f
            c_pct = tr.get("closed_pnl_pct")
            if status == "quarantined":
                tr["split_suspect"] = True
                tr["closed_pnl_pct"] = 0.0
                tr["live_pnl_pct"] = 0.0
                tr["live_pnl_inr"] = 0.0
            else:
                if c_pct is None and entry > 0:
                    c_pct = round(mult * (close_f - entry) / entry * 100.0, 2)
                tr["closed_pnl_pct"] = c_pct
                tr["live_pnl_pct"] = c_pct
                tr["live_pnl_inr"] = round(mult * (close_f - entry) * qty, 2)
        out.append(tr)
    return out


def paper_trading_stats() -> dict:
    """Aggregate stats across all paper trades (+1d/+3d/+5d/+10d/+15d/+30d + live MTM summary)."""
    trades = enrich_paper_trades(list_paper_trades())

    def compute_stats(horizon: str):
        key = f"pnl_{horizon}_pct"
        valid = [t for t in trades if t.get(key) is not None]
        if not valid:
            return {"count": 0, "win_rate": 0, "avg_return": 0, "best": 0, "worst": 0}
        wins = sum(1 for t in valid if t[key] > 0)
        total_return = sum(t[key] for t in valid)
        return {
            "count": len(valid),
            "win_rate": round(wins / len(valid) * 100, 1),
            "avg_return": round(total_return / len(valid), 2),
            "best": round(max(t[key] for t in valid), 2),
            "worst": round(min(t[key] for t in valid), 2),
        }

    active_list = [t for t in trades if t["status"] == "active"]
    closed_list = [t for t in trades if t["status"] not in ("active", "quarantined")]
    deployed = round(sum(float(t.get("capital_inr") or 0.0) for t in active_list if not t.get("split_suspect")), 2)
    unrl_inr = round(sum(float(t.get("live_pnl_inr") or 0.0) for t in active_list if not t.get("split_suspect")), 2)
    unrl_pct = round((unrl_inr / deployed * 100.0), 2) if deployed > 0 else 0.0
    real_inr = round(sum(float(t.get("live_pnl_inr") or 0.0) for t in closed_list), 2)
    closed_wins = sum(1 for t in closed_list if float(t.get("live_pnl_pct") or 0.0) > 0.0)
    closed_wr = round((closed_wins / len(closed_list) * 100.0), 1) if closed_list else 0.0

    return {
        "total_trades": len(trades),
        "active": len(active_list),
        "expired": sum(1 for t in trades if t["status"] == "expired"),
        "live_summary": {
            "active_count": len(active_list),
            "closed_count": len(closed_list),
            "capital_deployed_inr": deployed,
            "unrealized_pnl_inr": unrl_inr,
            "unrealized_pnl_pct": unrl_pct,
            "realized_pnl_inr": real_inr,
            "net_pnl_inr": round(unrl_inr + real_inr, 2),
            "closed_win_rate": closed_wr,
        },
        "horizon_1d": compute_stats("1d"),
        "horizon_3d": compute_stats("3d"),
        "horizon_5d": compute_stats("5d"),
        "horizon_10d": compute_stats("10d"),
        "horizon_15d": compute_stats("15d"),
        "horizon_30d": compute_stats("30d"),
    }


# ============================================================
# HISTORICAL BACKTEST — run recommender on past dates
# ============================================================

BACKTEST_HORIZONS = [1, 3, 5, 10, 15, 30]


def _compute_index_signals(
    opens,
    highs,
    lows,
    closes,
    volumes,
    target_idx_pos: int,
) -> tuple[float, list[dict]] | None:
    """Compute score + triggered_signals list (matching SIGNAL_TYPE_TO_KEY) at index."""
    import numpy as np

    if target_idx_pos < 29 or target_idx_pos >= len(closes):
        return None

    c_slice = closes[: target_idx_pos + 1]
    h_slice = highs[: target_idx_pos + 1]
    l_slice = lows[: target_idx_pos + 1]
    v_slice = volumes[: target_idx_pos + 1]

    current_close = float(c_slice[-1])
    prev_close = float(c_slice[-2])
    current_open = float(opens[target_idx_pos])
    current_high = float(h_slice[-1])
    current_low = float(l_slice[-1])
    current_volume = float(v_slice[-1])

    if (
        not math.isfinite(current_close)
        or not math.isfinite(prev_close)
        or current_close <= 0
        or prev_close <= 0
    ):
        return None

    from backend.recommender import DEFAULT_WEIGHTS
    from backend.signal_primitives import (
        classify_gap,
        close_breakout_status,
        partial_day_volume_ratio,
        prior_sr_bounds,
        wilder_rsi,
    )

    vol_ratio, avg_volume, _ = partial_day_volume_ratio(v_slice, current_volume)

    score = 0.0
    triggered_signals: list[dict] = []

    # Gap (canonical Held vs Filled/Fade)
    gap_info = classify_gap(current_open, current_close, prev_close, min_gap_pct=2.0)
    if gap_info:
        w = float(DEFAULT_WEIGHTS[gap_info["weight_key"]])
        score += w
        triggered_signals.append({
            "type": gap_info["type"],
            "direction": gap_info["direction"],
            "value": gap_info["value"],
            "weight": w,
        })

    # Close-based 20-bar Breakout / Breakdown
    if len(h_slice) > 20:
        brk = close_breakout_status(current_close, h_slice, l_slice, vol_ratio, lookback=20)
        if brk:
            w = float(DEFAULT_WEIGHTS[brk["weight_key"]])
            score += w
            triggered_signals.append({
                "type": brk["type"],
                "direction": brk["direction"],
                "value": brk["value"],
                "weight": w,
            })

    if avg_volume > 0 and current_volume > 0 and vol_ratio >= 2.0:
        price_change = (current_close - prev_close) / prev_close * 100
        if price_change > 0.5 and current_close >= current_open:
            w = float(DEFAULT_WEIGHTS["volume_bullish"])
            score += w
            triggered_signals.append({
                "type": "Volume Spike (Bullish)",
                "direction": "BULLISH",
                "value": f"{vol_ratio:.1f}x",
                "weight": w,
            })
        elif price_change < -0.5 and current_close <= current_open:
            w = float(DEFAULT_WEIGHTS["volume_bearish"])
            score += w
            triggered_signals.append({
                "type": "Volume Spike (Bearish)",
                "direction": "BEARISH",
                "value": f"{vol_ratio:.1f}x",
                "weight": w,
            })

    # Support/Resistance (prior 60-day excluding current bar)
    if len(h_slice) >= 61:
        recent_high, recent_low = prior_sr_bounds(h_slice, l_slice, lookback=60)
        if 0.0 <= (current_close - recent_low) / current_close * 100 < 2.0:
            w = float(DEFAULT_WEIGHTS["near_support"])
            score += w
            triggered_signals.append({
                "type": "Near Major Support",
                "direction": "BULLISH",
                "value": "60d low zone",
                "weight": w,
            })
        elif 0.0 <= (recent_high - current_close) / current_close * 100 < 2.0:
            w = float(DEFAULT_WEIGHTS["near_resistance"])
            score += w
            triggered_signals.append({
                "type": "Near Major Resistance",
                "direction": "BEARISH",
                "value": "60d high zone",
                "weight": w,
            })

    # Wilder's smoothed RSI (14-day)
    if len(c_slice) >= 15:
        rsi = wilder_rsi(c_slice, period=14)
        if rsi is not None and rsi < 30:
            w = float(DEFAULT_WEIGHTS["rsi_oversold"])
            score += w
            triggered_signals.append({
                "type": "RSI Oversold",
                "direction": "BULLISH",
                "value": f"RSI {rsi:.0f}",
                "weight": w,
            })
        elif rsi is not None and rsi > 70:
            w = float(DEFAULT_WEIGHTS["rsi_overbought"])
            score += w
            triggered_signals.append({
                "type": "RSI Overbought",
                "direction": "BEARISH",
                "value": f"RSI {rsi:.0f}",
                "weight": w,
            })

    # Moving average trend (50/200 SMA)
    if len(c_slice) >= 200:
        sma50 = float(np.mean(c_slice[-50:]))
        sma200 = float(np.mean(c_slice[-200:]))
        if current_close > sma50 > sma200:
            score += 1.0
            triggered_signals.append({
                "type": "Strong Uptrend",
                "direction": "BULLISH",
                "value": "Above 50/200 SMA",
                "weight": 1.0,
            })
        elif current_close < sma50 < sma200:
            score -= 1.0
            triggered_signals.append({
                "type": "Strong Downtrend",
                "direction": "BEARISH",
                "value": "Below 50/200 SMA",
                "weight": -1.0,
            })

    return score, triggered_signals


def _evaluate_stock_at_index(
    ticker: str,
    opens,
    highs,
    lows,
    closes,
    volumes,
    date_strs: list[str],
    target_idx_pos: int,
    interval: str = "1d",
    sl_mode: str = "atr",
) -> dict | None:
    """Compute recommender signal at `target_idx_pos` and measure forward returns & target outcomes."""
    import numpy as np

    computed = _compute_index_signals(
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        volumes=volumes,
        target_idx_pos=target_idx_pos,
    )
    if computed is None:
        return None
    score, triggered_signals = computed
    current_close = float(closes[target_idx_pos])

    # Determine signal + direction
    if score >= 4.0:
        signal = "STRONG BUY"
        direction = 1
    elif score >= 2.0:
        signal = "BUY"
        direction = 1
    elif score <= -4.0:
        signal = "STRONG SELL"
        direction = -1
    elif score <= -2.0:
        signal = "SELL"
        direction = -1
    else:
        return None  # Neutral — skip

    # === TRADE PLAN (strictly <= target_idx_pos, zero look-ahead) ===
    is_intraday = interval in ("2h", "4h")
    if target_idx_pos >= 14:
        h_win = highs[target_idx_pos - 13 : target_idx_pos + 1]
        l_win = lows[target_idx_pos - 13 : target_idx_pos + 1]
        prev_c_win = closes[target_idx_pos - 14 : target_idx_pos]
        tr = np.maximum(
            h_win - l_win,
            np.maximum(np.abs(h_win - prev_c_win), np.abs(l_win - prev_c_win)),
        )
        atr14 = float(np.mean(tr))
        if not math.isfinite(atr14) or atr14 <= 0:
            atr14 = current_close * 0.015
    else:
        atr14 = max(current_close * 0.015, float(highs[target_idx_pos] - lows[target_idx_pos]))

    from backend.signal_primitives import prior_sr_bounds

    entry_limit = round(current_close, 2)
    swing_low_5 = float(np.min(lows[max(0, target_idx_pos - 4) : target_idx_pos + 1]))
    swing_high_5 = float(np.max(highs[max(0, target_idx_pos - 4) : target_idx_pos + 1]))
    recent_high, recent_low = prior_sr_bounds(
        highs[: target_idx_pos + 1],
        lows[: target_idx_pos + 1],
        lookback=60,
    )

    if direction == 1:
        if is_intraday:
            sl_raw = max(swing_low_5 * 0.996, entry_limit - 1.2 * atr14)
            stop_loss = round(max(entry_limit * 0.96, min(sl_raw, entry_limit * 0.992)), 2)
        else:
            sl_raw = max(recent_low * 0.99, entry_limit - 1.5 * atr14)
            stop_loss = round(min(sl_raw, entry_limit * 0.985), 2)
        risk = max(entry_limit - stop_loss, entry_limit * 0.008)
        target_1 = round(entry_limit + 1.5 * risk, 2)
        target_2 = round(entry_limit + (2.5 if is_intraday else 2.0) * risk, 2)
    else:
        if is_intraday:
            sl_raw = min(swing_high_5 * 1.004, entry_limit + 1.2 * atr14)
        else:
            sl_raw = min(swing_high_5 * 1.004, entry_limit + 1.5 * atr14)
        stop_loss = round(min(entry_limit * 1.04, max(sl_raw, entry_limit * 1.008)), 2)
        risk = max(stop_loss - entry_limit, entry_limit * 0.008)
        target_1 = round(entry_limit - 1.5 * risk, 2)
        target_2 = round(entry_limit - (2.5 if is_intraday else 2.0) * risk, 2)

    # Strictly causal Order Block detection up to target_idx_pos
    eff_sl_mode = "ob_anchored" if (sl_mode or "atr").strip().lower() == "ob_anchored" else "atr"
    sl_source = "ATR"
    ob_info = locate_actionable_order_block(
        opens=opens[: target_idx_pos + 1],
        highs=highs[: target_idx_pos + 1],
        lows=lows[: target_idx_pos + 1],
        closes=closes[: target_idx_pos + 1],
        volumes=volumes[: target_idx_pos + 1],
        direction=direction,
        timestamps=date_strs[: target_idx_pos + 1],
        atr14=atr14,
        is_intraday=is_intraday,
    )
    ob_primary = ob_info.get("primary")
    if eff_sl_mode == "ob_anchored" and ob_primary and ob_primary.get("ob_sl") is not None:
        ob_sl = float(ob_primary["ob_sl"])
        cand_risk = (current_close - ob_sl) if direction == 1 else (ob_sl - current_close)
        if 0.008 * current_close <= cand_risk <= 0.14 * current_close:
            stop_loss = round(ob_sl, 2)
            risk = cand_risk
            target_1 = round(current_close + (1.5 if direction == 1 else -1.5) * risk, 2)
            target_2 = round(current_close + (2.5 if direction == 1 else -2.5) * risk, 2)
            sl_source = "OB_0.5ATR"

    # === OUTCOME MEASUREMENT ===
    future_len = len(closes) - (target_idx_pos + 1)
    if future_len <= 0:
        return None

    returns: dict[str, float] = {}
    if is_intraday:
        # Map each unique trading date (YYYY-MM-DD) to its last intraday bar index (EOD close)
        trading_days: list[str] = []
        day_last_idx: dict[str, int] = {}
        day_pos_map: dict[str, int] = {}
        for idx_i, ds in enumerate(date_strs):
            d_str = ds[:10]
            if d_str not in day_last_idx:
                day_pos_map[d_str] = len(trading_days)
                trading_days.append(d_str)
            day_last_idx[d_str] = idx_i

        entry_day = date_strs[target_idx_pos][:10]
        entry_day_pos = day_pos_map.get(entry_day, 0)

        for days in BACKTEST_HORIZONS:
            target_day_pos = entry_day_pos + days
            if target_day_pos < len(trading_days):
                future_bar_idx = day_last_idx[trading_days[target_day_pos]]
                future_close = float(closes[future_bar_idx])
                if math.isfinite(future_close) and future_close > 0:
                    ret = direction * (future_close - current_close) / current_close * 100
                    returns[f"return_{days}d"] = round(ret, 2)

        end_day_pos = min(len(trading_days) - 1, entry_day_pos + max(BACKTEST_HORIZONS))
        end_bar_idx = day_last_idx[trading_days[end_day_pos]]
        max_walk = max(0, min(future_len, end_bar_idx - target_idx_pos))
    else:
        for days in BACKTEST_HORIZONS:
            if future_len >= days:
                future_close = float(closes[target_idx_pos + days])
                if math.isfinite(future_close) and future_close > 0:
                    ret = direction * (future_close - current_close) / current_close * 100
                    returns[f"return_{days}d"] = round(ret, 2)
        max_walk = min(future_len, max(BACKTEST_HORIZONS))

    # Bar-by-bar SL / Target 1 / Target 2 walk + full unstopped swing journey
    best_fav = 0.0
    worst_adv = 0.0
    t1_bar: int | None = None
    t2_bar: int | None = None
    sl_bar: int | None = None
    outcome_resolved = False

    full_peak_pct = 0.0
    full_peak_bar: int | None = None
    full_trough_pct = 0.0
    full_trough_bar: int | None = None
    dipped_negative = False
    recovery_bar: int | None = None

    for step in range(1, max_walk + 1):
        bh = float(highs[target_idx_pos + step])
        bl = float(lows[target_idx_pos + step])
        bc = float(closes[target_idx_pos + step])
        if not (math.isfinite(bh) and math.isfinite(bl)):
            continue
        if direction == 1:
            fav = (bh - current_close) / current_close * 100
            adv = (bl - current_close) / current_close * 100
            close_ret = (bc - current_close) / current_close * 100 if math.isfinite(bc) else fav
            hit_sl = bl <= stop_loss
            hit_t1 = bh >= target_1
            hit_t2 = bh >= target_2
        else:
            fav = (current_close - bl) / current_close * 100
            adv = (current_close - bh) / current_close * 100
            close_ret = (current_close - bc) / current_close * 100 if math.isfinite(bc) else fav
            hit_sl = bh >= stop_loss
            hit_t1 = bl <= target_1
            hit_t2 = bl <= target_2

        if fav > full_peak_pct:
            full_peak_pct = fav
            full_peak_bar = step
        if adv < full_trough_pct:
            full_trough_pct = adv
            full_trough_bar = step
        if adv < -0.25 or close_ret < 0:
            dipped_negative = True
        if dipped_negative and recovery_bar is None and close_ret >= 0.25 and (full_trough_bar is None or step > full_trough_bar):
            recovery_bar = step

        if not outcome_resolved:
            if fav > best_fav:
                best_fav = fav
            if adv < worst_adv:
                worst_adv = adv

            if hit_sl:
                sl_bar = step
                outcome_resolved = True
            else:
                if hit_t1 and t1_bar is None:
                    t1_bar = step
                if hit_t2:
                    t2_bar = step
                    outcome_resolved = True

    if t2_bar is not None:
        trade_outcome = "T2_HIT"
        bars_to_outcome = t2_bar
    elif t1_bar is not None:
        trade_outcome = "T1_HIT"
        bars_to_outcome = t1_bar
    elif sl_bar is not None:
        trade_outcome = "STOP_HIT"
        bars_to_outcome = sl_bar
    else:
        trade_outcome = "EXPIRED"
        bars_to_outcome = max_walk

    return {
        "ticker": ticker,
        "trade_date": date_strs[target_idx_pos],
        "interval": interval,
        "signal": signal,
        "score": round(score, 2),
        "entry_price": round(current_close, 2),
        "stop_loss": stop_loss,
        "target_1": target_1,
        "target_2": target_2,
        "sl_mode": eff_sl_mode,
        "sl_source": sl_source,
        "ob_bot": ob_primary["bot"] if ob_primary else None,
        "ob_top": ob_primary["top"] if ob_primary else None,
        "ob_status": ob_primary["status"] if ob_primary else None,
        "ob_quality": ob_primary["quality"] if ob_primary else None,
        "trade_outcome": trade_outcome,
        "bars_to_outcome": bars_to_outcome,
        "max_favorable_pct": round(best_fav, 2),
        "max_adverse_pct": round(worst_adv, 2),
        "peak_pct": round(full_peak_pct, 2),
        "peak_bar": full_peak_bar,
        "trough_pct": round(full_trough_pct, 2),
        "trough_bar": full_trough_bar,
        "recovery_bar": recovery_bar,
        **returns,
        "outcome_1d": ("win" if returns["return_1d"] > 0 else "loss") if "return_1d" in returns else None,
        "outcome_5d": ("win" if returns["return_5d"] > 0 else "loss") if "return_5d" in returns else None,
        "outcome_15d": ("win" if returns["return_15d"] > 0 else "loss") if "return_15d" in returns else None,
        "outcome_30d": ("win" if returns["return_30d"] > 0 else "loss") if "return_30d" in returns else None,
        "confidence": "HIGH" if abs(score) >= 4 else ("MEDIUM" if abs(score) >= 2.5 else "LOW"),
        "success_probability": min(85, int(50 + abs(score) * 4)),
        "triggered_signals": triggered_signals,
    }


def _analyze_stock_at_date(ticker: str, target_date: date, hist=None, sl_mode: str = "atr") -> dict | None:
    """Replay the recommender logic for a stock AS OF a specific past date.

    Uses historical prices up to (and including) target_date to compute signals,
    then checks actual prices AFTER target_date across 1/3/5/10/15/30 trading days.
    """
    try:
        if hist is None:
            symbol = normalize_ticker(ticker)
            if getattr(yf, "Ticker", None) is not _ORIG_YF_TICKER:
                start = (target_date - timedelta(days=260)).strftime("%Y-%m-%d")
                end = (target_date + timedelta(days=55)).strftime("%Y-%m-%d")
                hist = yf.Ticker(symbol).history(start=start, end=end)
            else:
                hist = get_history(symbol, period="2y")
        if hist is None or hist.empty or len(hist) < 50:
            return None

        target_str = target_date.strftime("%Y-%m-%d")
        date_strs = [
            idx.strftime("%Y-%m-%d") if hasattr(idx, "strftime") else str(idx)[:10]
            for idx in hist.index
        ]
        try:
            target_idx_pos = date_strs.index(target_str)
        except ValueError:
            return None

        return _evaluate_stock_at_index(
            ticker=ticker,
            opens=hist["Open"].to_numpy(dtype=float),
            highs=hist["High"].to_numpy(dtype=float),
            lows=hist["Low"].to_numpy(dtype=float),
            closes=hist["Close"].to_numpy(dtype=float),
            volumes=hist["Volume"].to_numpy(dtype=float),
            date_strs=date_strs,
            target_idx_pos=target_idx_pos,
            sl_mode=sl_mode,
        )
    except Exception:
        return None


def _classify_strategy_family(sig_type: str) -> str:
    """Map individual recommender signal labels to canonical strategy families."""
    s = (sig_type or "").lower()
    if not s:
        return "Other"
    if "breakout" in s or "breakdown" in s:
        return "Breakout"
    if "volume" in s:
        return "Volume Surge"
    if "support" in s or "resistance" in s or "rsi" in s:
        return "Support / RSI"
    if "gap" in s:
        return "Opening Gap"
    if "uptrend" in s or "downtrend" in s or "sma" in s or "trend" in s or "golden" in s or "death" in s:
        return "Trend / Golden Stack"
    if "seasonal" in s or "cyclical" in s or "fii" in s or "flow" in s:
        return "Seasonal & Flow"
    if "cas" in s or "btst" in s:
        return "CAS / BTST"
    if "dhan" in s:
        return "Dhan Catalyst"
    return sig_type


def _row_dip_pct(r: dict) -> float:
    if r.get("trough_pct") is not None:
        return float(r["trough_pct"])
    candidates = [0.0]
    if r.get("max_adverse_pct") is not None:
        candidates.append(float(r["max_adverse_pct"]))
    for d in BACKTEST_HORIZONS:
        v = r.get(f"return_{d}d")
        if v is not None:
            candidates.append(float(v))
    return min(candidates)


def _row_peak_pct(r: dict) -> float:
    if r.get("peak_pct") is not None:
        return float(r["peak_pct"])
    candidates = [0.0]
    if r.get("max_favorable_pct") is not None:
        candidates.append(float(r["max_favorable_pct"]))
    for d in BACKTEST_HORIZONS:
        v = r.get(f"return_{d}d")
        if v is not None:
            candidates.append(float(v))
    return max(candidates)


def _row_recovered_after_stop(r: dict) -> bool:
    if r.get("trade_outcome") != "STOP_HIT":
        return False
    return any(
        r.get(f"return_{d}d") is not None and float(r[f"return_{d}d"]) > 0
        for d in (10, 15, 30)
    )


def summarize_recommender_backtest_rows(rows: list[dict]) -> dict:
    """Aggregate multi-horizon, target-hit, stop-recovery, per-ticker, per-strategy, and per-date metrics."""
    import numpy as np

    iv = "1d"
    for r in rows:
        if r.get("interval") in ("2h", "4h", "1d"):
            iv = r["interval"]
            break

    horizons: dict[str, dict] = {}
    for days in BACKTEST_HORIZONS:
        key = f"return_{days}d"
        vals = [float(r[key]) for r in rows if r.get(key) is not None]
        if vals:
            wins = sum(1 for v in vals if v > 0)
            losses = len(vals) - wins
            horizons[f"{days}d"] = {
                "count": len(vals),
                "wins": wins,
                "losses": losses,
                "win_rate": round(wins / len(vals) * 100, 1),
                "avg_return": round(sum(vals) / len(vals), 2),
                "median_return": round(float(np.median(vals)), 2),
                "best": round(max(vals), 2),
                "worst": round(min(vals), 2),
            }
        else:
            horizons[f"{days}d"] = {
                "count": 0,
                "wins": 0,
                "losses": 0,
                "win_rate": 0.0,
                "avg_return": 0.0,
                "median_return": 0.0,
                "best": 0.0,
                "worst": 0.0,
            }

    plan_rows = [r for r in rows if r.get("trade_outcome")]
    t2_hits = sum(1 for r in plan_rows if r.get("trade_outcome") == "T2_HIT")
    t1_only = sum(1 for r in plan_rows if r.get("trade_outcome") == "T1_HIT")
    t1_hits = t1_only + t2_hits
    stop_hits = sum(1 for r in plan_rows if r.get("trade_outcome") == "STOP_HIT")
    expired = sum(1 for r in plan_rows if r.get("trade_outcome") == "EXPIRED")
    mfe_vals = [float(r["max_favorable_pct"]) for r in plan_rows if r.get("max_favorable_pct") is not None]
    mae_vals = [float(r["max_adverse_pct"]) for r in plan_rows if r.get("max_adverse_pct") is not None]
    bars_vals = [int(r["bars_to_outcome"]) for r in plan_rows if r.get("bars_to_outcome") is not None]
    n_plan = len(plan_rows)
    target_stats = {
        "total_with_plan": n_plan,
        "t1_hits": t1_hits,
        "t2_hits": t2_hits,
        "stop_hits": stop_hits,
        "expired": expired,
        "t1_hit_rate": round(t1_hits / n_plan * 100, 1) if n_plan else 0.0,
        "t2_hit_rate": round(t2_hits / n_plan * 100, 1) if n_plan else 0.0,
        "stop_hit_rate": round(stop_hits / n_plan * 100, 1) if n_plan else 0.0,
        "avg_mfe_pct": round(sum(mfe_vals) / len(mfe_vals), 2) if mfe_vals else 0.0,
        "avg_mae_pct": round(sum(mae_vals) / len(mae_vals), 2) if mae_vals else 0.0,
        "avg_bars_to_outcome": round(sum(bars_vals) / len(bars_vals), 1) if bars_vals else None,
    }

    # --- False-Stop Recovery & Full Swing Calibration ---
    stopped_rows = [r for r in plan_rows if r.get("trade_outcome") == "STOP_HIT"]
    stopped_total = len(stopped_rows)

    def _recovery_for(days: int) -> tuple[int, int, float]:
        key = f"return_{days}d"
        matured = [r for r in stopped_rows if r.get(key) is not None]
        rec = [r for r in matured if float(r[key]) > 0]
        return len(rec), len(matured), (round(len(rec) / len(matured) * 100, 1) if matured else 0.0)

    rec10, rec10_m, rec10_pct = _recovery_for(10)
    rec15, rec15_m, rec15_pct = _recovery_for(15)
    rec30, rec30_m, rec30_pct = _recovery_for(30)
    recovered_any = sum(1 for r in stopped_rows if _row_recovered_after_stop(r))
    strong_recovered_30d = sum(
        1 for r in stopped_rows if r.get("return_30d") is not None and float(r["return_30d"]) >= 5.0
    )
    stopped_15d_vals = [float(r["return_15d"]) for r in stopped_rows if r.get("return_15d") is not None]
    stopped_30d_vals = [float(r["return_30d"]) for r in stopped_rows if r.get("return_30d") is not None]

    sl_dist_source = stopped_rows or plan_rows
    sl_dists = []
    for r in sl_dist_source:
        ep = float(r.get("entry_price") or 0)
        sl = float(r.get("stop_loss") or 0)
        if ep > 0 and sl > 0:
            sl_dists.append(abs(ep - sl) / ep * 100.0)
    avg_tight_sl_pct = round(sum(sl_dists) / len(sl_dists), 2) if sl_dists else None

    recovered_rows = [r for r in stopped_rows if _row_recovered_after_stop(r)]
    rec_dips = [abs(_row_dip_pct(r)) for r in recovered_rows if _row_dip_pct(r) < 0]
    if not rec_dips:
        all_winner_rows = [
            r for r in rows
            if any(r.get(f"return_{d}d") is not None and float(r[f"return_{d}d"]) > 0 for d in (10, 15, 30))
        ]
        rec_dips = [abs(_row_dip_pct(r)) for r in all_winner_rows if _row_dip_pct(r) < 0]
    if rec_dips:
        recommended_sl_pct = round(min(12.0, max(2.0, float(np.percentile(rec_dips, 75)) * 1.15)), 1)
    elif avg_tight_sl_pct is not None:
        recommended_sl_pct = round(min(12.0, max(2.5, avg_tight_sl_pct * 1.6)), 1)
    else:
        recommended_sl_pct = None

    false_stop_examples: list[dict] = []
    for r in stopped_rows:
        best_late = max(
            [float(r[f"return_{d}d"]) for d in (10, 15, 30) if r.get(f"return_{d}d") is not None],
            default=-999.0,
        )
        if best_late > 0:
            false_stop_examples.append({
                "ticker": r.get("ticker"),
                "trade_date": r.get("trade_date"),
                "signal": r.get("signal"),
                "bars_to_stop": r.get("bars_to_outcome"),
                "trough_pct": round(_row_dip_pct(r), 2),
                "trough_bar": r.get("trough_bar"),
                "recovery_bar": r.get("recovery_bar"),
                "peak_pct": round(_row_peak_pct(r), 2),
                "peak_bar": r.get("peak_bar"),
                "return_10d": r.get("return_10d"),
                "return_15d": r.get("return_15d"),
                "return_30d": r.get("return_30d"),
                "_sort_ret": best_late,
            })
    false_stop_examples.sort(key=lambda x: x["_sort_ret"], reverse=True)
    for ex in false_stop_examples:
        ex.pop("_sort_ret", None)

    stop_recovery = {
        "stopped_total": stopped_total,
        "recovered_any": recovered_any,
        "recovered_10d": rec10,
        "recovered_10d_matured": rec10_m,
        "recovered_10d_pct": rec10_pct,
        "recovered_15d": rec15,
        "recovered_15d_matured": rec15_m,
        "recovered_15d_pct": rec15_pct,
        "recovered_30d": rec30,
        "recovered_30d_matured": rec30_m,
        "recovered_30d_pct": rec30_pct,
        "strong_recovered_30d": strong_recovered_30d,
        "avg_stopped_15d": round(sum(stopped_15d_vals) / len(stopped_15d_vals), 2) if stopped_15d_vals else None,
        "avg_stopped_30d": round(sum(stopped_30d_vals) / len(stopped_30d_vals), 2) if stopped_30d_vals else None,
        "avg_tight_sl_pct": avg_tight_sl_pct,
        "recommended_sl_pct": recommended_sl_pct,
        "false_stop_examples": false_stop_examples[:6],
    }

    by_signal: dict[str, dict] = {}
    for sig in ["STRONG BUY", "BUY", "SELL", "STRONG SELL"]:
        sig_rows = [r for r in rows if r.get("signal") == sig]
        if not sig_rows:
            continue
        sig_horizons: dict[str, dict] = {}
        for days in BACKTEST_HORIZONS:
            key = f"return_{days}d"
            vals = [float(r[key]) for r in sig_rows if r.get(key) is not None]
            if vals:
                w = sum(1 for v in vals if v > 0)
                sig_horizons[f"{days}d"] = {
                    "count": len(vals),
                    "win_rate": round(w / len(vals) * 100, 1),
                    "avg_return": round(sum(vals) / len(vals), 2),
                }
        h5 = sig_horizons.get("5d") or {"count": len(sig_rows), "win_rate": 0.0, "avg_return": 0.0}
        by_signal[sig] = {
            "count": len(sig_rows),
            "win_rate": h5["win_rate"],
            "avg_return": h5["avg_return"],
            "horizons": sig_horizons,
        }

    # --- Per-Ticker Optimal Hold & Swing Path ---
    by_ticker_map: dict[str, list[dict]] = {}
    for r in rows:
        tk = r.get("ticker")
        if tk:
            by_ticker_map.setdefault(tk, []).append(r)

    by_ticker: list[dict] = []
    for tk, t_rows in by_ticker_map.items():
        t_entry: dict = {
            "ticker": tk,
            "signals": len(t_rows),
            "bullish": sum(1 for r in t_rows if r.get("signal") in ("STRONG BUY", "BUY")),
            "bearish": sum(1 for r in t_rows if r.get("signal") in ("STRONG SELL", "SELL")),
            "stop_hits": sum(1 for r in t_rows if r.get("trade_outcome") == "STOP_HIT"),
            "recovered_after_stop": sum(1 for r in t_rows if _row_recovered_after_stop(r)),
        }
        best_h_score = -9999.0
        best_horizon: str | None = None
        best_win_rate: float | None = None
        best_avg_return: float | None = None

        for days in BACKTEST_HORIZONS:
            vals = [float(r[f"return_{days}d"]) for r in t_rows if r.get(f"return_{days}d") is not None]
            if vals:
                wr = round(sum(1 for v in vals if v > 0) / len(vals) * 100, 1)
                ar = round(sum(vals) / len(vals), 2)
                t_entry[f"avg_{days}d"] = ar
                t_entry[f"wr_{days}d"] = wr
                if days >= 5 or best_horizon is None:
                    sc = wr + ar * 4.0 + (2.0 if days in (10, 15, 30) else 0.0)
                    if days >= 5 and best_horizon in ("+1d", "+3d"):
                        best_h_score = -9999.0
                    if sc > best_h_score:
                        best_h_score = sc
                        best_horizon = f"+{days}d"
                        best_win_rate = wr
                        best_avg_return = ar
            else:
                t_entry[f"avg_{days}d"] = None
                t_entry[f"wr_{days}d"] = None

        dip_vals = [_row_dip_pct(r) for r in t_rows]
        peak_vals = [_row_peak_pct(r) for r in t_rows]
        dip_bars = [int(r["trough_bar"]) for r in t_rows if r.get("trough_bar") is not None]
        peak_bars = [int(r["peak_bar"]) for r in t_rows if r.get("peak_bar") is not None]
        rec_bars = [int(r["recovery_bar"]) for r in t_rows if r.get("recovery_bar") is not None]

        reason_counts: dict[str, int] = {}
        for r in t_rows:
            for sig_item in (r.get("triggered_signals") or []):
                if isinstance(sig_item, dict) and sig_item.get("type"):
                    lbl = str(sig_item["type"])
                    reason_counts[lbl] = reason_counts.get(lbl, 0) + 1
        top_reasons = [
            k for k, _ in sorted(reason_counts.items(), key=lambda kv: kv[1], reverse=True)[:3]
        ]

        abs_dips = [abs(x) for x in dip_vals if x < 0]
        t_sl_pct = round(min(12.0, max(2.0, float(np.percentile(abs_dips, 75)) * 1.15)), 1) if abs_dips else 2.5

        t_entry.update({
            "best_horizon": best_horizon,
            "best_win_rate": best_win_rate,
            "best_avg_return": best_avg_return,
            "avg_dip_pct": round(sum(dip_vals) / len(dip_vals), 2) if dip_vals else None,
            "avg_dip_bar": round(sum(dip_bars) / len(dip_bars), 1) if dip_bars else None,
            "avg_peak_pct": round(sum(peak_vals) / len(peak_vals), 2) if peak_vals else None,
            "avg_peak_bar": round(sum(peak_bars) / len(peak_bars), 1) if peak_bars else None,
            "avg_recovery_bar": round(sum(rec_bars) / len(rec_bars), 1) if rec_bars else None,
            "suggested_sl_pct": t_sl_pct,
            "top_reasons": top_reasons,
        })
        by_ticker.append(t_entry)

    by_ticker.sort(
        key=lambda x: (
            (x["best_win_rate"] or 0.0) + (x["best_avg_return"] or 0.0) * 3.0,
            x["signals"],
        ),
        reverse=True,
    )

    # --- Per-Strategy Family Attribution ("Why It Behaved") ---
    by_strategy_map: dict[str, list[dict]] = {}
    for r in rows:
        families_in_row: set[str] = set()
        for sig_item in (r.get("triggered_signals") or []):
            if isinstance(sig_item, dict) and sig_item.get("type"):
                families_in_row.add(_classify_strategy_family(str(sig_item["type"])))
        for fam in families_in_row:
            by_strategy_map.setdefault(fam, []).append(r)

    by_strategy: list[dict] = []
    for fam, f_rows in by_strategy_map.items():
        f_stops = sum(1 for r in f_rows if r.get("trade_outcome") == "STOP_HIT")
        f_rec = sum(1 for r in f_rows if _row_recovered_after_stop(r))
        f_plan = sum(1 for r in f_rows if r.get("trade_outcome"))
        s_entry: dict = {
            "strategy": fam,
            "signals": len(f_rows),
            "bullish": sum(1 for r in f_rows if r.get("signal") in ("STRONG BUY", "BUY")),
            "bearish": sum(1 for r in f_rows if r.get("signal") in ("STRONG SELL", "SELL")),
            "stop_hits": f_stops,
            "stop_hit_rate": round(f_stops / f_plan * 100, 1) if f_plan else 0.0,
            "recovered_after_stop": f_rec,
            "stop_recovery_rate": round(f_rec / f_stops * 100, 1) if f_stops else 0.0,
            "avg_dip_pct": round(sum(_row_dip_pct(r) for r in f_rows) / len(f_rows), 2) if f_rows else None,
            "avg_peak_pct": round(sum(_row_peak_pct(r) for r in f_rows) / len(f_rows), 2) if f_rows else None,
        }
        for days in (5, 10, 15, 30):
            vals = [float(r[f"return_{days}d"]) for r in f_rows if r.get(f"return_{days}d") is not None]
            if vals:
                s_entry[f"count_{days}d"] = len(vals)
                s_entry[f"win_rate_{days}d"] = round(sum(1 for v in vals if v > 0) / len(vals) * 100, 1)
                s_entry[f"avg_return_{days}d"] = round(sum(vals) / len(vals), 2)
            else:
                s_entry[f"count_{days}d"] = 0
                s_entry[f"win_rate_{days}d"] = None
                s_entry[f"avg_return_{days}d"] = None
        by_strategy.append(s_entry)

    by_strategy.sort(
        key=lambda x: (
            x.get("win_rate_15d") if x.get("win_rate_15d") is not None else (x.get("win_rate_5d") or 0.0),
            x.get("avg_return_15d") if x.get("avg_return_15d") is not None else (x.get("avg_return_5d") or 0.0),
            x["signals"],
        ),
        reverse=True,
    )

    # Group by signal date/bar so user can drill into any historical bar
    by_date_map: dict[str, list[dict]] = {}
    for r in rows:
        td = r.get("trade_date")
        if td:
            by_date_map.setdefault(td, []).append(r)

    by_date: list[dict] = []
    for td in sorted(by_date_map.keys()):
        d_rows = by_date_map[td]
        entry: dict = {
            "trade_date": td,
            "signals": len(d_rows),
            "bullish": sum(1 for r in d_rows if r.get("signal") in ("STRONG BUY", "BUY")),
            "bearish": sum(1 for r in d_rows if r.get("signal") in ("STRONG SELL", "SELL")),
        }
        for days in [5, 10, 15, 30]:
            vals = [float(r[f"return_{days}d"]) for r in d_rows if r.get(f"return_{days}d") is not None]
            if vals:
                w = sum(1 for v in vals if v > 0)
                entry[f"count_{days}d"] = len(vals)
                entry[f"wins_{days}d"] = w
                entry[f"win_rate_{days}d"] = round(w / len(vals) * 100, 1)
                entry[f"avg_return_{days}d"] = round(sum(vals) / len(vals), 2)
            else:
                entry[f"count_{days}d"] = 0
                entry[f"wins_{days}d"] = 0
                entry[f"win_rate_{days}d"] = None
                entry[f"avg_return_{days}d"] = None
        by_date.append(entry)

    h5 = horizons["5d"]
    h15 = horizons["15d"]
    h30 = horizons["30d"]
    sl_mode_detected = "ob_anchored" if any((r.get("sl_mode") or "").lower() == "ob_anchored" for r in rows) else "atr"
    ob_matched_rows = [r for r in rows if r.get("ob_bot") is not None and r.get("ob_top") is not None]
    ob_used_count = sum(1 for r in rows if r.get("sl_source") == "OB_0.5ATR")
    in_zone_rows = [r for r in rows if r.get("ob_status") == "IN_ZONE"]
    in_zone_15d = [float(r["return_15d"]) for r in in_zone_rows if r.get("return_15d") is not None]
    in_zone_plan = [r for r in in_zone_rows if r.get("trade_outcome")]
    in_zone_stops = sum(1 for r in in_zone_plan if r.get("trade_outcome") == "STOP_HIT")
    ob_stats = {
        "ob_matched": len(ob_matched_rows),
        "ob_used_count": ob_used_count,
        "in_zone_count": len(in_zone_rows),
        "in_zone_win_15d": round(sum(1 for v in in_zone_15d if v > 0) / len(in_zone_15d) * 100, 1) if in_zone_15d else None,
        "in_zone_stop_hit_rate": round(in_zone_stops / len(in_zone_plan) * 100, 1) if in_zone_plan else None,
    }
    return {
        "interval": iv,
        "sl_mode": sl_mode_detected,
        "ob_stats": ob_stats,
        "total_signals": len(rows),
        "wins_5d": h5["wins"],
        "losses_5d": h5["losses"],
        "win_rate_5d": h5["win_rate"],
        "avg_return_5d": h5["avg_return"],
        "wins_15d": h15["wins"],
        "losses_15d": h15["losses"],
        "win_rate_15d": h15["win_rate"],
        "avg_return_15d": h15["avg_return"],
        "wins_30d": h30["wins"],
        "losses_30d": h30["losses"],
        "win_rate_30d": h30["win_rate"],
        "avg_return_30d": h30["avg_return"],
        "target_stats": target_stats,
        "stop_recovery": stop_recovery,
        "horizons": horizons,
        "by_signal": by_signal,
        "by_ticker": by_ticker,
        "by_strategy": by_strategy,
        "by_date": by_date,
    }


def _select_sample_dates(available_dates: list[date], start: date, end: date, interval_days: int) -> list[date]:
    """Sample actual market trading dates between `start` and `end` spaced by `interval_days`."""
    in_range = sorted(d for d in available_dates if start <= d <= end)
    if not in_range:
        return []
    if interval_days <= 1:
        return in_range

    sampled: list[date] = []
    next_target = in_range[0]
    for d in in_range:
        if d >= next_target:
            sampled.append(d)
            next_target = d + timedelta(days=interval_days)
    return sampled


def run_recommender_backtest(
    universe: str = "nifty50",
    start_date: str | None = None,
    end_date: str | None = None,
    interval_days: int = 5,
    interval: str = "1d",
    sl_mode: str = "atr",
    _hist_map_override: dict | None = None,
) -> dict:
    """Run the recommendation engine on historical bars (1d, 2h, or 4h) and measure forward outcomes.

    FREE — no AI API cost, pure price math using cached DhanHQ/yfinance OHLCV.
    For 2h/4h bars, only closed candles are evaluated (forming candle is stripped) and
    `interval_days` controls bar sampling cadence (every N closed bars).
    `sl_mode`: `'atr'` (default) or `'ob_anchored'` (Order Block far edge ± 0.5×ATR).
    """
    from backend.universe_store import resolve_universe_tickers

    iv = (interval or "1d").strip().lower()
    if iv not in ("1d", "2h", "4h"):
        raise ValueError("interval must be '1d', '2h', or '4h'")
    sl_m = (sl_mode or "atr").strip().lower()
    if sl_m not in ("atr", "ob_anchored"):
        raise ValueError("sl_mode must be 'atr' or 'ob_anchored'")
    is_intraday = iv in ("2h", "4h")

    stocks = resolve_universe_tickers(universe, base_universes=UNIVERSES, default_key="nifty50")
    run_id = str(uuid.uuid4())[:8]

    if not end_date:
        end = date.today()
    else:
        end = datetime.strptime(end_date, "%Y-%m-%d").date()
    if not start_date:
        start = end - timedelta(days=90 if is_intraday else 365)
    else:
        start = datetime.strptime(start_date, "%Y-%m-%d").date()
    if end < start:
        raise ValueError("end_date must be on or after start_date")

    interval_days = max(1, min(int(interval_days), 90))
    if is_intraday:
        span_from_today = max(0, (date.today() - start).days) + 45
        cache_period = "6mo" if span_from_today <= 120 else "1y"
    else:
        span_from_today = max(0, (date.today() - start).days) + 220
        cache_period = "2y" if span_from_today <= 700 else "5y"

    sym_by_ticker = {t: normalize_ticker(t) for t in stocks}
    hist_map: dict = {}
    if _hist_map_override is not None:
        hist_map = _hist_map_override
        if not any(s in hist_map for s in sym_by_ticker.values()):
            sym_by_ticker = {
                s.replace(".NS", "").replace(".BO", "").upper(): s
                for s in hist_map.keys()
            }
    elif getattr(yf, "Ticker", None) is _ORIG_YF_TICKER:
        hist_map = prefetch_histories(
            list(sym_by_ticker.values()),
            period=cache_period,
            interval=iv,
            max_workers=8,
            force_refresh=False,
        )
        # Heal any older cached 2y/5y daily entries that were truncated at 320 bars
        if not is_intraday:
            stale_truncated = [
                sym for sym, df in hist_map.items()
                if df is not None and len(df) <= 325 and cache_period in ("2y", "5y")
            ]
            if stale_truncated:
                refreshed = prefetch_histories(
                    stale_truncated,
                    period=cache_period,
                    interval="1d",
                    max_workers=4,
                    force_refresh=True,
                )
                hist_map.update(refreshed)

    all_results: list[dict] = []
    sampled_labels: list[str] = []

    if is_intraday:
        # Strip any forming live bar so backtests evaluate strictly closed 2h/4h bars
        closed_hist_map: dict = {}
        available_ts_set: set[str] = set()
        start_str = start.strftime("%Y-%m-%d")
        end_str = end.strftime("%Y-%m-%d")
        for sym, df in hist_map.items():
            if df is None or df.empty:
                continue
            if is_bar_forming(df.index[-1], iv) and len(df) > 1:
                df = df.iloc[:-1]
            if len(df) < 50:
                continue
            closed_hist_map[sym] = df
            for idx in df.index:
                ts = idx.strftime("%Y-%m-%d %H:%M") if hasattr(idx, "strftime") else str(idx)[:16]
                if start_str <= ts[:10] <= end_str:
                    available_ts_set.add(ts)

        sorted_ts = sorted(available_ts_set)
        sampled_labels = sorted_ts[::interval_days] if interval_days > 1 else sorted_ts
        target_ts_set = set(sampled_labels)

        for ticker, sym in sym_by_ticker.items():
            df = closed_hist_map.get(sym)
            if df is None or df.empty or len(df) < 50:
                continue
            date_strs = [
                idx.strftime("%Y-%m-%d %H:%M") if hasattr(idx, "strftime") else str(idx)[:16]
                for idx in df.index
            ]
            opens = df["Open"].to_numpy(dtype=float)
            highs = df["High"].to_numpy(dtype=float)
            lows = df["Low"].to_numpy(dtype=float)
            closes = df["Close"].to_numpy(dtype=float)
            volumes = df["Volume"].to_numpy(dtype=float)

            for pos, ds in enumerate(date_strs):
                if ds not in target_ts_set:
                    continue
                res = _evaluate_stock_at_index(
                    ticker=ticker,
                    opens=opens,
                    highs=highs,
                    lows=lows,
                    closes=closes,
                    volumes=volumes,
                    date_strs=date_strs,
                    target_idx_pos=pos,
                    interval=iv,
                    sl_mode=sl_m,
                )
                if res:
                    res["run_id"] = run_id
                    all_results.append(res)
    else:
        # Discover real market trading dates in the loaded frames so Jan 1 / NSE holidays never misalign
        available_date_set: set[date] = set()
        for df in hist_map.values():
            if df is not None and not df.empty:
                for idx in df.index:
                    available_date_set.add(idx.date() if hasattr(idx, "date") else datetime.strptime(str(idx)[:10], "%Y-%m-%d").date())

        if available_date_set:
            dates = _select_sample_dates(sorted(available_date_set), start, end, interval_days)
        else:
            dates = []
            current = start
            while current <= end:
                if is_trading_day(current):
                    dates.append(current)
                    current += timedelta(days=interval_days)
                else:
                    current += timedelta(days=1)

        sampled_labels = [d.strftime("%Y-%m-%d") for d in dates]
        target_date_strs = set(sampled_labels)

        if hist_map:
            for ticker, sym in sym_by_ticker.items():
                df = hist_map.get(sym)
                if df is None or df.empty or len(df) < 50:
                    continue
                date_strs = [
                    idx.strftime("%Y-%m-%d") if hasattr(idx, "strftime") else str(idx)[:10]
                    for idx in df.index
                ]
                opens = df["Open"].to_numpy(dtype=float)
                highs = df["High"].to_numpy(dtype=float)
                lows = df["Low"].to_numpy(dtype=float)
                closes = df["Close"].to_numpy(dtype=float)
                volumes = df["Volume"].to_numpy(dtype=float)

                for pos, ds in enumerate(date_strs):
                    if ds not in target_date_strs:
                        continue
                    res = _evaluate_stock_at_index(
                        ticker=ticker,
                        opens=opens,
                        highs=highs,
                        lows=lows,
                        closes=closes,
                        volumes=volumes,
                        date_strs=date_strs,
                        target_idx_pos=pos,
                        interval="1d",
                        sl_mode=sl_m,
                    )
                    if res:
                        res["run_id"] = run_id
                        all_results.append(res)
        else:
            for d in dates:
                with ThreadPoolExecutor(max_workers=10) as executor:
                    futures = [executor.submit(_analyze_stock_at_date, ticker, d, None, sl_m) for ticker in stocks]
                    for f in as_completed(futures):
                        result = f.result()
                        if result:
                            result["run_id"] = run_id
                            result["trade_date"] = d.strftime("%Y-%m-%d")
                            all_results.append(result)

    # Tag regime_at_entry once per unique calendar date (best-effort, fast from Nifty cache)
    if all_results:
        regime_cache: dict[str, str | None] = {}
        try:
            from backend.market_regime import classify_regime_for_date
            for day_key in {str(r.get("trade_date") or "")[:10] for r in all_results if r.get("trade_date")}:
                if len(day_key) != 10:
                    continue
                try:
                    reg = classify_regime_for_date(datetime.strptime(day_key, "%Y-%m-%d").date()).get("regime")
                    regime_cache[day_key] = reg if reg and reg != "UNKNOWN" else None
                except Exception:
                    regime_cache[day_key] = None
        except Exception:
            pass
        for r in all_results:
            if not r.get("regime_at_entry"):
                r["regime_at_entry"] = regime_cache.get(str(r.get("trade_date") or "")[:10])

    all_results.sort(key=lambda r: (r.get("trade_date", ""), -(abs(float(r.get("score") or 0))), r.get("ticker", "")))
    if all_results:
        save_recommender_backtest_rows(all_results)

    summary = summarize_recommender_backtest_rows(all_results)
    summary["interval"] = iv
    summary["sl_mode"] = sl_m
    return {
        "run_id": run_id,
        "universe": universe,
        "interval": iv,
        "sl_mode": sl_m,
        "start_date": start.strftime("%Y-%m-%d"),
        "end_date": end.strftime("%Y-%m-%d"),
        "interval_days": interval_days,
        "dates_tested": len(sampled_labels),
        "dates": sampled_labels,
        **summary,
        "rows": all_results,
    }


def compare_ob_vs_atr_backtest(
    universe: str = "nifty50",
    start_date: str | None = None,
    end_date: str | None = None,
    interval_days: int = 5,
    interval: str = "1d",
    _hist_map_override: dict | None = None,
) -> dict:
    """Run paired A/B backtest comparing Current ATR SL vs OB Far-Edge 0.5xATR SL on identical bars."""
    from backend.universe_store import resolve_universe_tickers

    iv = (interval or "1d").strip().lower()
    if iv not in ("1d", "2h", "4h"):
        raise ValueError("interval must be '1d', '2h', or '4h'")
    is_intraday = iv in ("2h", "4h")

    end = date.today() if not end_date else datetime.strptime(end_date, "%Y-%m-%d").date()
    start = (end - timedelta(days=90 if is_intraday else 365)) if not start_date else datetime.strptime(start_date, "%Y-%m-%d").date()
    if end < start:
        raise ValueError("end_date must be on or after start_date")

    hist_map = _hist_map_override
    if hist_map is None and getattr(yf, "Ticker", None) is _ORIG_YF_TICKER:
        stocks = resolve_universe_tickers(universe, base_universes=UNIVERSES, default_key="nifty50")
        syms = [normalize_ticker(t) for t in stocks]
        if is_intraday:
            span = max(0, (date.today() - start).days) + 45
            cache_period = "6mo" if span <= 120 else "1y"
        else:
            span = max(0, (date.today() - start).days) + 220
            cache_period = "2y" if span <= 700 else "5y"
        hist_map = prefetch_histories(syms, period=cache_period, interval=iv, max_workers=8, force_refresh=False)

    atr_res = run_recommender_backtest(
        universe=universe,
        start_date=start.strftime("%Y-%m-%d"),
        end_date=end.strftime("%Y-%m-%d"),
        interval_days=interval_days,
        interval=iv,
        sl_mode="atr",
        _hist_map_override=hist_map,
    )
    ob_res = run_recommender_backtest(
        universe=universe,
        start_date=start.strftime("%Y-%m-%d"),
        end_date=end.strftime("%Y-%m-%d"),
        interval_days=interval_days,
        interval=iv,
        sl_mode="ob_anchored",
        _hist_map_override=hist_map,
    )

    def _compact(res: dict) -> dict:
        return {
            "run_id": res.get("run_id"),
            "sl_mode": res.get("sl_mode"),
            "total_signals": res.get("total_signals", 0),
            "dates_tested": res.get("dates_tested", 0),
            "start_date": res.get("start_date"),
            "end_date": res.get("end_date"),
            "target_stats": res.get("target_stats") or {},
            "stop_recovery": res.get("stop_recovery") or {},
            "ob_stats": res.get("ob_stats") or {},
            "horizons": res.get("horizons") or {},
            "win_rate_5d": res.get("win_rate_5d", 0.0),
            "win_rate_15d": res.get("win_rate_15d", 0.0),
            "win_rate_30d": res.get("win_rate_30d", 0.0),
            "avg_return_5d": res.get("avg_return_5d", 0.0),
            "avg_return_15d": res.get("avg_return_15d", 0.0),
            "avg_return_30d": res.get("avg_return_30d", 0.0),
        }

    a_t = atr_res.get("target_stats") or {}
    o_t = ob_res.get("target_stats") or {}
    a_sr = atr_res.get("stop_recovery") or {}
    o_sr = ob_res.get("stop_recovery") or {}
    o_ob = ob_res.get("ob_stats") or {}

    stop_hit_diff = round(float(o_t.get("stop_hit_rate", 0.0)) - float(a_t.get("stop_hit_rate", 0.0)), 1)
    rec30_diff = round(float(o_sr.get("recovered_30d_pct", 0.0)) - float(a_sr.get("recovered_30d_pct", 0.0)), 1)
    t1_diff = round(float(o_t.get("t1_hit_rate", 0.0)) - float(a_t.get("t1_hit_rate", 0.0)), 1)
    ret15_diff = round(float(ob_res.get("avg_return_15d", 0.0)) - float(atr_res.get("avg_return_15d", 0.0)), 2)
    ret30_diff = round(float(ob_res.get("avg_return_30d", 0.0)) - float(atr_res.get("avg_return_30d", 0.0)), 2)
    ob_used = int(o_ob.get("ob_used_count", 0) or 0)

    if ob_used == 0:
        verdict = "No actionable OB zones overlapped signals in this window — SL fell back to ATR."
    elif stop_hit_diff < -0.5 and t1_diff >= -1.0:
        verdict = f"OB Far-Edge 0.5×ATR SL cut false stop-outs by {abs(stop_hit_diff):.1f}% ({ob_used} OB-anchored setups) with T1 hit {t1_diff:+.1f}%."
    elif stop_hit_diff < 0:
        verdict = f"OB SL reduced stop-outs by {abs(stop_hit_diff):.1f}% across {ob_used} OB setups (T1 Δ {t1_diff:+.1f}%, Rec +30d Δ {rec30_diff:+.1f}%)."
    else:
        verdict = f"ATR SL held tighter or fewer stops in this sample (OB Stop Δ {stop_hit_diff:+.1f}%, T1 Δ {t1_diff:+.1f}% across {ob_used} OB setups)."

    return {
        "universe": universe,
        "interval": iv,
        "atr": _compact(atr_res),
        "ob_anchored": _compact(ob_res),
        "delta": {
            "stop_hit_rate_diff": stop_hit_diff,
            "recovered_30d_pct_diff": rec30_diff,
            "t1_hit_rate_diff": t1_diff,
            "avg_return_15d_diff": ret15_diff,
            "avg_return_30d_diff": ret30_diff,
            "ob_used_count": ob_used,
            "verdict": verdict,
        },
    }


def backfill_backtest_metadata(run_id: str | None = None) -> dict:
    """Populate triggered_signals and regime_at_entry on existing recommender_backtests rows."""
    import json as _json
    from backend.db import _migrate_recommender_backtests_columns

    _migrate_recommender_backtests_columns()
    with get_db() as conn:
        if run_id:
            rows = conn.execute(
                """SELECT id, run_id, trade_date, ticker, triggered_signals, regime_at_entry,
                          COALESCE(interval, '1d') as interval
                   FROM recommender_backtests
                   WHERE run_id = ? AND (triggered_signals IS NULL OR regime_at_entry IS NULL)""",
                (run_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT id, run_id, trade_date, ticker, triggered_signals, regime_at_entry,
                          COALESCE(interval, '1d') as interval
                   FROM recommender_backtests
                   WHERE triggered_signals IS NULL OR regime_at_entry IS NULL"""
            ).fetchall()

    if not rows:
        return {"ok": True, "scanned": 0, "signals_updated": 0, "regimes_updated": 0}

    # 1) Backfill triggered_signals grouped by (interval, ticker) using cached histories
    missing_sig_rows = [dict(r) for r in rows if not r["triggered_signals"]]
    sig_updates: list[tuple[str, int]] = []
    if missing_sig_rows:
        by_iv_ticker: dict[str, dict[str, list[dict]]] = {}
        for r in missing_sig_rows:
            if r.get("ticker") and r.get("trade_date"):
                iv = r.get("interval") if r.get("interval") in ("1d", "2h", "4h") else "1d"
                by_iv_ticker.setdefault(iv, {}).setdefault(r["ticker"], []).append(r)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error

        for iv, by_ticker in by_iv_ticker.items():
            sym_by_ticker = {}
            for t in by_ticker:
                try:
                    sym_by_ticker[t] = normalize_ticker(t)
                except InvalidTickerError:
                    pass

            hist_map = prefetch_histories(
                list(sym_by_ticker.values()),
                period="1y" if iv in ("2h", "4h") else "2y",
                interval=iv,
                ttl_seconds=30 * 86400,
                max_workers=6,
                force_refresh=False,
            ) if getattr(yf, "Ticker", None) is _ORIG_YF_TICKER else {}

            fmt = "%Y-%m-%d %H:%M" if iv in ("2h", "4h") else "%Y-%m-%d"
            for ticker, t_rows in by_ticker.items():
                sym = sym_by_ticker.get(ticker)
                if not sym:
                    continue
                df = hist_map.get(sym)
                if df is None or df.empty or len(df) < 50:
                    continue
                date_strs = [
                    idx.strftime(fmt) if hasattr(idx, "strftime") else str(idx)[: (16 if iv in ("2h", "4h") else 10)]
                    for idx in df.index
                ]
                date_pos = {ds: idx for idx, ds in enumerate(date_strs)}
                opens = df["Open"].to_numpy(dtype=float)
                highs = df["High"].to_numpy(dtype=float)
                lows = df["Low"].to_numpy(dtype=float)
                closes = df["Close"].to_numpy(dtype=float)
                volumes = df["Volume"].to_numpy(dtype=float)

                for r in t_rows:
                    pos = date_pos.get(r["trade_date"])
                    if pos is None:
                        continue
                    computed = _compute_index_signals(
                        opens=opens,
                        highs=highs,
                        lows=lows,
                        closes=closes,
                        volumes=volumes,
                        target_idx_pos=pos,
                    )
                    if computed is not None:
                        _, sigs = computed
                        sig_updates.append((_json.dumps(sigs), int(r["id"])))

    # 2) Backfill regime_at_entry grouped by unique calendar date
    missing_reg_rows = [dict(r) for r in rows if not r["regime_at_entry"]]
    reg_updates: list[tuple[str, int]] = []
    if missing_reg_rows:
        try:
            from backend.market_regime import classify_regime_for_date
            dates_map: dict[str, list[int]] = {}
            for r in missing_reg_rows:
                if r.get("trade_date"):
                    dates_map.setdefault(str(r["trade_date"])[:10], []).append(int(r["id"]))
            for day_key, ids in dates_map.items():
                if len(day_key) != 10:
                    continue
                try:
                    reg = classify_regime_for_date(datetime.strptime(day_key, "%Y-%m-%d").date()).get("regime")
                    if reg and reg != "UNKNOWN":
                        for row_id in ids:
                            reg_updates.append((reg, row_id))
                except Exception:
                    pass
        except Exception:
            pass

    if sig_updates or reg_updates:
        with get_db() as conn:
            if sig_updates:
                conn.executemany("UPDATE recommender_backtests SET triggered_signals = ? WHERE id = ?", sig_updates)
            if reg_updates:
                conn.executemany("UPDATE recommender_backtests SET regime_at_entry = ? WHERE id = ?", reg_updates)

    return {
        "ok": True,
        "scanned": len(rows),
        "signals_updated": len(sig_updates),
        "regimes_updated": len(reg_updates),
    }


# ============================================================
# SIMULATION DECISION SUMMARY & AI TRADE ADVISOR
# ============================================================

def _extract_compact_picks(rec_payload: dict | None, limit: int = 8) -> list[dict]:
    """Pull compact top BUY/SELL candidates (with Dhan intel if enriched) from recommend()."""
    if not isinstance(rec_payload, dict):
        return []
    combined: list[dict] = []
    for bucket in ("strong_buys", "buys", "strong_sells", "sells"):
        items = rec_payload.get(bucket) or []
        if isinstance(items, list):
            combined.extend(items)
    combined.sort(key=lambda x: abs(float(x.get("score") or 0)), reverse=True)
    out: list[dict] = []
    seen: set[str] = set()
    for item in combined:
        ticker = str(item.get("ticker") or "").upper()
        if not ticker or ticker in seen:
            continue
        seen.add(ticker)
        price = item.get("last_price") or item.get("entry_price") or item.get("close") or 0
        pick: dict = {
            "ticker": ticker,
            "signal": item.get("signal") or item.get("recommendation") or "BUY",
            "score": round(float(item.get("score") or 0), 2),
            "confidence": item.get("confidence") or "MEDIUM",
            "success_probability": item.get("success_probability"),
            "entry_price": round(float(price), 2) if price else 0.0,
            "signals": [
                s.get("type") for s in (item.get("signals") or []) if isinstance(s, dict) and s.get("type")
            ][:4],
        }
        di = item.get("dhan_intel")
        if isinstance(di, dict):
            compact_di = {
                k: di.get(k)
                for k in (
                    "news_sentiment",
                    "latest_headline",
                    "mover_tags",
                    "tech_consensus",
                    "fundamental_quality",
                    "btst_signal",
                    "pivot_s1",
                    "pivot_r1",
                )
                if di.get(k) not in (None, [], "")
            }
            if compact_di:
                pick["dhan_intel"] = compact_di
        ob = item.get("order_block")
        if isinstance(ob, dict):
            pick["order_block"] = {
                k: ob.get(k) for k in ("side", "bot", "top", "status", "quality", "ob_sl") if ob.get(k) is not None
            }
        fc = item.get("flow_confluence")
        if isinstance(fc, dict):
            pick["flow_confluence"] = {
                k: fc.get(k) for k in ("label", "side", "agree", "total_checks", "strength_score", "book_imbalance_pct") if fc.get(k) is not None
            }
        out.append(pick)
        if len(out) >= limit:
            break
    return out


def build_simulation_decision_summary(
    universe: str = "nifty50",
    backtest_run_id: str | None = None,
    include_live_picks: bool = False,
) -> dict:
    """Compute a zero-AI-cost quantitative decision summary across all simulation engines."""
    from backend.db import get_recommender_backtest, list_recommender_backtest_runs
    from backend.forward_tester import get_forward_test_status

    paper_stats = paper_trading_stats()
    paper_trades = list_paper_trades()

    # Select latest or requested backtest run
    runs = list_recommender_backtest_runs()
    chosen_run_id = backtest_run_id or (runs[0]["run_id"] if runs else None)
    bt_rows = get_recommender_backtest(chosen_run_id) if chosen_run_id else []
    bt_summary = summarize_recommender_backtest_rows(bt_rows) if bt_rows else None
    bt_dates = sorted({r["trade_date"] for r in bt_rows if r.get("trade_date")}) if bt_rows else []

    forward_status = get_forward_test_status(limit=50)

    # Best backtest horizon (prefer >= 3 matured signals, highest win_rate + avg_return*4)
    best_horizon: dict | None = None
    if bt_summary and isinstance(bt_summary.get("horizons"), dict):
        candidates_h: list[dict] = []
        for hk, hv in bt_summary["horizons"].items():
            cnt = int(hv.get("count") or 0)
            if cnt <= 0:
                continue
            wr = float(hv.get("win_rate") or 0.0)
            ar = float(hv.get("avg_return") or 0.0)
            score = wr + ar * 4.0 + (4.0 if cnt >= 10 else 0.0)
            candidates_h.append({"horizon": hk, **hv, "rank_score": round(score, 2)})
        if candidates_h:
            candidates_h.sort(key=lambda x: x["rank_score"], reverse=True)
            best_horizon = candidates_h[0]

    # Rank signal classes from backtest (using best horizon or 15d/5d fallback)
    best_signals: list[str] = []
    avoid_signals: list[str] = []
    signal_ranking: list[dict] = []
    eval_hk = best_horizon["horizon"] if best_horizon else "5d"
    if bt_summary and isinstance(bt_summary.get("by_signal"), dict):
        for sig, sdata in bt_summary["by_signal"].items():
            hz = (sdata.get("horizons") or {}).get(eval_hk) or {
                "count": sdata.get("count", 0),
                "win_rate": sdata.get("win_rate", 0.0),
                "avg_return": sdata.get("avg_return", 0.0),
            }
            wr = float(hz.get("win_rate") or 0.0)
            ar = float(hz.get("avg_return") or 0.0)
            cnt = int(hz.get("count") or 0)
            signal_ranking.append({
                "signal": sig,
                "horizon": eval_hk,
                "count": cnt,
                "win_rate": wr,
                "avg_return": ar,
            })
            if cnt >= 2 and wr >= 55.0 and ar > 0:
                best_signals.append(sig)
            elif cnt >= 2 and (wr < 45.0 or ar < -0.25):
                avoid_signals.append(sig)
        signal_ranking.sort(key=lambda x: (x["win_rate"] + x["avg_return"] * 5.0), reverse=True)

    # Best live forward strategy
    fwd_scorecard = forward_status.get("scorecard") or {}
    best_forward_strategy: dict | None = None
    fwd_list = []
    for sk, sv in fwd_scorecard.items():
        closed = int(sv.get("closed_trades") or 0)
        if closed > 0:
            fwd_list.append(sv)
            if sv.get("win_rate", 0) >= 55 and sv.get("net_pnl_inr", 0) > 0:
                label = sv.get("label") or sk
                if label not in best_signals:
                    best_signals.append(label)
            elif closed >= 3 and (sv.get("win_rate", 0) < 45 or sv.get("net_pnl_inr", 0) < 0):
                label = sv.get("label") or sk
                if label not in avoid_signals:
                    avoid_signals.append(label)
    if fwd_list:
        fwd_list.sort(key=lambda x: (float(x.get("profit_factor") or 0), float(x.get("net_pnl_inr") or 0)), reverse=True)
        best_forward_strategy = fwd_list[0]

    # Paper 5d edge
    p5 = paper_stats.get("horizon_5d") or {}
    p10 = paper_stats.get("horizon_10d") or {}
    fwd_overall = forward_status.get("overall") or {}

    # Compute deterministic launch verdict
    bt_wr = float(best_horizon.get("win_rate") or 0.0) if best_horizon else 0.0
    bt_ar = float(best_horizon.get("avg_return") or 0.0) if best_horizon else 0.0
    fwd_wr = float(fwd_overall.get("win_rate") or 0.0)
    fwd_closed = int(fwd_overall.get("closed_trades") or 0)
    p5_cnt = int(p5.get("count") or 0)
    p5_wr = float(p5.get("win_rate") or 0.0)

    positive_engines = 0
    if best_horizon and bt_wr >= 55.0 and bt_ar > 0:
        positive_engines += 1
    if fwd_closed >= 3 and fwd_wr >= 55.0 and float(fwd_overall.get("realized_pnl_inr") or 0) > 0:
        positive_engines += 1
    if p5_cnt >= 3 and p5_wr >= 55.0 and float(p5.get("avg_return") or 0) > 0:
        positive_engines += 1

    if positive_engines >= 2:
        launch_status = "GO"
    elif positive_engines == 1 or (best_horizon and bt_wr >= 50.0):
        launch_status = "SELECTIVE"
    else:
        launch_status = "CALIBRATING"

    stop_recovery = bt_summary.get("stop_recovery") if bt_summary else None
    top_tickers_by_hold = (bt_summary.get("by_ticker") or [])[:10] if bt_summary else []
    by_strategy = (bt_summary.get("by_strategy") or []) if bt_summary else []

    # Build deterministic rule checklist
    rules: list[str] = []
    if best_horizon:
        rules.append(
            f"Primary holding edge is +{best_horizon['horizon']} ({best_horizon['win_rate']}% win rate, "
            f"{best_horizon['avg_return']:+.2f}% avg across {best_horizon['count']} signals)."
        )
    else:
        rules.append("Run a 1Y Historical Backtest (+15d/+30d) to establish statistical signal win rates.")

    if stop_recovery and int(stop_recovery.get("stopped_total") or 0) >= 2:
        rec_pct = max(
            float(stop_recovery.get("recovered_30d_pct") or 0),
            float(stop_recovery.get("recovered_15d_pct") or 0),
            float(stop_recovery.get("recovered_10d_pct") or 0),
        )
        tight_sl = stop_recovery.get("avg_tight_sl_pct")
        rec_sl = stop_recovery.get("recommended_sl_pct")
        if rec_pct >= 45.0 and rec_sl is not None:
            rules.append(
                f"Tight stops ({f'~{tight_sl}%' if tight_sl else 'intraday'}) triggered {stop_recovery['stopped_total']} shakeouts, "
                f"yet {rec_pct:.1f}% recovered into profit by +10d/+30d — widen SL buffer toward ~{rec_sl}%."
            )

    if by_strategy:
        top_strat = by_strategy[0]
        swr = top_strat.get("win_rate_15d") if top_strat.get("win_rate_15d") is not None else top_strat.get("win_rate_5d")
        sar = top_strat.get("avg_return_15d") if top_strat.get("avg_return_15d") is not None else top_strat.get("avg_return_5d")
        if swr is not None and top_strat.get("signals", 0) >= 2:
            rules.append(
                f"Strongest driver family: {top_strat['strategy']} ({swr}% win, "
                f"{sar:+.2f}% avg across {top_strat['signals']} signals)."
            )

    if best_signals:
        rules.append(f"Prioritize high-edge setups: {', '.join(best_signals[:3])}.")
    if avoid_signals:
        rules.append(f"Filter out / avoid weak setups: {', '.join(avoid_signals[:3])}.")
    if best_forward_strategy:
        rules.append(
            f"Top forward-tested strategy: {best_forward_strategy.get('label')} "
            f"(PF {best_forward_strategy.get('profit_factor')}, net ₹{best_forward_strategy.get('net_pnl_inr')})."
        )
    if p5_cnt < 5:
        rules.append(f"Only {p5_cnt} paper trades have matured at +5d — keep logging paper trades before scaling size.")

    # Optional live candidate picks (reuse cache or fetch quickly)
    live_picks: list[dict] = []
    active_regime: str | None = None
    if include_live_picks:
        try:
            from backend.recommender import recommend
            rec = recommend(universe=universe, min_signals=2, force_refresh=False)
            active_regime = rec.get("active_regime")
            live_picks = _extract_compact_picks(rec, limit=8)
        except Exception:
            live_picks = []

    return {
        "universe": universe,
        "launch_status": launch_status,
        "best_horizon": best_horizon,
        "best_signals": best_signals,
        "avoid_signals": avoid_signals,
        "signal_ranking": signal_ranking,
        "rules": rules,
        "paper": {
            "total_trades": paper_stats.get("total_trades", 0),
            "active": paper_stats.get("active", 0),
            "expired": paper_stats.get("expired", 0),
            "horizon_5d": p5,
            "horizon_10d": p10,
            "horizon_15d": paper_stats.get("horizon_15d") or {},
            "horizon_30d": paper_stats.get("horizon_30d") or {},
            "recent_count": len(paper_trades),
        },
        "backtest": {
            "run_id": chosen_run_id,
            "interval": bt_summary.get("interval", "1d") if bt_summary else "1d",
            "start_date": bt_dates[0] if bt_dates else None,
            "end_date": bt_dates[-1] if bt_dates else None,
            "dates_tested": len(bt_dates),
            "total_signals": bt_summary.get("total_signals", 0) if bt_summary else 0,
            "target_stats": bt_summary.get("target_stats") if bt_summary else None,
            "stop_recovery": stop_recovery,
            "horizons": bt_summary.get("horizons") if bt_summary else None,
            "by_signal": bt_summary.get("by_signal") if bt_summary else None,
            "top_tickers_by_hold": top_tickers_by_hold,
            "by_strategy": by_strategy,
            "available_runs": len(runs),
        },
        "forward": {
            "enabled": bool((forward_status.get("config") or {}).get("enabled")),
            "overall": fwd_overall,
            "best_strategy": best_forward_strategy,
            "scorecard": fwd_scorecard,
        },
        "active_regime": active_regime,
        "live_picks": live_picks,
    }


def _fallback_advisor_payload(summary: dict, reason: str | None = None) -> dict:
    """Build deterministic quantitative advice when LLM is skipped/unavailable."""
    bh = summary.get("best_horizon") or {}
    bh_label = f"+{bh['horizon']} ({bh['win_rate']}% win)" if bh.get("horizon") else "Run 1Y Backtest"
    best_sigs = summary.get("best_signals") or []
    avoid_sigs = summary.get("avoid_signals") or []
    picks = summary.get("live_picks") or []
    preferred_set = set(best_sigs)

    bt = summary.get("backtest") or {}
    sr = bt.get("stop_recovery") or {}
    top_tickers = bt.get("top_tickers_by_hold") or []
    ticker_hold_map = {str(t.get("ticker") or "").upper(): t for t in top_tickers if t.get("ticker")}
    default_sl_pct = sr.get("recommended_sl_pct")

    ranked_picks = sorted(
        picks,
        key=lambda p: (1 if p.get("signal") in preferred_set else 0, abs(float(p.get("score") or 0))),
        reverse=True,
    )[:5]

    recommended_trades = []
    for p in ranked_picks:
        t_hist = ticker_hold_map.get(p["ticker"], {})
        horizon = t_hist.get("best_horizon") or f"+{bh.get('horizon', '15d')}"
        sl_buf = t_hist.get("suggested_sl_pct") or default_sl_pct
        di = p.get("dhan_intel") or {}
        catalyst_note = di.get("latest_headline") or (
            f"Dhan {di.get('tech_consensus')}" if di.get("tech_consensus") else None
        )
        recommended_trades.append({
            "ticker": p["ticker"],
            "action": "SHORT" if "SELL" in str(p.get("signal", "")).upper() else "BUY",
            "signal": p.get("signal") or "BUY",
            "horizon": horizon,
            "score": p.get("score") or 0,
            "entry_price": p.get("entry_price") or 0,
            "suggested_sl_pct": sl_buf,
            "catalyst_note": catalyst_note,
            "rationale": (
                f"Matches winning historical signal {p.get('signal')} ({', '.join(p.get('signals') or []) or 'multi-factor'})"
                if p.get("signal") in preferred_set
                else f"Score {p.get('score')} ({', '.join(p.get('signals') or []) or 'confluence'}) — validate in paper mode first"
            ),
        })

    if sr.get("stopped_total"):
        stop_loss_guidance = (
            f"{sr['stopped_total']} trades hit initial tight SL (~{sr.get('avg_tight_sl_pct') or '1.8'}%), "
            f"but {sr.get('recovered_30d_pct') or sr.get('recovered_15d_pct') or 0}% turned positive by +15d/+30d. "
            f"Use ~{default_sl_pct or 4.5}% swing SL buffer (or daily close stop) instead of tight intraday wicks."
        )
    else:
        stop_loss_guidance = "Run a historical backtest with SL/T1/T2 tracking to calibrate false-stop buffer %."

    by_strat = bt.get("by_strategy") or []
    if top_tickers or by_strat:
        top_t = top_tickers[0] if top_tickers else None
        top_s = by_strat[0] if by_strat else None
        parts = []
        if top_t:
            parts.append(
                f"Top swing ticker {top_t['ticker']} averages dip {top_t.get('avg_dip_pct')}% (~{top_t.get('avg_dip_bar') or '?'}b) "
                f"before peaking +{top_t.get('avg_peak_pct')}% (~{top_t.get('avg_peak_bar') or '?'}b), optimal hold {top_t.get('best_horizon') or bh_label}."
            )
        if top_s:
            parts.append(
                f"Strongest driver family is {top_s['strategy']} ({top_s.get('win_rate_15d') or top_s.get('win_rate_5d') or 0}% win)."
            )
        swing_behavior_analysis = " ".join(parts)
    else:
        swing_behavior_analysis = "Run a backtest to measure per-ticker dip bar → recovery bar → peak bar behavior."

    fwd_overall = (summary.get("forward") or {}).get("overall") or {}
    return {
        "ok": True,
        "mode": "quant_fallback",
        "fallback_reason": reason,
        "model": "deterministic-quant",
        "cost_usd": 0.0,
        "cost_inr": 0.0,
        "latency_ms": 0.0,
        "web_grounding_used": False,
        "web_citations": [],
        "analysis": {
            "launch_status": summary.get("launch_status", "SELECTIVE"),
            "confidence_score": 68 if summary.get("launch_status") == "GO" else (55 if summary.get("launch_status") == "SELECTIVE" else 40),
            "headline": (
                f"Quant Edge Summary: Target {bh_label}; focus on {', '.join(best_sigs[:2]) or 'high-confluence signals'}."
            ),
            "best_horizon": bh_label,
            "best_signals": best_sigs,
            "avoid_signals": avoid_sigs,
            "stop_loss_guidance": stop_loss_guidance,
            "swing_behavior_analysis": swing_behavior_analysis,
            "executive_summary": (
                f"Backtest ({bt.get('total_signals', 0)} signals) and Forward Auto-Paper "
                f"({fwd_overall.get('closed_trades', 0)} closed, {fwd_overall.get('win_rate', 0)}% win, "
                f"₹{fwd_overall.get('realized_pnl_inr', 0)} net) point to {summary.get('launch_status', 'SELECTIVE')} deployment."
                + (f" ({reason})" if reason else "")
            ),
            "trade_selection_rules": summary.get("rules") or [],
            "risk_warnings": [
                "Always enforce stop-loss and max concurrent position caps before live deployment.",
                "Verify backtest sample size (>=15 matured signals) and live forward slippage parity.",
            ],
            "recommended_trades": recommended_trades,
        },
        "context_snapshot": summary,
    }


def _fetch_web_catalysts_with_gemini(
    client,
    model_name: str,
    tickers: list[str],
    regime: str | None = None,
) -> tuple[str, list[dict], float, float, int, int]:
    """Optional Step-1 Google Search Grounding pass for real-world NSE news/earnings catalysts."""
    import time
    from google.genai import types
    from backend.ai_ops import record_llm_call

    clean_tickers = [t for t in tickers if t][:5]
    if not clean_tickers:
        return "", [], 0.0, 0.0, 0, 0

    prompt = (
        f"Search current Indian stock market (NSE) news, quarterly earnings, corporate actions, RBI/macro drivers, "
        f"and sector momentum for these NSE stocks: {', '.join(clean_tickers)} "
        f"(market regime: {regime or 'unknown'}). "
        f"Provide 1 crisp bullet per stock summarizing the latest price catalyst or risk."
    )
    t0 = time.perf_counter()
    try:
        resp = client.models.generate_content(
            model=model_name,
            contents=prompt,
            config=types.GenerateContentConfig(
                tools=[types.Tool(google_search=types.GoogleSearch())],
                temperature=0.2,
                max_output_tokens=700,
            ),
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        um = getattr(resp, "usage_metadata", None)
        tin = int(getattr(um, "prompt_token_count", 0) or 0)
        tout = int(getattr(um, "candidates_token_count", 0) or 0)
        rec = record_llm_call(
            model=model_name,
            tokens_in=tin,
            tokens_out=tout,
            operation="simulation_advisor_search",
            latency_ms=elapsed_ms,
        )
        text = (getattr(resp, "text", None) or "").strip()

        citations: list[dict] = []
        seen_urls: set[str] = set()
        candidates = getattr(resp, "candidates", None) or []
        if candidates:
            gm = getattr(candidates[0], "grounding_metadata", None)
            chunks = getattr(gm, "grounding_chunks", None) or []
            for ch in chunks:
                web = getattr(ch, "web", None)
                url = getattr(web, "uri", None) if web else None
                title = getattr(web, "title", None) if web else None
                if url and url not in seen_urls:
                    seen_urls.add(url)
                    citations.append({"title": title or url, "url": url})
                    if len(citations) >= 8:
                        break

        return (
            text[:2000],
            citations,
            float(rec.get("cost_usd", 0.0) or 0.0),
            float(rec.get("cost_inr", 0.0) or 0.0),
            tin,
            tout,
        )
    except Exception as exc:
        print(f"[Simulation AI Advisor Search] web grounding skipped: {exc!r}", flush=True)
        return "", [], 0.0, 0.0, 0, 0


def analyze_simulation_with_ai(
    universe: str = "nifty50",
    backtest_run_id: str | None = None,
    question: str | None = None,
    include_live_picks: bool = True,
    depth: str = "quick",
    web_grounding: bool = False,
) -> dict:
    """Use configured Google Gemini model (+ optional Google Search grounding) to synthesize swing & trade picks."""
    import json
    import os
    import time
    from backend.ai_ops import BudgetExceededError, check_budget_available, record_llm_call
    from backend.db import get_setting
    from backend.settings_manager import get_llm_config

    summary = build_simulation_decision_summary(
        universe=universe,
        backtest_run_id=backtest_run_id,
        include_live_picks=include_live_picks,
    )

    api_key = get_setting("api_key_google") or os.environ.get("GOOGLE_API_KEY", "")
    if not api_key:
        return _fallback_advisor_payload(summary, reason="Google Gemini API key not configured — showing ₹0 Quant Summary.")

    llm_cfg = get_llm_config()
    model_name = llm_cfg["deep_think_llm"] if depth == "deep" else llm_cfg["quick_think_llm"]

    try:
        check_budget_available(model_name)
    except BudgetExceededError as exc:
        return _fallback_advisor_payload(summary, reason=str(exc))

    t0 = time.perf_counter()
    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=api_key)

        web_citations: list[dict] = []
        web_catalysts_text = ""
        search_cost_usd = 0.0
        search_cost_inr = 0.0
        search_tin = 0
        search_tout = 0

        if web_grounding:
            focus_tickers: list[str] = []
            for p in (summary.get("live_picks") or []):
                if p.get("ticker") and p["ticker"] not in focus_tickers:
                    focus_tickers.append(p["ticker"])
            for t in ((summary.get("backtest") or {}).get("top_tickers_by_hold") or []):
                if t.get("ticker") and t["ticker"] not in focus_tickers:
                    focus_tickers.append(t["ticker"])
            (
                web_catalysts_text,
                web_citations,
                search_cost_usd,
                search_cost_inr,
                search_tin,
                search_tout,
            ) = _fetch_web_catalysts_with_gemini(
                client=client,
                model_name=llm_cfg["quick_think_llm"],
                tickers=focus_tickers[:5],
                regime=summary.get("active_regime"),
            )

        bt_ctx = summary["backtest"]
        # Build compact structured prompt so token cost stays tiny (<₹0.35)
        prompt_payload: dict = {
            "universe": summary["universe"],
            "active_regime": summary.get("active_regime"),
            "paper_trading": summary["paper"],
            "historical_backtest": {
                "run_id": bt_ctx.get("run_id"),
                "interval": bt_ctx.get("interval"),
                "start_date": bt_ctx.get("start_date"),
                "end_date": bt_ctx.get("end_date"),
                "total_signals": bt_ctx.get("total_signals"),
                "target_stats": bt_ctx.get("target_stats"),
                "stop_recovery": bt_ctx.get("stop_recovery"),
                "horizons": bt_ctx.get("horizons"),
                "by_signal": bt_ctx.get("by_signal"),
                "top_tickers_by_hold": (bt_ctx.get("top_tickers_by_hold") or [])[:8],
                "by_strategy": bt_ctx.get("by_strategy"),
            },
            "forward_auto_paper": {
                "enabled": summary["forward"]["enabled"],
                "overall": summary["forward"]["overall"],
                "scorecard": summary["forward"]["scorecard"],
            },
            "live_candidate_picks": summary["live_picks"],
            "user_question": question or (
                "Explain why trades hit early tight stops before rallying over +10d/+15d/+30d, "
                "which holding windows & SL buffers maximize profit per stock/strategy, and which current trades look highest probability."
            ),
        }
        if web_catalysts_text:
            prompt_payload["live_web_catalysts"] = web_catalysts_text

        system_instruction = (
            "You are an institutional NSE/BSE quantitative trading strategist inside AquaPro's Simulation Command Deck. "
            "Analyze ONLY the telemetry and live catalyst context provided — never invent tickers, returns, or stats not present in the payload. "
            "Pay close attention to `stop_recovery` (false-stop shakeouts turning profitable over +10d/+15d/+30d), "
            "`top_tickers_by_hold` (dip bar -> recovery bar -> peak bar & optimal hold), `by_strategy`, and `dhan_intel`/`live_web_catalysts`.\n"
            "Return valid JSON matching this exact schema:\n"
            "{\n"
            '  "launch_status": "GO" | "SELECTIVE" | "STAND_DOWN",\n'
            '  "confidence_score": integer 0-100,\n'
            '  "headline": "concise 1-sentence tactical call",\n'
            '  "best_horizon": "e.g. +15d Swing or +30d Positional",\n'
            '  "best_signals": ["up to 4 winning signal/strategy names"],\n'
            '  "avoid_signals": ["up to 4 losing/weak signal/strategy names"],\n'
            '  "stop_loss_guidance": "1-2 crisp sentences on why tight SLs got stopped out early vs exact % SL buffer to hold through swings",\n'
            '  "swing_behavior_analysis": "2-3 crisp sentences explaining dip-to-peak timing (+10d/+15d/+30d) and which strategy drivers work best",\n'
            '  "executive_summary": "2-3 crisp sentences citing win rates, avg returns, stop recovery, profit factor, and regime",\n'
            '  "trade_selection_rules": ["3-5 concrete entry/horizon/SL rules"],\n'
            '  "risk_warnings": ["2-3 real risks observed in the metrics"],\n'
            '  "recommended_trades": [\n'
            '    {"ticker": "SYMBOL", "action": "BUY" | "SHORT", "signal": "SIGNAL", "horizon": "+15d", "score": number, "entry_price": number, "suggested_sl_pct": number, "catalyst_note": "1 short phrase from dhan_intel/web or signal driver", "rationale": "1-sentence rule & swing match"}\n'
            "  ]\n"
            "}"
        )

        resp = client.models.generate_content(
            model=model_name,
            contents=json.dumps(prompt_payload, default=str),
            config=types.GenerateContentConfig(
                system_instruction=system_instruction,
                response_mime_type="application/json",
                temperature=0.2,
                max_output_tokens=1600,
            ),
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        um = getattr(resp, "usage_metadata", None)
        tin = int(getattr(um, "prompt_token_count", 0) or 0)
        tout = int(getattr(um, "candidates_token_count", 0) or 0)
        call_rec = record_llm_call(
            model=model_name,
            tokens_in=tin,
            tokens_out=tout,
            operation="simulation_advisor",
            latency_ms=elapsed_ms,
        )

        raw_text = (getattr(resp, "text", None) or "").strip()
        if raw_text.startswith("```"):
            raw_text = raw_text.strip("`")
            if raw_text.lower().startswith("json"):
                raw_text = raw_text[4:].strip()
        parsed = json.loads(raw_text)
        if not isinstance(parsed, dict):
            raise ValueError("Non-object JSON from Gemini")

        total_cost_usd = round(float(call_rec.get("cost_usd", 0.0) or 0.0) + search_cost_usd, 6)
        total_cost_inr = round(float(call_rec.get("cost_inr", 0.0) or 0.0) + search_cost_inr, 4)

        return {
            "ok": True,
            "mode": "ai",
            "model": model_name,
            "cost_usd": total_cost_usd,
            "cost_inr": total_cost_inr,
            "tokens": {"in": tin + search_tin, "out": tout + search_tout, "total": tin + tout + search_tin + search_tout},
            "latency_ms": round(elapsed_ms, 1),
            "web_grounding_used": bool(web_catalysts_text or web_citations),
            "web_citations": web_citations,
            "analysis": parsed,
            "context_snapshot": summary,
        }
    except Exception as exc:
        print(f"[Simulation AI Advisor] fallback triggered: {exc!r}", flush=True)
        return _fallback_advisor_payload(summary, reason="Gemini request unavailable right now — showing ₹0 Quant Summary.")
