"""AquaPro Unified MCP Server — Exposes technicals, protection, verdict, and Trading Floor tools."""

from __future__ import annotations

try:
    from mcp.server.mcpserver import MCPServer as _MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as _MCPServer  # type: ignore[attr-defined, no-redef]  # TODO: fix pre-existing mypy error

from aquapro.indicators import analyze_symbol_technicals
from aquapro.protection import PositionIntel, evaluate_protection
from aquapro.trading_floor import FloorAccount, run_floor_tick
from backend.db import ensure_db
from backend.market_cache import get_latest_price, normalize_yf_symbol

mcp = _MCPServer("aquapro")


@mcp.tool()
async def lookup_nse_price(symbol: str) -> float:
    """Lookup latest NSE/BSE share price via AquaPro shared market cache."""
    yf_sym = normalize_yf_symbol(symbol)
    price = get_latest_price(yf_sym)
    if price <= 0:
        raise ValueError(f"Symbol {symbol} ({yf_sym}) not found or price unavailable.")
    return price


@mcp.tool()
async def analyze_technicals(symbol: str, period: str = "6mo") -> dict:
    """Compute 20+ DEV_14/AquaPro indicators, reversal probability, and ATR targets."""
    return analyze_symbol_technicals(symbol, period=period)


@mcp.tool()
async def evaluate_capital_protection(
    symbol: str,
    avg_buy: float = 0.0,
    quantity: float = 0.0,
) -> dict:
    """Run the 8-Layer Capital-Protection decision engine for a stock or holding."""
    ensure_db()
    ind = analyze_symbol_technicals(symbol)
    price = ind.get("price", 0.0)
    intel = PositionIntel()
    pos = intel.classify(symbol, avg_buy, quantity, price)
    try:
        from backend.market_regime import get_current_regime
        market = get_current_regime() or {"regime": "SIDEWAYS"}
    except Exception:
        market = {"regime": "SIDEWAYS"}
    return {
        "position": pos,
        "decision": evaluate_protection(symbol, ind, pos, market),
        "technicals_summary": {
            "price": price,
            "score": ind.get("score"),
            "recommendation": ind.get("recommendation"),
            "reversal_prob": ind.get("reversal_prob"),
            "trade_plan": ind.get("trade_plan"),
        },
    }


@mcp.tool()
async def get_market_regime() -> dict:
    """Return current Nifty market regime (BULL / BEAR / SIDEWAYS / HIGH_VOL)."""
    from backend.market_regime import get_current_regime
    return get_current_regime()


@mcp.tool()
async def get_daily_verdict() -> dict:
    """Return today's synthesized GREEN/YELLOW/RED trading verdict."""
    ensure_db()
    from backend.daily_verdict import compute_daily_verdict
    return compute_daily_verdict()


@mcp.tool()
async def get_top_picks(universe: str = "nifty50") -> dict:
    """Run AquaPro's AI-free multi-signal stock recommender."""
    ensure_db()
    from backend.recommender import recommend
    return recommend(universe=universe)


@mcp.tool()
async def floor_get_accounts() -> list[dict]:
    """List all Trading Floor persona accounts, holdings, P&L, and OHLCV candles."""
    ensure_db()
    return [a.summary() for a in FloorAccount.list_all()]


@mcp.tool()
async def floor_buy_shares(account_name: str, symbol: str, quantity: int, rationale: str) -> dict:
    """Buy paper shares for a Trading Floor persona account."""
    ensure_db()
    return FloorAccount.get(account_name).buy_shares(symbol, quantity, rationale)


@mcp.tool()
async def floor_sell_shares(account_name: str, symbol: str, quantity: int, rationale: str) -> dict:
    """Sell paper shares for a Trading Floor persona account."""
    ensure_db()
    return FloorAccount.get(account_name).sell_shares(symbol, quantity, rationale)


@mcp.tool()
async def floor_run_tick(market_open: bool | None = None) -> dict:
    """Run one autonomous cycle across all Trading Floor personas."""
    ensure_db()
    return run_floor_tick(market_open=market_open)


@mcp.tool()
async def dhan_company_info(symbol: str, exchange_segment: str | None = None) -> dict:
    """Fetch DhanHQ v2 Company Info (overview, financial ratios, shareholding pattern)."""
    ensure_db()
    from backend.brokers._loop import maybe_await
    from backend.brokers.dhan import get_dhan_client
    return await maybe_await(get_dhan_client().get_company_info(symbol, exchange_segment=exchange_segment))


@mcp.tool()
async def dhan_technical_indicators(symbol: str, timeframe: str = "D") -> dict:
    """Fetch all 24 DhanHQ v2 server-computed technical indicators for a stock or index."""
    ensure_db()
    from backend.brokers._loop import maybe_await
    from backend.brokers.dhan import get_dhan_client
    return await maybe_await(get_dhan_client().get_technical_indicators(symbol, timeframe=timeframe))


@mcp.tool()
async def dhan_market_movers(
    exchange_segment: str = "NSE_EQ",
    instrument: str = "EQUITY",
    category: str = "PRICE_GAINERS",
    universe: str = "NIFTY_50",
    limit: int = 20,
) -> dict:
    """Fetch DhanHQ v2 Market Movers (Equity, Futures, Options, Commodity)."""
    ensure_db()
    from backend.brokers._loop import maybe_await
    from backend.brokers.dhan import get_dhan_client
    return await maybe_await(
        get_dhan_client().get_market_movers(
            exchange_segment=exchange_segment,
            instrument=instrument,
            category=category,
            universe=universe,
            limit=limit,
        )
    )


@mcp.tool()
async def dhan_news_headlines(
    categories: list[str] | None = None,
    universe: str | None = None,
    symbol: str | None = None,
    limit: int = 15,
) -> dict:
    """Fetch DhanHQ v2 News Headlines with sentiment tags (19 categories)."""
    ensure_db()
    from backend.brokers._loop import maybe_await
    from backend.brokers.dhan import get_dhan_client
    return await maybe_await(
        get_dhan_client().get_news_headlines(
            categories=categories,
            universe=universe,
            stock_symbols=[symbol] if symbol else None,
            limit=limit,
        )
    )


def main() -> None:
    ensure_db()
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
