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
