"""Cyclical pattern analysis — monthly seasonality, sector rotation, event cycles."""

import math
import threading
import time
from collections import defaultdict
from datetime import datetime
import numpy as np
from backend.market_cache import IST, get_history, prefetch_histories
from tradingagents.utils.ticker import normalize_ticker

_SECTOR_ROTATION_LOCK = threading.Lock()
_SECTOR_ROTATION_CACHE: dict[tuple[str, int], tuple[float, dict]] = {}
_SECTOR_ROTATION_TTL = 600.0

_OPPORTUNITIES_LOCK = threading.Lock()
_OPPORTUNITIES_CACHE: dict[tuple[str, int, int, int], tuple[float, dict]] = {}

MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

SECTOR_MAP = {
    "IT": ["TCS", "INFY", "WIPRO", "HCLTECH", "TECHM", "LTTS", "MPHASIS", "PERSISTENT"],
    "Banks": ["HDFCBANK", "ICICIBANK", "SBIN", "KOTAKBANK", "AXISBANK", "INDUSINDBK", "BANKBARODA", "PNB"],
    "Pharma": ["SUNPHARMA", "DRREDDY", "CIPLA", "DIVISLAB", "LUPIN", "AUROPHARMA", "TORNTPHARM"],
    "Auto": ["M&M", "MARUTI", "BAJAJ-AUTO", "HEROMOTOCO", "EICHERMOT", "TVSMOTOR", "TATAMOTORS"],
    "FMCG": ["HINDUNILVR", "ITC", "NESTLEIND", "BRITANNIA", "DABUR", "MARICO", "COLPAL", "GODREJCP"],
    "Metal": ["TATASTEEL", "JSWSTEEL", "HINDALCO", "VEDL", "SAIL", "NMDC", "NATIONALUM"],
    "Energy": ["RELIANCE", "ONGC", "BPCL", "IOC", "NTPC", "POWERGRID", "TATAPOWER", "COALINDIA"],
    "Realty": ["DLF", "OBEROIRLTY", "PRESTIGE", "LODHA"],
    "Finance": ["BAJFINANCE", "BAJAJFINSV", "CHOLAFIN", "M&MFIN", "HDFCLIFE", "SBILIFE", "ICICIPRULI"],
}


def _extract_ytd_baseline(hist, current_year: int) -> dict | None:
    """Build current-year YTD monthly breakdown and cumulative return summary."""
    ytd_df = hist[hist.index.year == current_year]
    if ytd_df.empty:
        return None

    prev_df = hist[hist.index.year < current_year]
    if not prev_df.empty:
        ytd_anchor = float(prev_df["Close"].iloc[-1])
        anchor_date = prev_df.index[-1]
    else:
        ytd_anchor = float(ytd_df["Close"].iloc[0])
        anchor_date = ytd_df.index[0]

    latest_price = float(ytd_df["Close"].iloc[-1])
    ytd_return_pct = (
        round((latest_price / ytd_anchor - 1) * 100, 2)
        if math.isfinite(ytd_anchor) and math.isfinite(latest_price) and ytd_anchor > 0
        else 0.0
    )

    ytd_months = []
    for m in range(1, 13):
        m_df = ytd_df[ytd_df.index.month == m]
        if m_df.empty:
            continue
        end_c = float(m_df["Close"].iloc[-1])
        if len(m_df) >= 2:
            start_c = float(m_df["Close"].iloc[0])
        elif "Open" in m_df.columns and math.isfinite(float(m_df["Open"].iloc[0])) and float(m_df["Open"].iloc[0]) > 0:
            start_c = float(m_df["Open"].iloc[0])
        else:
            prior = ytd_df[ytd_df.index.month < m]
            start_c = float(prior["Close"].iloc[-1]) if not prior.empty else end_c
        if not (math.isfinite(start_c) and math.isfinite(end_c) and start_c > 0):
            continue
        ret = round((end_c / start_c - 1) * 100, 2)
        ytd_months.append({
            "month": m,
            "month_name": MONTH_NAMES[m - 1],
            "return_pct": ret,
            "start_price": round(start_c, 2),
            "end_price": round(end_c, 2),
            "trading_days": int(len(m_df)),
            "signal": "BULLISH" if ret > 1 else ("BEARISH" if ret < -1 else "NEUTRAL"),
        })

    best_m = max(ytd_months, key=lambda x: x["return_pct"]) if ytd_months else None
    worst_m = min(ytd_months, key=lambda x: x["return_pct"]) if ytd_months else None

    return {
        "year": int(current_year),
        "ytd_return_pct": ytd_return_pct,
        "start_date": str(anchor_date)[:10],
        "latest_date": str(ytd_df.index[-1])[:10],
        "start_price": round(ytd_anchor, 2),
        "latest_price": round(latest_price, 2),
        "trading_days": int(len(ytd_df)),
        "positive_months": sum(1 for x in ytd_months if x["return_pct"] > 0),
        "negative_months": sum(1 for x in ytd_months if x["return_pct"] < 0),
        "best_month": best_m,
        "worst_month": worst_m,
        "months": ytd_months,
    }


def analyze_monthly_seasonality(ticker: str, years: int = 5, ytd: bool = False) -> dict:
    """Analyze monthly return patterns over N years (or current calendar year when ytd=True)."""
    now_ist = datetime.now(IST)
    current_year = now_ist.year
    current_month = now_ist.month

    years_int = max(1, min(10, int(years or 5)))
    symbol = normalize_ticker(ticker)
    fetch_period = ("2y" if current_month <= 3 else "1y") if ytd else f"{years_int}y"
    hist = get_history(symbol, period=fetch_period).copy()

    min_bars = 15 if ytd or years_int <= 1 else 100
    if hist.empty or len(hist) < min_bars or "Close" not in hist.columns:
        return {"error": f"Insufficient data for {symbol}"}

    hist = hist.dropna(subset=["Close"])
    if hist.empty or len(hist) < min_bars:
        return {"error": f"Insufficient data for {symbol}"}

    # Keep 5Y/NY current_year YTD summary even when viewing multi-year history
    current_year_summary = _extract_ytd_baseline(hist, current_year)
    if current_year_summary is None and not hist.empty:
        # Fallback if test fixture or stock only has earlier years
        latest_data_year = int(hist.index.year.max())
        current_year_summary = _extract_ytd_baseline(hist, latest_data_year)

    ytd_by_month = {
        m["month"]: m
        for m in ((current_year_summary or {}).get("months") or [])
    }

    work_df = hist[hist.index.year == current_year].copy() if ytd else hist.copy()
    if work_df.empty:
        return {"error": f"No trading data found for {symbol} in {current_year}"}

    work_df["Month"] = work_df.index.month
    work_df["Year"] = work_df.index.year

    monthly_data = defaultdict(list)
    monthly_year_data: dict[int, dict[int, float]] = defaultdict(dict)
    years_seen: set[int] = set()
    min_month_bars = 1 if ytd else 5

    for yr in sorted(work_df["Year"].unique()):
        yr_int = int(yr)
        for month in range(1, 13):
            month_data = work_df[(work_df["Year"] == yr) & (work_df["Month"] == month)]
            if len(month_data) > min_month_bars or (ytd and len(month_data) >= 1):
                end_c = float(month_data["Close"].iloc[-1])
                if len(month_data) >= 2:
                    start_c = float(month_data["Close"].iloc[0])
                elif "Open" in month_data.columns and math.isfinite(float(month_data["Open"].iloc[0])) and float(month_data["Open"].iloc[0]) > 0:
                    start_c = float(month_data["Open"].iloc[0])
                else:
                    start_c = end_c
                if math.isfinite(start_c) and math.isfinite(end_c) and start_c > 0:
                    month_return = float((end_c / start_c - 1) * 100)
                    if math.isfinite(month_return):
                        monthly_data[month].append(month_return)
                        monthly_year_data[month][yr_int] = round(month_return, 2)
                        years_seen.add(yr_int)

    years_list = sorted(years_seen, reverse=True)

    months = []
    for m in range(1, 13):
        returns = monthly_data.get(m, [])
        if not returns:
            continue
        avg = float(np.mean(returns))
        win_rate = float(sum(1 for r in returns if r > 0) / len(returns) * 100)
        best = float(max(returns)) if returns else 0.0
        worst = float(min(returns)) if returns else 0.0
        if not (math.isfinite(avg) and math.isfinite(best) and math.isfinite(worst)):
            continue

        cy_entry = ytd_by_month.get(m)
        cy_ret = cy_entry["return_pct"] if cy_entry else None
        cy_diff = round(cy_ret - round(avg, 2), 2) if cy_ret is not None else None

        if cy_entry is not None:
            cy_entry["historical_avg_pct"] = round(avg, 2)
            cy_entry["vs_historical_pct"] = cy_diff

        yr_map = {
            str(yr): monthly_year_data[m][yr]
            for yr in years_list
            if yr in monthly_year_data[m]
        }

        months.append({
            "month": m,
            "month_name": MONTH_NAMES[m - 1],
            "avg_return_pct": round(avg, 2),
            "win_rate": round(win_rate, 1),
            "best_return": round(best, 2),
            "worst_return": round(worst, 2),
            "sample_years": len(returns),
            "yearly_returns": yr_map,
            "current_year_return_pct": cy_ret,
            "current_year_diff_pct": cy_diff,
            "signal": "BULLISH" if avg > 1 and win_rate > 60 else ("BEARISH" if avg < -1 and win_rate < 40 else "NEUTRAL"),
        })

    current_stats = next((m for m in months if m["month"] == current_month), None)
    sorted_months = sorted(months, key=lambda x: x["avg_return_pct"], reverse=True)

    return {
        "ticker": symbol,
        "years_analyzed": 1 if ytd else years_int,
        "years_list": years_list,
        "scope": "ytd" if ytd else f"{years_int}y",
        "current_year_num": int((current_year_summary or {}).get("year") or current_year),
        "data_as_of": str(hist.index[-1])[:10],
        "current_year": current_year_summary,
        "months": months,
        "current_month": current_stats,
        "best_months": sorted_months[:3],
        "worst_months": sorted_months[-3:],
    }


def analyze_day_of_week(ticker: str, months: int = 6, ytd: bool = False) -> dict:
    """Analyze day-of-week return patterns over N months or current year YTD."""
    now_ist = datetime.now(IST)
    current_year = now_ist.year
    months_int = max(1, min(60, int(months or 6)))
    symbol = normalize_ticker(ticker)
    fetch_period = "1y" if ytd else f"{months_int}mo"
    hist = get_history(symbol, period=fetch_period).copy()

    if hist.empty or len(hist) < 10 or "Close" not in hist.columns:
        return {"error": f"Insufficient data for {symbol}"}

    hist["Return"] = hist["Close"].pct_change() * 100
    if ytd:
        hist = hist[hist.index.year == current_year].copy()
        if hist.empty or len(hist) < 5:
            return {"error": f"Insufficient {current_year} YTD data for {symbol}"}
    elif len(hist) < 20:
        return {"error": f"Insufficient data for {symbol}"}

    hist["DayOfWeek"] = hist.index.dayofweek

    day_names = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]
    days = []

    for d in range(5):
        day_returns = [float(r) for r in hist[hist["DayOfWeek"] == d]["Return"].dropna().tolist() if math.isfinite(float(r))]
        if not day_returns:
            continue
        avg = float(np.mean(day_returns))
        win_rate = float(sum(1 for r in day_returns if r > 0) / len(day_returns) * 100)
        days.append({
            "day": d,
            "day_name": day_names[d],
            "avg_return_pct": round(avg, 3),
            "win_rate": round(win_rate, 1),
            "sample_size": len(day_returns),
        })

    return {
        "ticker": symbol,
        "period_months": months_int,
        "scope": "ytd" if ytd else f"{months_int}mo",
        "current_year": int(current_year),
        "start_date": str(hist.index[0])[:10],
        "end_date": str(hist.index[-1])[:10],
        "days": days,
    }


def analyze_sector_rotation(months: int = 3, ytd: bool = False) -> dict:
    """Analyze which sectors are performing best recently or in current calendar year (10-min TTL cache)."""
    now_ist = datetime.now(IST)
    current_year = now_ist.year
    months_int = max(1, min(36, int(months or 3)))
    cache_key = ("ytd", current_year) if ytd else ("months", months_int)

    now = time.monotonic()
    with _SECTOR_ROTATION_LOCK:
        cached = _SECTOR_ROTATION_CACHE.get(cache_key)
        if cached and (now - cached[0]) < _SECTOR_ROTATION_TTL:
            return cached[1]

    started = time.monotonic()
    sector_performance = []
    period = ("2y" if now_ist.month <= 2 else "1y") if ytd else f"{months_int}mo"
    all_symbols = [f"{ticker}.NS" for tickers in SECTOR_MAP.values() for ticker in tickers[:5]]
    histories = prefetch_histories(all_symbols, period=period, max_workers=10)

    start_dates = []
    end_dates = []

    for sector_name, tickers in SECTOR_MAP.items():
        returns = []
        for ticker in tickers[:5]:  # Top 5 stocks per sector for speed
            try:
                symbol = f"{ticker}.NS"
                hist = histories.get(symbol)
                if hist is None and (time.monotonic() - started) < 8.0:
                    hist = get_history(symbol, period=period)
                if hist is None or hist.empty or "Close" not in hist.columns:
                    continue

                if ytd:
                    ytd_df = hist[hist.index.year == current_year]
                    if ytd_df.empty:
                        continue
                    prev_df = hist[hist.index.year < current_year]
                    start_c = float(prev_df["Close"].iloc[-1]) if not prev_df.empty else float(ytd_df["Close"].iloc[0])
                    end_c = float(ytd_df["Close"].iloc[-1])
                    s_dt = str(prev_df.index[-1] if not prev_df.empty else ytd_df.index[0])[:10]
                    e_dt = str(ytd_df.index[-1])[:10]
                else:
                    if len(hist) <= 10:
                        continue
                    start_c = float(hist["Close"].iloc[0])
                    end_c = float(hist["Close"].iloc[-1])
                    s_dt = str(hist.index[0])[:10]
                    e_dt = str(hist.index[-1])[:10]

                if math.isfinite(start_c) and math.isfinite(end_c) and start_c > 0:
                    ret = float((end_c / start_c - 1) * 100)
                    if math.isfinite(ret):
                        returns.append(ret)
                        start_dates.append(s_dt)
                        end_dates.append(e_dt)
            except Exception:
                continue

        if returns:
            avg_return = float(np.mean(returns))
            if not math.isfinite(avg_return):
                continue
            sector_performance.append({
                "sector": sector_name,
                "avg_return_pct": round(avg_return, 2),
                "stocks_analyzed": len(returns),
                "top_stocks": tickers[:5],
                "signal": "STRONG" if avg_return > 5 else ("BULLISH" if avg_return > 0 else ("BEARISH" if avg_return > -5 else "WEAK")),
            })

    sector_performance.sort(key=lambda x: x["avg_return_pct"], reverse=True)

    payload = {
        "period_months": months_int,
        "scope": "ytd" if ytd else f"{months_int}mo",
        "year": int(current_year),
        "start_date": min(start_dates) if start_dates else None,
        "end_date": max(end_dates) if end_dates else None,
        "sectors": sector_performance,
        "top_sectors": sector_performance[:3],
        "bottom_sectors": sector_performance[-3:],
    }
    if sector_performance:
        with _SECTOR_ROTATION_LOCK:
            _SECTOR_ROTATION_CACHE[cache_key] = (time.monotonic(), payload)
    return payload


def backtest_seasonal_strategy(ticker: str, buy_months: list[int], sell_months: list[int], years: int = 5) -> dict:
    """Backtest a seasonal strategy: buy in specific months, sell in others.

    This is FREE — no AI calls, pure price math.
    """
    years_int = max(1, min(10, int(years or 5)))
    clean_buy = [int(m) for m in buy_months if 1 <= int(m) <= 12]
    clean_sell = [int(m) for m in sell_months if 1 <= int(m) <= 12]
    if not clean_buy or not clean_sell:
        return {"error": "Provide valid buy and sell month numbers between 1 and 12"}

    symbol = normalize_ticker(ticker)
    hist = get_history(symbol, period=f"{years_int}y").copy()

    if hist.empty or len(hist) < 20:
        return {"error": f"Insufficient data for {symbol}"}

    hist["Month"] = hist.index.month
    hist["Year"] = hist.index.year

    trades = []
    total_return = 0

    for year in sorted(hist["Year"].unique()):
        for buy_month in clean_buy:
            buy_data = hist[(hist["Year"] == year) & (hist["Month"] == buy_month)]
            if buy_data.empty:
                continue

            entry_price = float(buy_data["Close"].iloc[0])

            # Find next sell month
            for sell_month in clean_sell:
                sell_year = year if sell_month > buy_month else year + 1
                sell_data = hist[(hist["Year"] == sell_year) & (hist["Month"] == sell_month)]
                if sell_data.empty:
                    continue

                exit_price = float(sell_data["Close"].iloc[-1])
                pnl_pct = round((exit_price / entry_price - 1) * 100, 2)
                total_return += pnl_pct

                trades.append({
                    "entry_date": f"{year}-{buy_month:02d}",
                    "exit_date": f"{sell_year}-{sell_month:02d}",
                    "entry_price": round(entry_price, 2),
                    "exit_price": round(exit_price, 2),
                    "pnl_pct": pnl_pct,
                    "result": "win" if pnl_pct > 0 else "loss",
                })
                break

    wins = sum(1 for t in trades if t["result"] == "win")
    losses = len(trades) - wins

    return {
        "ticker": symbol,
        "strategy": f"Buy in {','.join(MONTH_NAMES[m-1] for m in clean_buy)}, Sell in {','.join(MONTH_NAMES[m-1] for m in clean_sell)}",
        "years": years_int,
        "total_trades": len(trades),
        "winning_trades": wins,
        "losing_trades": losses,
        "win_rate": round(wins / len(trades) * 100, 1) if trades else 0,
        "total_return_pct": round(total_return, 2),
        "avg_return_per_trade": round(total_return / len(trades), 2) if trades else 0,
        "trades": trades,
    }


def scan_seasonal_opportunities(
    universe: str = "nifty100_plus_csv",
    years: int = 5,
    month: int | None = None,
) -> dict:
    """Scan a stock universe to find which symbols to BUY NOW based on multi-year monthly seasonality.

    Evaluates every ticker in the selected universe across N years of historical OHLCV data,
    returning current-month stats, year-by-year month returns, next-month outlook, and 50/200 SMA trend context.
    """
    from backend.universe_store import BUILTIN_LABELS, resolve_universe_tickers

    now_ist = datetime.now(IST)
    current_year = now_ist.year
    years_int = max(2, min(10, int(years or 5)))
    target_month = int(month) if month and 1 <= int(month) <= 12 else now_ist.month
    next_month = 1 if target_month == 12 else target_month + 1
    next2_month = 1 if next_month == 12 else next_month + 1

    universe_key = (universe or "nifty100_plus_csv").strip().lower()
    cache_key = (universe_key, years_int, target_month, current_year)
    now = time.monotonic()
    with _OPPORTUNITIES_LOCK:
        cached = _OPPORTUNITIES_CACHE.get(cache_key)
        if cached and (now - cached[0]) < _SECTOR_ROTATION_TTL:
            return cached[1]

    raw_tickers = resolve_universe_tickers(universe_key)
    symbols = [normalize_ticker(t) for t in raw_tickers if t]
    symbols = list(dict.fromkeys(symbols))
    if not symbols:
        return {"error": f"No symbols found for universe '{universe}'"}

    histories = prefetch_histories(symbols, period=f"{years_int}y", max_workers=12)

    all_years_seen: set[int] = set()
    latest_dates: list[str] = []
    items: list[dict] = []

    for sym in symbols:
        hist = histories.get(sym)
        if hist is None or hist.empty or len(hist) < 60 or "Close" not in hist.columns:
            continue
        df = hist.dropna(subset=["Close"]).copy()
        if df.empty or len(df) < 60:
            continue

        closes = df["Close"].astype(float).values
        current_price = float(closes[-1])
        if not (math.isfinite(current_price) and current_price > 0):
            continue

        sma50 = float(np.mean(closes[-50:])) if len(closes) >= 50 else None
        sma200 = float(np.mean(closes[-200:])) if len(closes) >= 200 else None
        above_sma50 = bool(sma50 is not None and math.isfinite(sma50) and current_price >= sma50)
        above_sma200 = bool(sma200 is not None and math.isfinite(sma200) and current_price >= sma200)

        # Current-year YTD return
        ytd_summary = _extract_ytd_baseline(df, current_year)
        ytd_return_pct = ytd_summary["ytd_return_pct"] if ytd_summary else None

        df["Month"] = df.index.month
        df["Year"] = df.index.year

        monthly_returns_by_yr: dict[int, dict[int, float]] = defaultdict(dict)
        for yr in sorted(df["Year"].unique()):
            yr_int = int(yr)
            for m in (target_month, next_month, next2_month):
                m_df = df[(df["Year"] == yr) & (df["Month"] == m)]
                # Allow current live/partial month even with fewer sessions; require >5 bars for completed months
                min_bars = 1 if (yr_int == current_year and m == now_ist.month) else 5
                if len(m_df) < min_bars:
                    continue
                end_c = float(m_df["Close"].iloc[-1])
                if len(m_df) >= 2:
                    start_c = float(m_df["Close"].iloc[0])
                elif "Open" in m_df.columns and math.isfinite(float(m_df["Open"].iloc[0])) and float(m_df["Open"].iloc[0]) > 0:
                    start_c = float(m_df["Open"].iloc[0])
                else:
                    start_c = end_c
                if math.isfinite(start_c) and math.isfinite(end_c) and start_c > 0:
                    ret = float((end_c / start_c - 1) * 100)
                    if math.isfinite(ret):
                        monthly_returns_by_yr[m][yr_int] = round(ret, 2)
                        if m == target_month:
                            all_years_seen.add(yr_int)

        target_yr_map = monthly_returns_by_yr.get(target_month, {})
        if len(target_yr_map) < 2:
            continue

        target_vals = list(target_yr_map.values())
        avg_ret = round(float(np.mean(target_vals)), 2)
        win_count = sum(1 for v in target_vals if v > 0)
        win_rate = round(float(win_count / len(target_vals) * 100), 1)
        best_ret = round(float(max(target_vals)), 2)
        worst_ret = round(float(min(target_vals)), 2)

        next_vals = list(monthly_returns_by_yr.get(next_month, {}).values())
        next_avg = round(float(np.mean(next_vals)), 2) if next_vals else 0.0
        next_win = round(float(sum(1 for v in next_vals if v > 0) / len(next_vals) * 100), 1) if next_vals else 0.0

        next2_vals = list(monthly_returns_by_yr.get(next2_month, {}).values())
        next2_avg = round(float(np.mean(next2_vals)), 2) if next2_vals else 0.0

        outlook_3m_pct = round(avg_ret + next_avg + next2_avg, 2)

        if avg_ret > 1.0 and win_rate > 60.0:
            signal = "BULLISH"
        elif avg_ret < -1.0 and win_rate < 40.0:
            signal = "BEARISH"
        else:
            signal = "NEUTRAL"

        if (avg_ret >= 1.0 and win_rate > 60.0) or (avg_ret >= 2.0 and win_rate >= 60.0):
            action = "BUY_NOW"
        elif avg_ret >= -1.0 and next_avg >= 1.5 and next_win >= 60.0:
            action = "PRE_RALLY"
        elif avg_ret > 0 and win_rate >= 50.0:
            action = "WATCH"
        elif avg_ret < -1.0 and win_rate < 45.0:
            action = "AVOID"
        else:
            action = "NEUTRAL"

        buy_score = round(
            avg_ret * 2.0
            + (win_rate - 50.0) * 0.25
            + next_avg * 0.8
            + (2.0 if above_sma50 else -0.5)
            + (1.0 if above_sma200 else 0.0),
            2,
        )

        last_dt = str(df.index[-1])[:10]
        latest_dates.append(last_dt)

        items.append({
            "ticker": sym,
            "symbol": sym.replace(".NS", "").replace(".BO", ""),
            "current_price": round(current_price, 2),
            "ytd_return_pct": ytd_return_pct,
            "above_sma50": above_sma50,
            "above_sma200": above_sma200,
            "target_month": target_month,
            "month_name": MONTH_NAMES[target_month - 1],
            "avg_return_pct": avg_ret,
            "win_rate": win_rate,
            "win_count": win_count,
            "sample_years": len(target_vals),
            "best_return": best_ret,
            "worst_return": worst_ret,
            "current_year_return_pct": target_yr_map.get(current_year),
            "yearly_returns": {str(yr): target_yr_map[yr] for yr in sorted(target_yr_map.keys(), reverse=True)},
            "next_month": next_month,
            "next_month_name": MONTH_NAMES[next_month - 1],
            "next_month_avg_pct": next_avg,
            "next_month_win_rate": next_win,
            "outlook_3m_pct": outlook_3m_pct,
            "signal": signal,
            "action": action,
            "buy_score": buy_score,
        })

    years_list = sorted(all_years_seen, reverse=True)
    items.sort(
        key=lambda x: (
            0 if x["action"] == "BUY_NOW" else (1 if x["action"] == "PRE_RALLY" else (2 if x["action"] == "WATCH" else (3 if x["action"] == "NEUTRAL" else 4))),
            -x["buy_score"],
        )
    )

    buy_now = sorted(
        [x for x in items if x["action"] == "BUY_NOW"],
        key=lambda x: (-x["win_rate"], -x["avg_return_pct"], -x["buy_score"]),
    )
    pre_rally = sorted(
        [x for x in items if x["action"] == "PRE_RALLY"],
        key=lambda x: (-x["next_month_win_rate"], -x["next_month_avg_pct"]),
    )
    avoid = sorted(
        [x for x in items if x["action"] == "AVOID"],
        key=lambda x: (x["avg_return_pct"], x["win_rate"]),
    )

    payload = {
        "universe": universe_key,
        "universe_label": BUILTIN_LABELS.get(universe_key, universe_key.upper()),
        "total_scanned": len(items),
        "years_analyzed": years_int,
        "years_list": years_list,
        "current_year": int(current_year),
        "target_month": target_month,
        "target_month_name": MONTH_NAMES[target_month - 1],
        "next_month": next_month,
        "next_month_name": MONTH_NAMES[next_month - 1],
        "next2_month_name": MONTH_NAMES[next2_month - 1],
        "data_as_of": max(latest_dates) if latest_dates else None,
        "counts": {
            "buy_now": len(buy_now),
            "pre_rally": len(pre_rally),
            "watch": sum(1 for x in items if x["action"] == "WATCH"),
            "avoid": len(avoid),
            "total": len(items),
        },
        "buy_now": buy_now,
        "pre_rally": pre_rally,
        "avoid": avoid,
        "items": items,
    }

    if items:
        with _OPPORTUNITIES_LOCK:
            _OPPORTUNITIES_CACHE[cache_key] = (time.monotonic(), payload)
    return payload

