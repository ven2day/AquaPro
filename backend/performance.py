"""Strategy Performance Tracker — measure historical success rates of each strategy.

For each strategy (gap, volume, breakout, S/R bounce), retroactively check:
1. What were the signals in the past N days?
2. What happened to the price 1/3/5 days later?
3. Calculate win rate, avg return, best/worst trade.

All analysis is FREE — no AI API calls, using shared cached DhanHQ v2 / yfinance OHLCV.
"""

from concurrent.futures import ThreadPoolExecutor, as_completed
import math
from typing import Callable

import numpy as np

from backend.market_cache import get_history, prefetch_histories
from backend.scanner import NIFTY_50, NIFTY_100, BSE_250


UNIVERSES = {
    "nifty50": NIFTY_50,
    "nifty100": NIFTY_100,
    "bse250": BSE_250,
}


def _fetch_history(ticker: str, days: int = 90):
    """Fetch OHLCV history for a stock via shared 1y cache and slice tail cleanly."""
    try:
        symbol = f"{ticker}.NS" if not ticker.endswith((".NS", ".BO")) else ticker
        hist = get_history(symbol, period="1y")
        if not hist.empty and days > 0 and len(hist) > days:
            hist = hist.iloc[-days:]
        if hist.empty or len(hist) < 30:
            return None
        return {"ticker": ticker, "symbol": symbol, "hist": hist}
    except Exception:
        return None


_ORIG_FETCH_HISTORY = _fetch_history


def _calculate_return(entry_price: float, exit_price: float, direction: str = "long") -> float:
    """Calculate return pct for long or short position."""
    if not (math.isfinite(entry_price) and math.isfinite(exit_price) and entry_price > 0):
        return 0.0
    if direction == "long":
        return (exit_price - entry_price) / entry_price * 100
    return (entry_price - exit_price) / entry_price * 100


def _get_exit_price(hist, signal_idx: int, hold_days: int) -> float | None:
    """Get close price N days after signal."""
    exit_idx = signal_idx + hold_days
    if exit_idx >= len(hist):
        return None
    return float(hist.iloc[exit_idx]["Close"])


def _build_returns(closes: np.ndarray, signal_idx: int, entry_price: float, hold_days: list[int], direction: str) -> dict[str, float]:
    """Compute forward holding-period returns from numpy close array."""
    if not math.isfinite(entry_price) or entry_price <= 0:
        return {}
    n = len(closes)
    returns: dict[str, float] = {}
    for hd in hold_days:
        exit_idx = signal_idx + hd
        if exit_idx < n:
            exit_p = float(closes[exit_idx])
            if not math.isfinite(exit_p) or exit_p <= 0:
                continue
            ret = _calculate_return(entry_price, exit_p, direction)
            if math.isfinite(ret):
                returns[f"day_{hd}"] = round(ret, 2)
    return returns


def _run_strategy(
    universe: str,
    fetch_days: int,
    strategy_name: str,
    hold_days: list[int],
    analyzer: Callable[[str, object], list[dict]],
) -> dict:
    """Shared parallel runner for historical strategy performance backtests."""
    from backend.universe_store import resolve_universe_tickers

    stocks = resolve_universe_tickers(universe, base_universes=UNIVERSES, default_key="nifty50")
    all_trades: list[dict] = []

    # Pre-load shared 1y cache in one batch when using stock _fetch_history
    if _fetch_history is _ORIG_FETCH_HISTORY:
        prefetch_histories(stocks, period="1y", interval="1d", max_workers=8, force_refresh=False)

    def _worker(ticker: str) -> list[dict]:
        data = _fetch_history(ticker, days=fetch_days)
        if not data:
            return []
        return analyzer(ticker, data["hist"])

    with ThreadPoolExecutor(max_workers=10) as executor:
        futures = [executor.submit(_worker, t) for t in stocks]
        for f in as_completed(futures):
            all_trades.extend(f.result())

    return _summarize_trades(all_trades, hold_days, strategy_name)


def measure_gap_strategy(
    universe: str = "nifty50",
    lookback_days: int = 60,
    gap_threshold: float = 2.0,
    hold_days: list[int] = [1, 3, 5],
) -> dict:
    """Measure Gap strategy performance over lookback period.

    Strategy: If a stock gaps up >threshold%, was the next day/3 days/5 days positive?
    Direction: Gap Up = long, Gap Down = short
    """
    max_hold = max(hold_days)

    def _analyze_stock(ticker: str, hist) -> list[dict]:
        opens = hist["Open"].to_numpy(dtype=float)
        closes = hist["Close"].to_numpy(dtype=float)
        dates = hist.index.strftime("%Y-%m-%d")
        trades = []

        for i in range(1, len(closes) - max_hold):
            prev_close = float(closes[i - 1])
            if prev_close <= 0:
                continue
            today_open = float(opens[i])
            gap_pct = (today_open - prev_close) / prev_close * 100
            if abs(gap_pct) < gap_threshold:
                continue

            direction = "long" if gap_pct > 0 else "short"
            returns = _build_returns(closes, i, today_open, hold_days, direction)
            if returns:
                trades.append({
                    "ticker": ticker,
                    "date": dates[i],
                    "gap_pct": round(gap_pct, 2),
                    "direction": direction.upper(),
                    "entry_price": round(today_open, 2),
                    "returns": returns,
                })
        return trades

    return _run_strategy(universe, lookback_days + 20, "Gap Up/Down Strategy", hold_days, _analyze_stock)


def measure_volume_strategy(
    universe: str = "nifty50",
    lookback_days: int = 60,
    volume_multiplier: float = 2.0,
    hold_days: list[int] = [1, 3, 5],
) -> dict:
    """Measure Volume Spike strategy performance.

    Strategy: If a stock has volume >2x avg AND price went up, was the next day/3/5 positive?
    Bullish volume spike = long, Bearish = short
    """
    max_hold = max(hold_days)
    window = 20

    def _analyze_stock(ticker: str, hist) -> list[dict]:
        closes = hist["Close"].to_numpy(dtype=float)
        volumes = hist["Volume"].to_numpy(dtype=float)
        dates = hist.index.strftime("%Y-%m-%d")
        trades = []

        for i in range(window, len(closes) - max_hold):
            avg_volume = float(volumes[i - window:i].mean())
            if avg_volume == 0:
                continue
            vol_ratio = float(volumes[i]) / avg_volume
            if vol_ratio < volume_multiplier:
                continue

            today_close = float(closes[i])
            prev_close = float(closes[i - 1])
            price_change = (today_close - prev_close) / prev_close * 100
            direction = "long" if price_change > 0 else "short"

            returns = _build_returns(closes, i, today_close, hold_days, direction)
            if returns:
                trades.append({
                    "ticker": ticker,
                    "date": dates[i],
                    "volume_ratio": round(vol_ratio, 1),
                    "direction": direction.upper(),
                    "price_change": round(price_change, 2),
                    "entry_price": round(today_close, 2),
                    "returns": returns,
                })
        return trades

    return _run_strategy(universe, lookback_days + 30, "Volume Spike Strategy", hold_days, _analyze_stock)


def measure_breakout_strategy(
    universe: str = "nifty50",
    lookback_days: int = 60,
    breakout_window: int = 20,
    hold_days: list[int] = [1, 3, 5],
    require_volume: bool = True,
) -> dict:
    """Measure Breakout strategy performance.

    Strategy: If a stock breaks above N-day high, was the next day/3/5 positive?
    """
    max_hold = max(hold_days)

    def _analyze_stock(ticker: str, hist) -> list[dict]:
        highs = hist["High"].to_numpy(dtype=float)
        closes = hist["Close"].to_numpy(dtype=float)
        volumes = hist["Volume"].to_numpy(dtype=float)
        dates = hist.index.strftime("%Y-%m-%d")
        trades = []

        for i in range(breakout_window, len(closes) - max_hold):
            n_day_high = float(highs[i - breakout_window:i].max())
            if float(highs[i]) <= n_day_high:
                continue

            if require_volume:
                avg_volume = float(volumes[i - breakout_window:i].mean())
                if avg_volume == 0 or float(volumes[i]) / avg_volume < 1.5:
                    continue

            today_close = float(closes[i])
            breakout_pct = (today_close - n_day_high) / n_day_high * 100
            returns = _build_returns(closes, i, today_close, hold_days, "long")
            if returns:
                trades.append({
                    "ticker": ticker,
                    "date": dates[i],
                    "breakout_level": round(n_day_high, 2),
                    "breakout_pct": round(breakout_pct, 2),
                    "direction": "LONG",
                    "entry_price": round(today_close, 2),
                    "returns": returns,
                })
        return trades

    return _run_strategy(
        universe,
        lookback_days + breakout_window + 20,
        "Breakout Strategy",
        hold_days,
        _analyze_stock,
    )


def measure_sr_bounce_strategy(
    universe: str = "nifty50",
    lookback_days: int = 90,
    bounce_window: int = 3,
    hold_days: list[int] = [1, 3, 5],
) -> dict:
    """Measure Support Bounce strategy performance.

    Strategy: If a stock tests a recent low (within 1%) and bounces (green candle next day),
    does it continue to rise?
    """
    max_hold = max(hold_days)
    window = 20

    def _analyze_stock(ticker: str, hist) -> list[dict]:
        opens = hist["Open"].to_numpy(dtype=float)
        lows = hist["Low"].to_numpy(dtype=float)
        closes = hist["Close"].to_numpy(dtype=float)
        dates = hist.index.strftime("%Y-%m-%d")
        trades = []

        for i in range(window, len(closes) - max_hold):
            recent_low = float(lows[i - window:i].min())
            if recent_low <= 0:
                continue
            today_low = float(lows[i])
            today_close = float(closes[i])
            today_open = float(opens[i])

            near_support = abs(today_low - recent_low) / recent_low < 0.01
            bullish_candle = today_close > today_open
            if not (near_support and bullish_candle):
                continue

            returns = _build_returns(closes, i, today_close, hold_days, "long")
            if returns:
                trades.append({
                    "ticker": ticker,
                    "date": dates[i],
                    "support_level": round(recent_low, 2),
                    "direction": "LONG",
                    "entry_price": round(today_close, 2),
                    "returns": returns,
                })
        return trades

    return _run_strategy(universe, lookback_days + 30, "Support Bounce Strategy", hold_days, _analyze_stock)


def _summarize_trades(trades: list[dict], hold_days: list[int], strategy_name: str) -> dict:
    """Calculate win rate, avg return, best/worst trade for each hold period."""
    if not trades:
        return {
            "strategy": strategy_name,
            "total_signals": 0,
            "hold_periods": {},
            "trades": [],
        }

    hold_periods = {}
    for hd in hold_days:
        key = f"day_{hd}"
        valid_returns = [t["returns"].get(key) for t in trades if key in t["returns"]]
        valid_returns = [float(r) for r in valid_returns if r is not None and math.isfinite(float(r))]

        if not valid_returns:
            continue

        wins = sum(1 for r in valid_returns if r > 0)
        losses = sum(1 for r in valid_returns if r < 0)
        total = len(valid_returns)

        hold_periods[key] = {
            "hold_days": hd,
            "total_signals": total,
            "wins": wins,
            "losses": losses,
            "win_rate": round(wins / total * 100, 1) if total else 0,
            "avg_return": round(float(np.mean(valid_returns)), 2),
            "median_return": round(float(np.median(valid_returns)), 2),
            "best_trade": round(max(valid_returns), 2),
            "worst_trade": round(min(valid_returns), 2),
            "std_dev": round(float(np.std(valid_returns)), 2),
        }

    # Sort trades by best performance (using first hold period)
    first_key = f"day_{hold_days[0]}"
    sorted_trades = sorted(
        [t for t in trades if first_key in t.get("returns", {})],
        key=lambda t: t["returns"].get(first_key, 0),
        reverse=True,
    )

    return {
        "strategy": strategy_name,
        "total_signals": len(trades),
        "hold_periods": hold_periods,
        "trades": sorted_trades[:100],  # Top 100 trades (wins + losses interleaved)
    }


def _measure_primitive_strategy(
    *,
    universe: str,
    lookback_days: int,
    hold_days: list[int],
    strategy_name: str,
    start_bar: int,
    buffer_days: int,
    detector: Callable[[object, object, object, object, float], dict | None],
) -> dict:
    """Shared historical backtest loop delegating per-bar signal detection to canonical primitives."""
    from backend.signal_primitives import partial_day_volume_ratio

    max_hold = max(hold_days)

    def _analyze_stock(ticker: str, hist) -> list[dict]:
        opens = hist["Open"].to_numpy(dtype=float)
        highs = hist["High"].to_numpy(dtype=float)
        lows = hist["Low"].to_numpy(dtype=float)
        closes = hist["Close"].to_numpy(dtype=float)
        volumes = hist["Volume"].fillna(0).to_numpy(dtype=float)
        dates = hist.index.strftime("%Y-%m-%d")
        trades = []
        for i in range(start_bar, len(closes) - max_hold):
            vol_ratio, _, _ = partial_day_volume_ratio(volumes[: i + 1], float(volumes[i]))
            sig = detector(opens[: i + 1], highs[: i + 1], lows[: i + 1], closes[: i + 1], vol_ratio)
            if not sig:
                continue
            returns = _build_returns(closes, i, float(closes[i]), hold_days, sig["direction"].lower())
            if returns:
                trades.append({
                    "ticker": ticker,
                    "date": dates[i],
                    "direction": sig["direction"],
                    "entry_price": round(float(closes[i]), 2),
                    "returns": returns,
                })
        return trades

    return _run_strategy(universe, lookback_days + buffer_days, strategy_name, hold_days, _analyze_stock)


def measure_donchian_strategy(
    universe: str = "nifty50",
    lookback_days: int = 90,
    hold_days: list[int] = [1, 3, 5],
) -> dict:
    """Measure 20-day Donchian channel breakout strategy (with 50d SMA trend filter)."""
    from backend.signal_primitives import evaluate_donchian_breakout

    return _measure_primitive_strategy(
        universe=universe,
        lookback_days=lookback_days,
        hold_days=hold_days,
        strategy_name="Donchian Breakout (20d)",
        start_bar=52,
        buffer_days=70,
        detector=lambda _o, h, l, c, vr: evaluate_donchian_breakout(c, h, l, vol_ratio=vr),
    )


def measure_bollinger_reversion_strategy(
    universe: str = "nifty50",
    lookback_days: int = 90,
    hold_days: list[int] = [1, 3, 5],
) -> dict:
    """Measure 20-day Bollinger Band mean-reversion strategy with RSI(14) confirmation."""
    from backend.signal_primitives import evaluate_bollinger_reversion

    return _measure_primitive_strategy(
        universe=universe,
        lookback_days=lookback_days,
        hold_days=hold_days,
        strategy_name="Bollinger Reversion",
        start_bar=25,
        buffer_days=40,
        detector=lambda o, _h, _l, c, _vr: evaluate_bollinger_reversion(o, c),
    )


def measure_golden_cross_strategy(
    universe: str = "nifty50",
    lookback_days: int = 90,
    hold_days: list[int] = [1, 3, 5],
) -> dict:
    """Measure 20/50 SMA Golden/Death Cross cash-equity strategy."""
    from backend.signal_primitives import evaluate_golden_cross

    return _measure_primitive_strategy(
        universe=universe,
        lookback_days=lookback_days,
        hold_days=hold_days,
        strategy_name="Golden Cross (20/50)",
        start_bar=52,
        buffer_days=70,
        detector=lambda _o, _h, _l, c, vr: evaluate_golden_cross(c, vol_ratio=vr),
    )


def measure_all_strategies(
    universe: str = "nifty50",
    lookback_days: int = 60,
    hold_days: list[int] = [1, 3, 5],
) -> dict:
    """Run performance measurement for all strategies."""
    results = {}

    results["gap"] = measure_gap_strategy(universe, lookback_days, hold_days=hold_days)
    results["volume"] = measure_volume_strategy(universe, lookback_days, hold_days=hold_days)
    results["breakout"] = measure_breakout_strategy(universe, lookback_days, hold_days=hold_days)
    results["sr_bounce"] = measure_sr_bounce_strategy(universe, lookback_days, hold_days=hold_days)
    results["donchian"] = measure_donchian_strategy(universe, lookback_days, hold_days=hold_days)
    results["bollinger_reversion"] = measure_bollinger_reversion_strategy(universe, lookback_days, hold_days=hold_days)
    results["golden_cross"] = measure_golden_cross_strategy(universe, lookback_days, hold_days=hold_days)

    return {
        "universe": universe,
        "lookback_days": lookback_days,
        "hold_days": hold_days,
        "strategies": results,
    }
