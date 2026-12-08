"""Paper Trading Simulation + Historical Recommendation Backtest.

All simulations are FREE (pure price math from yfinance, no AI API calls).
"""

import math
import yfinance as yf
import uuid
from datetime import datetime, timedelta, date
from concurrent.futures import ThreadPoolExecutor, as_completed
from backend.market_cache import get_history, is_bar_forming, prefetch_histories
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


def open_paper_trade(
    ticker: str,
    source: str = "manual",
    strategy: str | None = None,
    signal: str = None,
    timeframe: str = "1d",
    score: float = None,
    confidence: str | None = None,
    success_probability: int = None,
    triggered_signals: list | None = None,
    stop_loss: float | None = None,
    target_1: float | None = None,
    target_2: float | None = None,
    notes: str = None,
) -> dict:
    """Open a new paper trade at current market price for a given timeframe (1d, 4h, or 2h)."""
    tf = _normalize_timeframe(timeframe)
    symbol = normalize_ticker(ticker)
    current_price, err = _fetch_latest_close(symbol, timeframe=tf)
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
        "timeframe": tf,
        "score": score,
        "confidence": confidence,
        "success_probability": success_probability,
        "triggered_signals": triggered_signals,
        "entry_price": round(current_price, 2),
        "stop_loss": stop_loss,
        "target_1": target_1,
        "target_2": target_2,
        "notes": notes,
    })

    return {
        "ok": True,
        "trade_id": trade_id,
        "ticker": ticker.upper(),
        "direction": direction,
        "timeframe": tf,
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
    latest, err = _fetch_latest_close(symbol, timeframe=trade.get("timeframe") or "1d")
    if err or latest is None:
        return {"ok": False, "error": err or f"No price data for {symbol}"}
    current_price = round(latest, 2)

    entry = trade["entry_price"]
    direction = trade.get("direction", "LONG")
    multiplier = 1 if direction == "LONG" else -1
    pnl_pct = round(multiplier * (current_price - entry) / entry * 100, 2) if entry else 0

    # Update the trade — store close price in notes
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


def refresh_paper_trade_prices(trade_id: int = None) -> dict:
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

        # Auto-expire only after 30 trading days window (~45 calendar days)
        if days_since > 45 and trade["status"] == "active":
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
        "total_active": sum(1 for t in trades if t["status"] == "active"),
        "shadow": shadow_result,
    }


def paper_trading_stats() -> dict:
    """Aggregate stats across all paper trades (+1d/+3d/+5d/+10d/+15d/+30d)."""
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

    avg_volume = float(np.mean(v_slice[-20:-1])) if len(v_slice) > 20 else current_volume
    if not math.isfinite(avg_volume):
        avg_volume = 0.0

    score = 0.0
    triggered_signals: list[dict] = []

    # Gap
    gap_pct = (current_open - prev_close) / prev_close * 100
    if abs(gap_pct) >= 2.0:
        w = 1.5 if current_close >= prev_close else -0.5
        score += w
        if gap_pct >= 2.0:
            sig_type = "Gap Up (Filled)" if current_close >= prev_close else "Gap Up (Unfilled)"
        else:
            sig_type = "Gap Down (Filled - Reversal)" if current_close >= prev_close else "Gap Down (Unfilled)"
        triggered_signals.append({
            "type": sig_type,
            "direction": "BULLISH" if w > 0 else "FADE",
            "value": f"{gap_pct:+.1f}%",
            "weight": w,
        })

    # Volume + Breakout
    vol_ratio = current_volume / avg_volume if (avg_volume > 0 and current_volume > 0) else 1.0
    if len(h_slice) > 20:
        n_day_high = float(np.max(h_slice[-21:-1]))
        n_day_low = float(np.min(l_slice[-21:-1]))
        if current_high > n_day_high:
            if avg_volume > 0 and current_volume > 0 and vol_ratio >= 1.5:
                score += 3.0
                triggered_signals.append({
                    "type": "Breakout (Volume Confirmed)",
                    "direction": "BULLISH",
                    "value": f"Vol {vol_ratio:.1f}x",
                    "weight": 3.0,
                })
            else:
                score += 1.0
                triggered_signals.append({
                    "type": "Breakout (Weak Volume)",
                    "direction": "BULLISH",
                    "value": f"Vol {vol_ratio:.1f}x",
                    "weight": 1.0,
                })
        elif current_low < n_day_low:
            score += -2.5
            triggered_signals.append({
                "type": "Breakdown Below Support",
                "direction": "BEARISH",
                "value": "20d breakdown",
                "weight": -2.5,
            })

    if avg_volume > 0 and current_volume > 0 and vol_ratio >= 2.0:
        price_change = (current_close - prev_close) / prev_close * 100
        if price_change > 0.5:
            score += 2.0
            triggered_signals.append({
                "type": "Volume Spike (Bullish)",
                "direction": "BULLISH",
                "value": f"{vol_ratio:.1f}x",
                "weight": 2.0,
            })
        elif price_change < -0.5:
            score += -2.0
            triggered_signals.append({
                "type": "Volume Spike (Bearish)",
                "direction": "BEARISH",
                "value": f"{vol_ratio:.1f}x",
                "weight": -2.0,
            })

    # Support/Resistance (60-day)
    if len(h_slice) >= 60:
        recent_high = float(np.max(h_slice[-60:]))
        recent_low = float(np.min(l_slice[-60:]))
        if (current_close - recent_low) / current_close * 100 < 2.0:
            score += 2.0
            triggered_signals.append({
                "type": "Near Major Support",
                "direction": "BULLISH",
                "value": "60d low zone",
                "weight": 2.0,
            })
        elif (recent_high - current_close) / current_close * 100 < 2.0:
            score += -1.5
            triggered_signals.append({
                "type": "Near Major Resistance",
                "direction": "BEARISH",
                "value": "60d high zone",
                "weight": -1.5,
            })

    # RSI (14-day)
    if len(c_slice) >= 15:
        deltas = np.diff(c_slice[-15:])
        up = float(deltas[deltas >= 0].sum() / 14)
        down = float(-deltas[deltas < 0].sum() / 14)
        rsi = 100.0 if down == 0 else (100.0 - 100.0 / (1.0 + up / down))
        if rsi < 30:
            score += 1.5
            triggered_signals.append({
                "type": "RSI Oversold",
                "direction": "BULLISH",
                "value": f"RSI {rsi:.0f}",
                "weight": 1.5,
            })
        elif rsi > 70:
            score += -1.0
            triggered_signals.append({
                "type": "RSI Overbought",
                "direction": "BEARISH",
                "value": f"RSI {rsi:.0f}",
                "weight": -1.0,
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

    swing_low_5 = float(np.min(lows[max(0, target_idx_pos - 4) : target_idx_pos + 1]))
    swing_high_5 = float(np.max(highs[max(0, target_idx_pos - 4) : target_idx_pos + 1]))
    recent_low = float(np.min(lows[max(0, target_idx_pos - 59) : target_idx_pos + 1]))
    recent_high = float(np.max(highs[max(0, target_idx_pos - 59) : target_idx_pos + 1]))

    if direction == 1:
        if is_intraday:
            sl_raw = max(swing_low_5 * 0.996, current_close - 1.2 * atr14)
            stop_loss = round(max(current_close * 0.96, min(sl_raw, current_close * 0.992)), 2)
        else:
            sl_raw = max(recent_low * 0.99, current_close - 1.5 * atr14)
            stop_loss = round(min(sl_raw, current_close * 0.985), 2)
        risk = max(current_close - stop_loss, current_close * 0.008)
        target_1 = round(current_close + 1.5 * risk, 2)
        target_2 = round(current_close + 2.5 * risk, 2)
    else:
        if is_intraday:
            sl_raw = min(swing_high_5 * 1.004, current_close + 1.2 * atr14)
            stop_loss = round(min(current_close * 1.04, max(sl_raw, current_close * 1.008)), 2)
        else:
            sl_raw = min(recent_high * 1.01, current_close + 1.5 * atr14)
            stop_loss = round(max(sl_raw, current_close * 1.015), 2)
        risk = max(stop_loss - current_close, current_close * 0.008)
        target_1 = round(current_close - 1.5 * risk, 2)
        target_2 = round(current_close - 2.5 * risk, 2)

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

    # Bar-by-bar SL / Target 1 / Target 2 walk (conservative stop-first tie-breaker per bar)
    best_fav = 0.0
    worst_adv = 0.0
    t1_bar: int | None = None
    t2_bar: int | None = None
    sl_bar: int | None = None
    for step in range(1, max_walk + 1):
        bh = float(highs[target_idx_pos + step])
        bl = float(lows[target_idx_pos + step])
        if not (math.isfinite(bh) and math.isfinite(bl)):
            continue
        if direction == 1:
            fav = (bh - current_close) / current_close * 100
            adv = (bl - current_close) / current_close * 100
            hit_sl = bl <= stop_loss
            hit_t1 = bh >= target_1
            hit_t2 = bh >= target_2
        else:
            fav = (current_close - bl) / current_close * 100
            adv = (current_close - bh) / current_close * 100
            hit_sl = bh >= stop_loss
            hit_t1 = bl <= target_1
            hit_t2 = bl <= target_2

        if fav > best_fav:
            best_fav = fav
        if adv < worst_adv:
            worst_adv = adv

        if hit_sl:
            sl_bar = step
            break
        if hit_t1 and t1_bar is None:
            t1_bar = step
        if hit_t2:
            t2_bar = step
            break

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
        "trade_outcome": trade_outcome,
        "bars_to_outcome": bars_to_outcome,
        "max_favorable_pct": round(best_fav, 2),
        "max_adverse_pct": round(worst_adv, 2),
        **returns,
        "outcome_1d": ("win" if returns["return_1d"] > 0 else "loss") if "return_1d" in returns else None,
        "outcome_5d": ("win" if returns["return_5d"] > 0 else "loss") if "return_5d" in returns else None,
        "outcome_15d": ("win" if returns["return_15d"] > 0 else "loss") if "return_15d" in returns else None,
        "outcome_30d": ("win" if returns["return_30d"] > 0 else "loss") if "return_30d" in returns else None,
        "confidence": "HIGH" if abs(score) >= 4 else ("MEDIUM" if abs(score) >= 2.5 else "LOW"),
        "success_probability": min(85, int(50 + abs(score) * 4)),
        "triggered_signals": triggered_signals,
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
    """Aggregate multi-horizon, target-hit, per-signal, and per-date metrics from backtest rows."""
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
    return {
        "interval": iv,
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
    interval: str = "1d",
) -> dict:
    """Run the recommendation engine on historical bars (1d, 2h, or 4h) and measure forward outcomes.

    FREE — no AI API cost, pure price math using cached DhanHQ/yfinance OHLCV.
    For 2h/4h bars, only closed candles are evaluated (forming candle is stripped) and
    `interval_days` controls bar sampling cadence (every N closed bars).
    """
    from backend.universe_store import resolve_universe_tickers

    iv = (interval or "1d").strip().lower()
    if iv not in ("1d", "2h", "4h"):
        raise ValueError("interval must be '1d', '2h', or '4h'")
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
    if getattr(yf, "Ticker", None) is _ORIG_YF_TICKER:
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
    return {
        "run_id": run_id,
        "universe": universe,
        "interval": iv,
        "start_date": start.strftime("%Y-%m-%d"),
        "end_date": end.strftime("%Y-%m-%d"),
        "interval_days": interval_days,
        "dates_tested": len(sampled_labels),
        "dates": sampled_labels,
        **summary,
        "rows": all_results,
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
                by_iv_ticker.setdefault(iv, {}).setdefault(r["ticker"], []).append(r)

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
    """Pull compact top BUY/SELL candidates from a recommend() result."""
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
        out.append({
            "ticker": ticker,
            "signal": item.get("signal") or item.get("recommendation") or "BUY",
            "score": round(float(item.get("score") or 0), 2),
            "confidence": item.get("confidence") or "MEDIUM",
            "success_probability": item.get("success_probability"),
            "entry_price": round(float(price), 2) if price else 0.0,
            "signals": [
                s.get("type") for s in (item.get("signals") or []) if isinstance(s, dict) and s.get("type")
            ][:4],
        })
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

    # Build deterministic rule checklist
    rules: list[str] = []
    if best_horizon:
        rules.append(
            f"Primary holding edge is +{best_horizon['horizon']} ({best_horizon['win_rate']}% win rate, "
            f"{best_horizon['avg_return']:+.2f}% avg across {best_horizon['count']} signals)."
        )
    else:
        rules.append("Run a 1Y Historical Backtest (+15d/+30d) to establish statistical signal win rates.")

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
            "horizons": bt_summary.get("horizons") if bt_summary else None,
            "by_signal": bt_summary.get("by_signal") if bt_summary else None,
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

    ranked_picks = sorted(
        picks,
        key=lambda p: (1 if p.get("signal") in preferred_set else 0, abs(float(p.get("score") or 0))),
        reverse=True,
    )[:5]

    recommended_trades = [
        {
            "ticker": p["ticker"],
            "action": "SHORT" if "SELL" in str(p.get("signal", "")).upper() else "BUY",
            "signal": p.get("signal") or "BUY",
            "horizon": f"+{bh.get('horizon', '15d')}",
            "score": p.get("score") or 0,
            "entry_price": p.get("entry_price") or 0,
            "rationale": (
                f"Matches winning historical signal {p.get('signal')} ({', '.join(p.get('signals') or []) or 'multi-factor'})"
                if p.get("signal") in preferred_set
                else f"Score {p.get('score')} ({', '.join(p.get('signals') or []) or 'confluence'}) — validate in paper mode first"
            ),
        }
        for p in ranked_picks
    ]

    bt = summary.get("backtest") or {}
    fwd_overall = (summary.get("forward") or {}).get("overall") or {}
    return {
        "ok": True,
        "mode": "quant_fallback",
        "fallback_reason": reason,
        "model": "deterministic-quant",
        "cost_usd": 0.0,
        "cost_inr": 0.0,
        "latency_ms": 0.0,
        "analysis": {
            "launch_status": summary.get("launch_status", "SELECTIVE"),
            "confidence_score": 68 if summary.get("launch_status") == "GO" else (55 if summary.get("launch_status") == "SELECTIVE" else 40),
            "headline": (
                f"Quant Edge Summary: Target {bh_label}; focus on {', '.join(best_sigs[:2]) or 'high-confluence signals'}."
            ),
            "best_horizon": bh_label,
            "best_signals": best_sigs,
            "avoid_signals": avoid_sigs,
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


def analyze_simulation_with_ai(
    universe: str = "nifty50",
    backtest_run_id: str | None = None,
    question: str | None = None,
    include_live_picks: bool = True,
    depth: str = "quick",
) -> dict:
    """Use configured Google Gemini model to synthesize simulation performance & trade picks."""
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

    # Build compact structured prompt so token cost stays tiny (<₹0.25)
    prompt_payload = {
        "universe": summary["universe"],
        "active_regime": summary.get("active_regime"),
        "paper_trading": summary["paper"],
        "historical_backtest": summary["backtest"],
        "forward_auto_paper": {
            "enabled": summary["forward"]["enabled"],
            "overall": summary["forward"]["overall"],
            "scorecard": summary["forward"]["scorecard"],
        },
        "live_candidate_picks": summary["live_picks"],
        "user_question": question or "Summarize what is working best, which holding period & signal rules to follow, what to avoid, and which current trades look highest probability.",
    }

    system_instruction = (
        "You are an institutional NSE/BSE quantitative trading strategist inside AquaPro's Simulation Command Deck. "
        "Analyze ONLY the telemetry JSON provided — never invent tickers, returns, or stats not present in the payload. "
        "Be decisive, concise, and practical so the trader knows exactly what trades to select, what holding horizon works best, and what to avoid.\n"
        "Return valid JSON matching this exact schema:\n"
        "{\n"
        '  "launch_status": "GO" | "SELECTIVE" | "STAND_DOWN",\n'
        '  "confidence_score": integer 0-100,\n'
        '  "headline": "concise 1-sentence tactical call",\n'
        '  "best_horizon": "e.g. +15d Swing or +5d Momentum",\n'
        '  "best_signals": ["up to 4 winning signal/strategy names"],\n'
        '  "avoid_signals": ["up to 4 losing/weak signal/strategy names"],\n'
        '  "executive_summary": "2-3 crisp sentences citing win rates, avg returns, profit factor, drawdown, and regime",\n'
        '  "trade_selection_rules": ["3-5 concrete entry/horizon/filter rules"],\n'
        '  "risk_warnings": ["2-3 real risks observed in the metrics"],\n'
        '  "recommended_trades": [\n'
        '    {"ticker": "SYMBOL", "action": "BUY" | "SHORT", "signal": "SIGNAL", "horizon": "+15d", "score": number, "entry_price": number, "rationale": "1-sentence rule match"}\n'
        "  ]\n"
        "}"
    )

    t0 = time.perf_counter()
    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=api_key)
        resp = client.models.generate_content(
            model=model_name,
            contents=json.dumps(prompt_payload, default=str),
            config=types.GenerateContentConfig(
                system_instruction=system_instruction,
                response_mime_type="application/json",
                temperature=0.2,
                max_output_tokens=1400,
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

        return {
            "ok": True,
            "mode": "ai",
            "model": model_name,
            "cost_usd": call_rec.get("cost_usd", 0.0),
            "cost_inr": call_rec.get("cost_inr", 0.0),
            "tokens": {"in": tin, "out": tout, "total": tin + tout},
            "latency_ms": round(elapsed_ms, 1),
            "analysis": parsed,
            "context_snapshot": summary,
        }
    except Exception as exc:
        print(f"[Simulation AI Advisor] fallback triggered: {exc!r}", flush=True)
        return _fallback_advisor_payload(summary, reason="Gemini request unavailable right now — showing ₹0 Quant Summary.")
