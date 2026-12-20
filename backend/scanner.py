"""Market Scanner — scan stocks for gaps, volume spikes, breakouts, and more."""

import yfinance as yf
import numpy as np
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed
from tradingagents.utils.market_calendar import IST
from tradingagents.utils.ticker import normalize_ticker
from backend.market_cache import (
    expected_latest_trading_day,
    get_history,
    is_bar_stale,
    peek_history_meta,
    prefetch_histories,
)

# --- Stock Universes ---

NIFTY_50 = [
    "ADANIENT", "ADANIPORTS", "APOLLOHOSP", "ASIANPAINT", "AXISBANK",
    "BAJAJ-AUTO", "BAJFINANCE", "BAJAJFINSV", "BEL", "BPCL",
    "BHARTIARTL", "BRITANNIA", "CIPLA", "COALINDIA", "DRREDDY",
    "EICHERMOT", "ETERNAL", "GRASIM", "HCLTECH", "HDFCBANK",
    "HDFCLIFE", "HEROMOTOCO", "HINDALCO", "HINDUNILVR", "ICICIBANK",
    "ITC", "INDUSINDBK", "INFY", "JSWSTEEL", "KOTAKBANK",
    "LT", "M&M", "MARUTI", "NESTLEIND", "NTPC",
    "ONGC", "POWERGRID", "RELIANCE", "SBILIFE", "SBIN",
    "SUNPHARMA", "TCS", "TATACONSUM", "TMPV", "TATASTEEL",
    "TECHM", "TITAN", "TRENT", "ULTRACEMCO", "WIPRO",
]

# NIFTY 100 = NIFTY 50 + Next 50
NIFTY_NEXT_50 = [
    "ABB", "ABBOTINDIA", "AMBUJACEM", "AUROPHARMA", "BANKBARODA",
    "BERGEPAINT", "BOSCHLTD", "CANBK", "CHOLAFIN", "COLPAL",
    "CONCOR", "DABUR", "DIVISLAB", "DLF", "GAIL",
    "GODREJCP", "HAVELLS", "ICICIPRULI", "INDHOTEL", "IOC",
    "IRCTC", "IRFC", "JIOFIN", "JSWENERGY", "LICI",
    "LODHA", "LUPIN", "MANKIND", "MARICO", "MAXHEALTH",
    "NHPC", "NMDC", "NAUKRI", "OBEROIRLTY", "OFSS",
    "PAGEIND", "PFC", "PIDILITIND", "PNB", "POLYCAB",
    "RECLTD", "SBICARD", "SHREECEM", "SIEMENS", "TORNTPHARM",
    "TVSMOTOR", "UNIONBANK", "VEDL", "VBL", "ZYDUSLIFE",
]

NIFTY_100 = NIFTY_50 + NIFTY_NEXT_50

# BSE 250 — top stocks by market cap on BSE (representative subset, yfinance uses .BO suffix)
# We'll use NIFTY 100 + additional BSE-listed stocks
BSE_ADDITIONAL = [
    "ADANIGREEN", "ADANIPOWER", "ALKEM", "ATUL", "APLAPOLLO",
    "ASTRAL", "AARTI", "BALKRISIND", "BATAINDIA", "BHARATFORG",
    "BIOCON", "CANFINHOME", "CGPOWER", "CUMMINSIND", "DEEPAKNTR",
    "DELHIVERY", "DIXON", "ESCORTS", "EXIDEIND", "FEDERALBNK",
    "FORTIS", "GLENMARK", "GMRINFRA", "GNFC", "GSPL",
    "HAL", "HDFCAMC", "HINDPETRO", "IDFCFIRSTB", "IEX",
    "INDIANB", "INDIAMART", "IPCA", "JUBLFOOD", "KALYANKJIL",
    "KEI", "L&TFH", "LALPATHLAB", "LICHSGFIN", "LINDEINDIA",
    "LTTS", "M&MFIN", "MFSL", "METROPOLIS", "MPHASIS",
    "MRF", "MUTHOOTFIN", "NAM-INDIA", "NATIONALUM", "NAVINFLUOR",
    "PERSISTENT", "PETRONET", "PIIND", "PRESTIGE", "PVRINOX",
    "RAJESHEXPO", "RAMCOCEM", "RVNL", "SAIL", "SOLARINDS",
    "SRF", "STARHEALTH", "SUNDARMFIN", "SUPREMEIND", "SYNGENE",
    "TATACHEM", "TATACOMM", "TATAELXSI", "TATAPOWER", "TORNTPOWER",
    "TRIDENT", "TTML", "UBL", "UNITDSPR", "UPL",
    "VOLTAS", "WHIRLPOOL", "YESBANK", "ZEEL",
]

BSE_250 = NIFTY_100 + BSE_ADDITIONAL

UNIVERSES = {
    "nifty50": NIFTY_50,
    "nifty100": NIFTY_100,
    "bse250": BSE_250,
}


def _to_native(val):
    """Convert numpy types to native Python types for JSON serialization."""
    if hasattr(val, 'item'):
        return val.item()
    return val


def _fetch_stock_data(ticker: str, period: str = "1y", force_refresh: bool = False) -> dict | None:
    """Fetch OHLCV data for a single stock via shared TTL cache."""
    try:
        symbol = f"{ticker}.NS"
        real_mc = getattr(get_history, "__module__", "") == "backend.market_cache"
        hist = get_history(symbol, period=period, force_refresh=force_refresh) if (force_refresh and real_mc) else get_history(symbol, period=period)
        if hist.empty or len(hist) < 5:
            return None
        meta = peek_history_meta(symbol, period=period) if real_mc else None
        raw_last_idx = hist.index[-1]
        latest_bar_date = (
            str(meta.get("latest_bar"))
            if meta and meta.get("latest_bar")
            else (raw_last_idx.strftime("%Y-%m-%d") if hasattr(raw_last_idx, "strftime") else str(raw_last_idx)[:10])
        )
        return {
            "ticker": ticker,
            "symbol": symbol,
            "hist": hist,
            "current_close": _to_native(hist.iloc[-1]["Close"]),
            "current_volume": _to_native(hist.iloc[-1]["Volume"]),
            "current_open": _to_native(hist.iloc[-1]["Open"]),
            "current_high": _to_native(hist.iloc[-1]["High"]),
            "current_low": _to_native(hist.iloc[-1]["Low"]),
            "prev_close": _to_native(hist.iloc[-2]["Close"]),
            "prev_volume": _to_native(hist.iloc[-2]["Volume"]),
            "latest_bar_date": latest_bar_date,
            "data_fetched_at": (meta or {}).get("fetched_at"),
            "data_source": (meta or {}).get("source") or "direct",
            "is_stale_bar": is_bar_stale(latest_bar_date, interval="1d"),
        }
    except Exception:
        return None


def scan_gaps(stocks_data: list[dict], threshold_pct: float = 2.0) -> list[dict]:
    """Find stocks that gapped up or down from previous close using canonical gap rules."""
    from backend.signal_primitives import classify_gap

    results = []
    for d in stocks_data:
        gap_info = classify_gap(d["current_open"], d["current_close"], d["prev_close"], min_gap_pct=threshold_pct)
        if gap_info:
            gap_pct = float(gap_info["gap_pct"])
            results.append({
                "ticker": d["ticker"],
                "symbol": d["symbol"],
                "price": round(d["current_close"], 2),
                "gap_pct": round(gap_pct, 2),
                "direction": "UP" if gap_pct > 0 else "DOWN",
                "signal_type": gap_info["type"],
                "held": gap_info["direction"] == "BULLISH",
                "prev_close": round(d["prev_close"], 2),
                "open": round(d["current_open"], 2),
                "filled": bool(d["current_close"] <= d["prev_close"] if gap_pct > 0 else d["current_close"] >= d["prev_close"]),
            })
    results.sort(key=lambda x: abs(x["gap_pct"]), reverse=True)
    return results


def scan_volume_spikes(stocks_data: list[dict], multiplier: float = 2.0) -> list[dict]:
    """Find stocks with volume significantly above average (aligned with canonical candle/change rules)."""
    from backend.market_cache import is_bar_forming
    from backend.signal_primitives import partial_day_volume_ratio

    results = []
    for d in stocks_data:
        hist = d["hist"]
        vols = hist["Volume"].to_numpy(dtype=float) if "Volume" in hist.columns else []
        forming = bool(len(hist) > 0 and is_bar_forming(hist.index[-1], "1d"))
        vol_ratio, avg_volume, _ = partial_day_volume_ratio(
            vols,
            float(d["current_volume"] or 0.0),
            is_intraday=False,
            bar_is_forming=forming,
        )
        if avg_volume <= 0 or vol_ratio < multiplier:
            continue
        price_change = ((d["current_close"] - d["prev_close"]) / d["prev_close"]) * 100
        if price_change > 0.5 and d["current_close"] >= d["current_open"]:
            dir_label = "BULLISH"
        elif price_change < -0.5 and d["current_close"] <= d["current_open"]:
            dir_label = "BEARISH"
        else:
            dir_label = "NEUTRAL"
        results.append({
            "ticker": d["ticker"],
            "symbol": d["symbol"],
            "price": round(d["current_close"], 2),
            "change_pct": round(price_change, 2),
            "volume": d["current_volume"],
            "avg_volume": int(avg_volume),
            "volume_ratio": round(vol_ratio, 1),
            "direction": dir_label,
        })
    results.sort(key=lambda x: x["volume_ratio"], reverse=True)
    return results


def scan_breakouts(stocks_data: list[dict], lookback_days: int = 20) -> list[dict]:
    """Find stocks breaking above N-day high (or below N-day low) using canonical close-based breakouts."""
    from backend.market_cache import is_bar_forming
    from backend.signal_primitives import close_breakout_status, partial_day_volume_ratio, prior_sr_bounds

    results = []
    for d in stocks_data:
        hist = d["hist"]
        if len(hist) < lookback_days + 1:
            continue

        highs = hist["High"].to_numpy(dtype=float)
        lows = hist["Low"].to_numpy(dtype=float)
        vols = hist["Volume"].to_numpy(dtype=float) if "Volume" in hist.columns else []
        forming = bool(len(hist) > 0 and is_bar_forming(hist.index[-1], "1d"))
        vol_ratio, _, _ = partial_day_volume_ratio(
            vols,
            float(d["current_volume"] or 0.0),
            is_intraday=False,
            bar_is_forming=forming,
        )
        n_day_high, _ = prior_sr_bounds(highs, lows, lookback=lookback_days)
        brk = close_breakout_status(
            d["current_close"],
            highs,
            lows,
            vol_ratio,
            lookback=lookback_days,
        )
        if brk and brk["direction"] == "BULLISH":
            results.append({
                "ticker": d["ticker"],
                "symbol": d["symbol"],
                "price": round(d["current_close"], 2),
                "breakout_level": round(n_day_high, 2),
                "breakout_pct": round(float(brk["pct"]), 2),
                "lookback_days": lookback_days,
                "volume_ratio": round(vol_ratio, 1),
                "volume_confirmed": bool(vol_ratio >= 1.5),
            })
    results.sort(key=lambda x: x["breakout_pct"], reverse=True)
    return results


def run_scan(
    universe: str = "nifty50",
    strategies: list[str] | None = None,
    gap_threshold: float = 2.0,
    volume_multiplier: float = 2.0,
    breakout_lookback: int = 20,
    on_progress=None,
    force_refresh: bool = False,
) -> dict:
    """Run market scan across a stock universe.

    Args:
        universe: "nifty50", "nifty100", or "bse250"
        strategies: List of strategies to run: "gap", "volume", "breakout"
        on_progress: Callback(message) for progress updates
        force_refresh: Bypass TTL cache and pull live OHLCV for ALL universe symbols
    """
    if strategies is None:
        strategies = ["gap", "volume", "breakout"]

    from backend.universe_store import resolve_universe_tickers

    stocks = resolve_universe_tickers(universe, base_universes=UNIVERSES, default_key="nifty50")
    real_mc = getattr(get_history, "__module__", "") == "backend.market_cache"
    if real_mc:
        prefetch_histories(stocks, period="1y", max_workers=8, force_refresh=force_refresh)

    if on_progress:
        on_progress(f"Scanning {len(stocks)} stocks from {universe.upper()}...")

    # Fetch data in parallel
    stocks_data = []
    failed_symbols: list[str] = []

    with ThreadPoolExecutor(max_workers=10) as executor:
        futures = {executor.submit(_fetch_stock_data, ticker): ticker for ticker in stocks}
        for i, future in enumerate(as_completed(futures)):
            tkr = futures[future]
            result = future.result()
            if result:
                stocks_data.append(result)
            else:
                failed_symbols.append(tkr)
            if on_progress and (i + 1) % 20 == 0:
                on_progress(f"  Fetched {i + 1}/{len(stocks)} stocks...")

    if on_progress:
        on_progress(f"Data fetched: {len(stocks_data)} OK, {len(failed_symbols)} failed")

    results = {}

    if "gap" in strategies:
        results["gap"] = scan_gaps(stocks_data, gap_threshold)
        if on_progress:
            on_progress(f"Gap scan: {len(results['gap'])} stocks with >{gap_threshold}% gap")

    if "volume" in strategies:
        results["volume"] = scan_volume_spikes(stocks_data, volume_multiplier)
        if on_progress:
            on_progress(f"Volume scan: {len(results['volume'])} stocks with >{volume_multiplier}x avg volume")

    if "breakout" in strategies:
        results["breakout"] = scan_breakouts(stocks_data, breakout_lookback)
        if on_progress:
            on_progress(f"Breakout scan: {len(results['breakout'])} stocks breaking {breakout_lookback}-day high")

    now_utc = datetime.now(timezone.utc)
    now_ist = now_utc.astimezone(IST)
    bar_dates = [d["latest_bar_date"][:10] for d in stocks_data if d.get("latest_bar_date")]
    stale_symbols = [d["ticker"] for d in stocks_data if d.get("is_stale_bar")]
    sources: dict[str, int] = {}
    for d in stocks_data:
        src = str(d.get("data_source") or "direct")
        sources[src] = sources.get(src, 0) + 1

    return {
        "universe": universe,
        "total_stocks": len(stocks),
        "scanned": len(stocks_data),
        "results": results,
        "data_freshness": {
            "refreshed_at": now_utc.isoformat(),
            "refreshed_at_ist": now_ist.strftime("%Y-%m-%d %H:%M:%S IST"),
            "expected_trading_date": expected_latest_trading_day().isoformat(),
            "force_refresh": bool(force_refresh),
            "failed_count": len(failed_symbols),
            "failed_symbols": failed_symbols[:30],
            "stale_count": len(stale_symbols),
            "stale_symbols": stale_symbols[:30],
            "oldest_bar_date": min(bar_dates) if bar_dates else None,
            "newest_bar_date": max(bar_dates) if bar_dates else None,
            "sources": sources,
        },
    }
