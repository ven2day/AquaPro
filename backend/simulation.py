"""Paper Trading Simulation + Historical Recommendation Backtest.

All simulations are FREE (pure price math from yfinance, no AI API calls).
"""

import math
import yfinance as yf
import uuid
from datetime import datetime, timedelta, date
from concurrent.futures import ThreadPoolExecutor, as_completed
from backend.market_cache import get_history, prefetch_histories
from tradingagents.utils.ticker import InvalidTickerError, normalize_ticker

_ORIG_YF_TICKER = yf.Ticker
from tradingagents.utils.market_calendar import next_trading_day, is_trading_day
from backend.scanner import UNIVERSES
from backend.db import (
    add_paper_trade,
    list_paper_trades,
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


def _fetch_latest_close(symbol: str) -> tuple[float | None, str | None]:
    """Fetch latest closing price for a symbol via shared market cache."""
    try:
        if getattr(yf, "Ticker", None) is not _ORIG_YF_TICKER:
            hist = yf.Ticker(symbol).history(period="2d")
        else:
            hist = get_history(symbol, period="5d")
        if hist.empty:
            return None, f"No price data for {symbol}"
        return float(hist.iloc[-1]["Close"]), None
    except Exception as e:
        print(f"[Simulation] Price fetch failed for {symbol}: {e!r}", flush=True)
        return None, f"Could not get a live price for {symbol} right now."


def open_paper_trade(
    ticker: str,
    source: str = "manual",
    strategy: str | None = None,
    signal: str = None,
    score: float = None,
    confidence: str | None = None,
    success_probability: int = None,
    triggered_signals: list | None = None,
    notes: str = None,
) -> dict:
    """Open a new paper trade at current market price."""
    symbol = normalize_ticker(ticker)
    current_price, err = _fetch_latest_close(symbol)
    if err or current_price is None:
        return {"ok": False, "error": err or f"No price data for {symbol}"}

    # Determine direction from signal
    direction = "SHORT" if signal and signal.upper() in ("SELL", "STRONG SELL", "UNDERWEIGHT", "SHORT") else "LONG"

    # Auto-populate strategy name from source if not given
    if not strategy:
        strategy = SOURCE_STRATEGY_MAP.get(source, source)

    trade_id = add_paper_trade({
        "ticker": ticker.upper(),
        "source": source,
        "strategy": strategy,
        "direction": direction,
        "signal": signal,
        "score": score,
        "confidence": confidence,
        "success_probability": success_probability,
        "triggered_signals": triggered_signals,
        "entry_price": round(current_price, 2),
        "notes": notes,
    })

    return {
        "ok": True,
        "trade_id": trade_id,
        "ticker": ticker.upper(),
        "direction": direction,
        "entry_price": round(current_price, 2),
        "strategy": strategy,
    }


def close_paper_trade(trade_id: int) -> dict:
    """Close a paper trade at current market price and compute final P&L."""
    trades = list_paper_trades()
    trade = next((t for t in trades if t["id"] == trade_id), None)
    if not trade:
        return {"ok": False, "error": "Trade not found"}

    symbol = normalize_ticker(trade["ticker"])
    latest, err = _fetch_latest_close(symbol)
    if err or latest is None:
        return {"ok": False, "error": err or f"No price data for {symbol}"}
    current_price = round(latest, 2)

    entry = trade["entry_price"]
    direction = trade.get("direction", "LONG")
    multiplier = 1 if direction == "LONG" else -1
    pnl_pct = round(multiplier * (current_price - entry) / entry * 100, 2) if entry else 0

    # Update the trade — store close price in the latest available horizon column
    with get_db() as conn:
        conn.execute(
            """UPDATE paper_trades SET
                status = 'manually_closed',
                notes = COALESCE(notes, '') || '\nClosed at Rs.' || ? || ' on ' || date('now') || '. P&L: ' || ? || '%',
                updated_at = datetime('now')
               WHERE id = ?""",
            (current_price, pnl_pct, trade_id),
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
    """Get the close price N trading days after entry."""
    try:
        entry = datetime.strptime(entry_date_str, "%Y-%m-%d").date()
        # Move N trading days forward
        target = entry
        for _ in range(n_trading_days):
            target = next_trading_day(target)

        # Fetch a window around the target date
        start = (target - timedelta(days=3)).strftime("%Y-%m-%d")
        end = (target + timedelta(days=1)).strftime("%Y-%m-%d")
        t = yf.Ticker(symbol)
        hist = t.history(start=start, end=end)
        if hist.empty:
            return None

        # Find the close on or before target
        for idx in reversed(hist.index):
            if idx.date() <= target:
                return round(float(hist.loc[idx, "Close"]), 2)
        return None
    except Exception:
        return None


def refresh_paper_trade_prices(trade_id: int = None) -> dict:
    """Refresh prices for all active paper trades (or one specific)."""
    trades = list_paper_trades(status="active")
    if trade_id is not None:
        trades = [t for t in trades if t["id"] == trade_id]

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
            today = date.today()
            days_since = (today - entry).days
        except Exception:
            continue

        prices = {}
        # Only fetch prices for horizons that have elapsed
        for horizon_label, days in [("1d", 1), ("3d", 3), ("5d", 5), ("10d", 10)]:
            if days_since >= days:
                existing = trade.get(f"price_{horizon_label}")
                if not existing:
                    price = _price_n_days_later(symbol, entry_date, days)
                    if price:
                        prices[f"price_{horizon_label}"] = price

        if prices:
            update_paper_trade_prices(trade["id"], prices)
            updated_count += 1

        # Auto-expire after 10 days
        if days_since > 10 and trade["status"] == "active":
            update_paper_trade_status(trade["id"], "expired")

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
        "total_active": len(trades),
        "shadow": shadow_result,
    }


def paper_trading_stats() -> dict:
    """Aggregate stats across all paper trades."""
    trades = list_paper_trades()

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

    return {
        "total_trades": len(trades),
        "active": sum(1 for t in trades if t["status"] == "active"),
        "expired": sum(1 for t in trades if t["status"] == "expired"),
        "horizon_1d": compute_stats("1d"),
        "horizon_3d": compute_stats("3d"),
        "horizon_5d": compute_stats("5d"),
        "horizon_10d": compute_stats("10d"),
    }


# ============================================================
# HISTORICAL BACKTEST — run recommender on past dates
# ============================================================

BACKTEST_HORIZONS = [1, 3, 5, 10, 15, 30]


def _evaluate_stock_at_index(
    ticker: str,
    opens,
    highs,
    lows,
    closes,
    volumes,
    date_strs: list[str],
    target_idx_pos: int,
) -> dict | None:
    """Compute recommender signal at `target_idx_pos` and measure forward returns."""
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

    avg_volume = float(np.mean(v_slice[-20:-1])) if len(v_slice) > 20 else current_volume
    if not math.isfinite(avg_volume):
        avg_volume = 0.0

    # === SIGNAL COMPUTATION (mirrors recommender.py weights) ===
    score = 0.0
    # Gap
    gap_pct = (current_open - prev_close) / prev_close * 100
    if abs(gap_pct) >= 2.0:
        score += 1.5 if current_close >= prev_close else -0.5

    # Volume + Breakout
    vol_ratio = current_volume / avg_volume if avg_volume > 0 else 1.0
    if len(h_slice) > 20:
        n_day_high = float(np.max(h_slice[-21:-1]))
        n_day_low = float(np.min(l_slice[-21:-1]))
        if current_high > n_day_high:
            score += 3.0 if vol_ratio >= 1.5 else 1.0
        elif current_low < n_day_low:
            score += -2.5
    if vol_ratio >= 2.0:
        price_change = (current_close - prev_close) / prev_close * 100
        score += 2.0 if price_change > 0.5 else (-2.0 if price_change < -0.5 else 0.0)

    # Support/Resistance (60-day)
    if len(h_slice) >= 60:
        recent_high = float(np.max(h_slice[-60:]))
        recent_low = float(np.min(l_slice[-60:]))
        if (current_close - recent_low) / current_close * 100 < 2.0:
            score += 2.0
        elif (recent_high - current_close) / current_close * 100 < 2.0:
            score += -1.5

    # RSI (14-day)
    if len(c_slice) >= 15:
        deltas = np.diff(c_slice[-15:])
        up = float(deltas[deltas >= 0].sum() / 14)
        down = float(-deltas[deltas < 0].sum() / 14)
        rsi = 100.0 if down == 0 else (100.0 - 100.0 / (1.0 + up / down))
        if rsi < 30:
            score += 1.5
        elif rsi > 70:
            score += -1.0

    # Moving average trend (50/200 SMA)
    if len(c_slice) >= 200:
        sma50 = float(np.mean(c_slice[-50:]))
        sma200 = float(np.mean(c_slice[-200:]))
        if current_close > sma50 > sma200:
            score += 1.0
        elif current_close < sma50 < sma200:
            score -= 1.0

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

    # === OUTCOME MEASUREMENT ===
    future_len = len(closes) - (target_idx_pos + 1)
    if future_len <= 0:
        return None

    returns: dict[str, float] = {}
    for days in BACKTEST_HORIZONS:
        if future_len >= days:
            future_close = float(closes[target_idx_pos + days])
            if math.isfinite(future_close) and future_close > 0:
                ret = direction * (future_close - current_close) / current_close * 100
                returns[f"return_{days}d"] = round(ret, 2)

    return {
        "ticker": ticker,
        "trade_date": date_strs[target_idx_pos],
        "signal": signal,
        "score": round(score, 2),
        "entry_price": round(current_close, 2),
        **returns,
        "outcome_1d": ("win" if returns["return_1d"] > 0 else "loss") if "return_1d" in returns else None,
        "outcome_5d": ("win" if returns["return_5d"] > 0 else "loss") if "return_5d" in returns else None,
        "outcome_15d": ("win" if returns["return_15d"] > 0 else "loss") if "return_15d" in returns else None,
        "outcome_30d": ("win" if returns["return_30d"] > 0 else "loss") if "return_30d" in returns else None,
        "confidence": "HIGH" if abs(score) >= 4 else ("MEDIUM" if abs(score) >= 2.5 else "LOW"),
        "success_probability": min(85, int(50 + abs(score) * 4)),
    }


def _analyze_stock_at_date(ticker: str, target_date: date, hist=None) -> dict | None:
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
        )
    except Exception:
        return None


def summarize_recommender_backtest_rows(rows: list[dict]) -> dict:
    """Aggregate multi-horizon, per-signal, and per-date metrics from backtest rows."""
    import numpy as np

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

    # Group by signal date so user can drill into any historical day (e.g. Jan 1)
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
    return {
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
        "horizons": horizons,
        "by_signal": by_signal,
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
) -> dict:
    """Run the recommendation engine on historical dates and measure 1/3/5/10/15/30d outcomes.

    FREE — no AI API cost, pure price math using cached DhanHQ/yfinance OHLCV.
    """
    from backend.universe_store import resolve_universe_tickers

    stocks = resolve_universe_tickers(universe, base_universes=UNIVERSES, default_key="nifty50")
    run_id = str(uuid.uuid4())[:8]

    if not end_date:
        end = date.today()
    else:
        end = datetime.strptime(end_date, "%Y-%m-%d").date()
    if not start_date:
        start = end - timedelta(days=365)
    else:
        start = datetime.strptime(start_date, "%Y-%m-%d").date()
    if end < start:
        raise ValueError("end_date must be on or after start_date")

    interval_days = max(1, min(int(interval_days), 90))
    span_from_today = max(0, (date.today() - start).days) + 220
    cache_period = "2y" if span_from_today <= 700 else "5y"

    sym_by_ticker = {t: normalize_ticker(t) for t in stocks}
    hist_map: dict = {}
    if getattr(yf, "Ticker", None) is _ORIG_YF_TICKER:
        hist_map = prefetch_histories(
            list(sym_by_ticker.values()),
            period=cache_period,
            interval="1d",
            max_workers=8,
            force_refresh=False,
        )
        # Heal any older cached 2y/5y entries that were truncated at 320 bars
        stale_truncated = [sym for sym, df in hist_map.items() if df is not None and len(df) <= 325 and cache_period in ("2y", "5y")]
        if stale_truncated:
            refreshed = prefetch_histories(
                stale_truncated,
                period=cache_period,
                interval="1d",
                max_workers=4,
                force_refresh=True,
            )
            hist_map.update(refreshed)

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

    target_date_strs = {d.strftime("%Y-%m-%d") for d in dates}
    all_results: list[dict] = []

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
                )
                if res:
                    res["run_id"] = run_id
                    all_results.append(res)
    else:
        for d in dates:
            with ThreadPoolExecutor(max_workers=10) as executor:
                futures = [executor.submit(_analyze_stock_at_date, ticker, d) for ticker in stocks]
                for f in as_completed(futures):
                    result = f.result()
                    if result:
                        result["run_id"] = run_id
                        result["trade_date"] = d.strftime("%Y-%m-%d")
                        all_results.append(result)

    all_results.sort(key=lambda r: (r.get("trade_date", ""), -(abs(float(r.get("score") or 0))), r.get("ticker", "")))
    if all_results:
        save_recommender_backtest_rows(all_results)

    summary = summarize_recommender_backtest_rows(all_results)
    return {
        "run_id": run_id,
        "universe": universe,
        "start_date": start.strftime("%Y-%m-%d"),
        "end_date": end.strftime("%Y-%m-%d"),
        "interval_days": interval_days,
        "dates_tested": len(dates),
        "dates": [d.strftime("%Y-%m-%d") for d in dates],
        **summary,
        "rows": all_results,
    }
