"""Market data endpoints — stock quotes, charts, indicators, fundamentals, news."""

from functools import lru_cache
from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel
import yfinance as yf
from datetime import datetime, timedelta
from backend.market_cache import (
    get_data_freshness_report,
    get_history,
    get_history_meta,
    peek_history_meta,
    refresh_universe_data,
)
from tradingagents.utils.ticker import normalize_ticker

router = APIRouter(prefix="/api/market-data", tags=["market-data"])


class ChartIndicatorsRequest(BaseModel):
    candles: list[dict[str, Any]]
    indicators: list[dict[str, Any]]


@router.post("/indicators")
def compute_chart_indicator_lines(req: ChartIndicatorsRequest):
    """Compute chart overlay and oscillator series from AquaPro TechnicalEngine."""
    from aquapro.indicators import compute_chart_indicators

    return {"series": compute_chart_indicators(req.candles, req.indicators)}


@lru_cache(maxsize=256)
def _yahoo_nse_search(query: str) -> list:
    """Look up NSE-listed equities by name or ticker via Yahoo's search (same
    source as price data). Cached to limit repeated calls while typing."""
    search = yf.Search(query, max_results=10)
    results, seen = [], set()
    for quote in (search.quotes or []):
        if quote.get("quoteType") != "EQUITY":
            continue
        symbol = quote.get("symbol", "")
        # NSE only (matches the app's .NS default)
        if quote.get("exchange") != "NSI" and not symbol.endswith(".NS"):
            continue
        if not symbol or symbol in seen:
            continue
        seen.add(symbol)
        name = quote.get("longname") or quote.get("shortname") or symbol
        ticker = symbol[:-3] if symbol.endswith(".NS") else symbol
        results.append({"ticker": ticker, "name": name, "symbol": symbol, "score": 100})
    return results


@router.get("/search")
def search_stocks(q: str = Query("", description="Search query — ticker or company name")):
    """Typeahead search via Yahoo Finance — no local stock list, always current.

    Falls back to a small curated list only if the Yahoo lookup fails/offline.
    """
    query = q.strip()
    if not query:
        return []
    try:
        results = _yahoo_nse_search(query)
        if results:
            return results
    except Exception:
        pass
    from backend.stock_list import search_stocks as _search
    return _search(query)


@router.get("/quote/{ticker}")
def get_quote(ticker: str, force_refresh: bool = Query(False), include_info: bool = Query(False)):
    """Get real-time quote for a ticker with consistent OHLCV change & freshness metadata."""
    from tradingagents.utils.market_calendar import is_market_open

    symbol = normalize_ticker(ticker)
    hist, meta = get_history_meta(
        symbol,
        period="5d",
        interval="1d",
        force_refresh=bool(force_refresh or is_market_open()),
    )

    info: dict = {}
    if hist.empty or include_info:
        try:
            t = yf.Ticker(symbol)
            if include_info:
                info = t.info or {}
            if hist.empty:
                hist = t.history(period="5d")
        except Exception:
            pass

    if hist.empty:
        return {"error": f"No data found for {symbol}"}

    current = hist.iloc[-1]
    prev_close = float(hist.iloc[-2]["Close"]) if len(hist) > 1 else float(current["Close"])
    price = float(current["Close"])
    change = price - prev_close
    change_pct = (change / prev_close * 100) if prev_close else 0.0

    return {
        "ticker": symbol,
        "name": info.get("shortName", symbol),
        "price": round(price, 2),
        "change": round(change, 2),
        "change_percent": round(change_pct, 2),
        "volume": int(current.get("Volume", 0) or 0),
        "high": round(float(current["High"]), 2),
        "low": round(float(current["Low"]), 2),
        "open": round(float(current["Open"]), 2),
        "prev_close": round(prev_close, 2),
        "market_cap": info.get("marketCap"),
        "pe_ratio": info.get("trailingPE"),
        "fifty_two_week_high": info.get("fiftyTwoWeekHigh"),
        "fifty_two_week_low": info.get("fiftyTwoWeekLow"),
        "source": meta.get("source"),
        "fetched_at": meta.get("fetched_at"),
        "fetched_at_ist": meta.get("fetched_at_ist"),
        "latest_bar": meta.get("latest_bar"),
    }


@router.get("/chart/{ticker}")
def get_chart_data(
    ticker: str,
    period: str = Query("3mo", description="1d, 5d, 1mo, 3mo, 6mo, 1y, 2y"),
    interval: str = Query("1d", description="1m, 5m, 15m, 1h, 2h, 4h, 1d, 1wk"),
    force_refresh: bool = Query(False, description="Bypass cache and pull live OHLCV"),
):
    """Get OHLCV chart data for a ticker with freshness metadata."""
    from backend.market_cache import is_bar_forming

    symbol = normalize_ticker(ticker)
    iv = (interval or "1d").strip().lower()
    eff_period = period
    if iv in ("2h", "4h") and period in ("1d", "5d"):
        eff_period = "3mo"
    elif iv in ("2h", "4h") and period == "2y":
        eff_period = "1y"

    hist, meta = get_history_meta(symbol, period=eff_period, interval=iv, force_refresh=force_refresh)

    if hist.empty:
        return {"error": f"No data for {symbol}", "data": [], "freshness": meta}

    fmt_day = iv in ("1d", "1wk", "1mo")
    times = [idx.strftime("%Y-%m-%d") if fmt_day else idx.isoformat() for idx in hist.index]
    opens = hist["Open"].tolist()
    highs = hist["High"].tolist()
    lows = hist["Low"].tolist()
    closes = hist["Close"].tolist()
    vols = hist["Volume"].fillna(0).tolist()
    data = [
        {
            "time": ts,
            "open": round(float(o), 2),
            "high": round(float(h), 2),
            "low": round(float(l), 2),
            "close": round(float(c), 2),
            "volume": int(v),
        }
        for ts, o, h, l, c, v in zip(times, opens, highs, lows, closes, vols)
    ]

    bar_status = "FORMING" if is_bar_forming(hist.index[-1], iv) else "CLOSED"

    ob_info = {"primary": None, "zones": []}  # type: ignore[var-annotated]  # TODO: fix pre-existing mypy error
    try:
        from backend.orderblocks import locate_actionable_order_block

        # Evaluate actionable order blocks on closed candles only to prevent forming-bar flip-flops
        ob_slice = slice(None, -1) if (bar_status == "FORMING" and len(opens) > 25) else slice(None)
        ob_info = locate_actionable_order_block(
            opens=opens[ob_slice],
            highs=highs[ob_slice],
            lows=lows[ob_slice],
            closes=closes[ob_slice],
            volumes=vols[ob_slice],
            timestamps=hist.index[ob_slice],
            is_intraday=(iv in ("1m", "5m", "15m", "1h", "2h", "4h")),
        )
    except Exception:
        pass

    return {
        "ticker": symbol,
        "period": eff_period,
        "interval": iv,
        "bar_status": bar_status,
        "source": meta.get("source"),
        "fetched_at": meta.get("fetched_at"),
        "fetched_at_ist": meta.get("fetched_at_ist"),
        "latest_bar": meta.get("latest_bar"),
        "cache_hit": meta.get("cache_hit"),
        "is_stale_bar": meta.get("is_stale_bar"),
        "order_blocks": ob_info.get("zones", []),
        "primary_order_block": ob_info.get("primary"),
        "data": data,
    }


@router.get("/fundamentals/{ticker}")
async def get_fundamentals(ticker: str):
    """Get company fundamentals (DhanHQ v2 Company Info when configured, else yfinance)."""
    symbol = normalize_ticker(ticker)
    try:
        from backend.brokers._loop import maybe_await
        from backend.brokers.dhan import dhan_ready, get_dhan_client
        if dhan_ready():
            ci = await maybe_await(get_dhan_client().get_company_info(symbol))
            if isinstance(ci, dict) and ci:
                co = ci.get("companyInfo") or ci.get("co") or ci
                ratios = ci.get("ratios") or ci.get("RATIOS") or {}
                return {
                    "ticker": symbol,
                    "source": "dhan_v2",
                    "name": co.get("companyName") or co.get("name") or symbol,
                    "sector": co.get("sector"),
                    "industry": co.get("industry"),
                    "market_cap": ratios.get("marketCap") or co.get("marketCap"),
                    "pe_ratio": ratios.get("peRatio") or ratios.get("pe"),
                    "forward_pe": ratios.get("forwardPe"),
                    "pb_ratio": ratios.get("pbRatio") or ratios.get("pb"),
                    "dividend_yield": ratios.get("dividendYield"),
                    "eps": ratios.get("eps"),
                    "roe": ratios.get("roe"),
                    "debt_to_equity": ratios.get("debtToEquity"),
                    "revenue": ratios.get("revenue"),
                    "profit_margin": ratios.get("netProfitMargin") or ratios.get("profitMargin"),
                    "fifty_two_week_high": co.get("high52Week"),
                    "fifty_two_week_low": co.get("low52Week"),
                    "avg_volume": co.get("avgVolume"),
                    "beta": ratios.get("beta"),
                    "dhan_company_info": ci,
                }
    except Exception:
        pass

    t = yf.Ticker(symbol)
    info = t.info

    return {
        "ticker": symbol,
        "source": "yfinance",
        "name": info.get("shortName", symbol),
        "sector": info.get("sector"),
        "industry": info.get("industry"),
        "market_cap": info.get("marketCap"),
        "pe_ratio": info.get("trailingPE"),
        "forward_pe": info.get("forwardPE"),
        "pb_ratio": info.get("priceToBook"),
        "dividend_yield": info.get("dividendYield"),
        "eps": info.get("trailingEps"),
        "roe": info.get("returnOnEquity"),
        "debt_to_equity": info.get("debtToEquity"),
        "revenue": info.get("totalRevenue"),
        "profit_margin": info.get("profitMargins"),
        "fifty_two_week_high": info.get("fiftyTwoWeekHigh"),
        "fifty_two_week_low": info.get("fiftyTwoWeekLow"),
        "avg_volume": info.get("averageVolume"),
        "beta": info.get("beta"),
    }


@router.get("/news/{ticker}")
async def get_news(ticker: str, count: int = Query(10)):
    """Get latest news for a ticker (DhanHQ v2 News Headlines when configured, else yfinance)."""
    symbol = normalize_ticker(ticker)
    try:
        from backend.brokers._loop import maybe_await
        from backend.brokers.dhan import dhan_ready, get_dhan_client
        if dhan_ready():
            res = await maybe_await(get_dhan_client().get_news_headlines(stock_symbols=[symbol], limit=count))
            raw_items = res.get("data") or res.get("headlines") or (res if isinstance(res, list) else [])
            if raw_items:
                articles = [
                    {
                        "title": item.get("headline") or item.get("title") or "",
                        "summary": item.get("summary") or item.get("description") or "",
                        "publisher": item.get("source") or item.get("category") or "DhanHQ",
                        "url": item.get("url") or "",
                        "published_at": item.get("publishedAt") or item.get("timestamp") or "",
                        "sentiment": item.get("sentiment"),
                    }
                    for item in raw_items[:count]
                    if isinstance(item, dict)
                ]
                if articles:
                    return {"ticker": symbol, "source": "dhan_v2", "news": articles}
    except Exception:
        pass

    t = yf.Ticker(symbol)
    news = t.get_news(count=count)

    articles = []
    for article in (news or []):
        if "content" in article:
            content = article["content"]
            articles.append({
                "title": content.get("title", ""),
                "summary": content.get("summary", ""),
                "publisher": content.get("provider", {}).get("displayName", "Unknown"),
                "url": (content.get("canonicalUrl") or content.get("clickThroughUrl") or {}).get("url", ""),
                "published_at": content.get("pubDate", ""),
            })
        else:
            articles.append({
                "title": article.get("title", ""),
                "summary": "",
                "publisher": article.get("publisher", "Unknown"),
                "url": article.get("link", ""),
                "published_at": "",
            })

    return {"ticker": symbol, "source": "yfinance", "news": articles}


@router.get("/market-status")
def get_market_status(force_refresh: bool = Query(False)):
    """Get current Indian market status (NIFTY, BANKNIFTY, session) + freshness."""
    from tradingagents.utils.market_calendar import get_market_session, is_trading_day
    from backend.market_cache import expected_latest_trading_day

    nifty_hist, nifty_meta = get_history_meta("^NSEI", period="5d", force_refresh=force_refresh)
    banknifty_hist, bank_meta = get_history_meta("^NSEBANK", period="5d", force_refresh=force_refresh)

    def extract_quote(hist, meta):
        if hist.empty:
            return {"price": 0, "change": 0, "change_percent": 0, "latest_bar": None, "fetched_at": None}
        current = hist.iloc[-1]
        prev = hist.iloc[-2]["Close"] if len(hist) > 1 else current["Close"]
        price = float(current["Close"])
        change = price - float(prev)
        return {
            "price": round(price, 2),
            "change": round(change, 2),
            "change_percent": round(change / float(prev) * 100, 2) if prev else 0,
            "latest_bar": meta.get("latest_bar"),
            "fetched_at": meta.get("fetched_at"),
            "fetched_at_ist": meta.get("fetched_at_ist"),
            "source": meta.get("source"),
            "cache_hit": meta.get("cache_hit"),
        }

    return {
        "session": get_market_session(),
        "is_trading_day": is_trading_day(),
        "expected_trading_date": expected_latest_trading_day().isoformat(),
        "data_refreshed_at": nifty_meta.get("fetched_at") or bank_meta.get("fetched_at"),
        "data_refreshed_at_ist": nifty_meta.get("fetched_at_ist") or bank_meta.get("fetched_at_ist"),
        "nifty": extract_quote(nifty_hist, nifty_meta),
        "banknifty": extract_quote(banknifty_hist, bank_meta),
    }


@router.get("/freshness")
def market_data_freshness(
    universe: str = Query("nifty100", description="nifty50, nifty100, or bse250"),
    period: str = Query("1y", description="Cached OHLCV period"),
    interval: str = Query("1d", description="Candle timeframe: 1d, 1h, 2h, or 4h"),
):
    """Inspect cache timestamps, source breakdown, and missing/stale symbol coverage."""
    import os
    from backend.market_cache import record_active_watch

    iv = (interval or "1d").strip().lower()
    eff_period = "6mo" if (iv in ("1h", "2h", "4h") and period == "1y") else period
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        try:
            record_active_watch(universe, iv, period=eff_period, wake_if_needed=True)
        except Exception:
            pass
    return get_data_freshness_report(universe=universe, period=eff_period, interval=iv)


@router.post("/refresh-all")
def market_data_refresh_all(
    universe: str = Query("nifty100", description="nifty50, nifty100, or bse250"),
    period: str = Query("1y", description="OHLCV period to pull"),
    force_refresh: bool = Query(True, description="Force bypass of cached frames"),
    interval: str = Query("1d", description="Candle timeframe: 1d, 1h, 2h, or 4h"),
):
    """Explicitly pull fresh OHLCV data for ALL symbols in a universe."""
    iv = (interval or "1d").strip().lower()
    eff_period = "6mo" if (iv in ("1h", "2h", "4h") and period == "1y") else period
    return refresh_universe_data(universe=universe, period=eff_period, force_refresh=force_refresh, interval=iv)
