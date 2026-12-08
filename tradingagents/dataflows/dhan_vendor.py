"""DhanHQ v2 DataFlow Vendor for TradingAgents LangGraph analysts.

Provides stock OHLCV, 24 technical indicators, Company Info fundamentals,
and sentiment-tagged News Headlines via DhanHQ v2 when configured.
"""

from __future__ import annotations

import json
from typing import Annotated

from backend.brokers.dhan import DhanApiError, dhan_ready, get_dhan_client


def _require_dhan():
    if not dhan_ready():
        raise DhanApiError("DhanHQ v2 not configured")
    return get_dhan_client()


def get_dhan_stock_data(
    symbol: Annotated[str, "ticker symbol of the company"],
    start_date: Annotated[str, "Start date in yyyy-mm-dd format"],
    end_date: Annotated[str, "End date in yyyy-mm-dd format"],
) -> str:
    client = _require_dhan()
    raw = client.fetch_historical_daily(symbol, from_date=start_date, to_date=end_date)
    df = client._raw_candles_to_df(raw)
    if df.empty:
        raise DhanApiError(f"No Dhan candles returned for {symbol}")
    header = f"# DhanHQ v2 Historical Data for {symbol} ({start_date} to {end_date})\n"
    return header + df.to_csv()


def get_dhan_indicators(
    symbol: Annotated[str, "ticker symbol of the company"],
    indicator: Annotated[str, "technical indicator name"] = "ALL",
    curr_date: Annotated[str, "current trading date yyyy-mm-dd"] = "",
    look_back_days: Annotated[int, "look back days"] = 30,
) -> str:
    client = _require_dhan()
    data = client.get_technical_indicators(symbol, timeframe="D")
    return f"## DhanHQ v2 Technical Indicators for {symbol} (indicator={indicator}):\n" + json.dumps(data, indent=2)


def get_dhan_fundamentals(
    ticker: Annotated[str, "ticker symbol"],
    curr_date: Annotated[str, "current date yyyy-mm-dd"] = "",
) -> str:
    client = _require_dhan()
    data = client.get_company_info(ticker, metrics=["CO", "RATIOS", "SHP"])
    return f"## DhanHQ v2 Company Info (Overview, Ratios, Shareholding) for {ticker}:\n" + json.dumps(data, indent=2)


def get_dhan_news(
    ticker: Annotated[str, "ticker symbol"],
    start_date: Annotated[str, "start date"] = "",
    end_date: Annotated[str, "end date"] = "",
) -> str:
    client = _require_dhan()
    data = client.get_news_headlines(limit=20, stock_symbols=[ticker])
    return f"## DhanHQ v2 Sentiment News Headlines for {ticker}:\n" + json.dumps(data, indent=2)


def get_dhan_global_news(
    curr_date: Annotated[str, "current date"] = "",
    look_back_days: Annotated[int, "look back days"] = 7,
    limit: Annotated[int, "max items"] = 15,
) -> str:
    client = _require_dhan()
    data = client.get_news_headlines(categories=["ALL", "MARKETS", "ECONOMY", "RBI", "FII_DII"], limit=min(50, limit))
    return "## DhanHQ v2 Market News Headlines:\n" + json.dumps(data, indent=2)
