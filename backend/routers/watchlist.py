"""Watchlist CRUD endpoints."""

from fastapi import APIRouter
from backend.models import WatchlistItem
from backend.db import get_watchlist, add_to_watchlist, remove_from_watchlist
from tradingagents.utils.ticker import normalize_ticker
from backend.market_cache import get_history_meta, is_nse_open
import yfinance as yf

router = APIRouter(prefix="/api/watchlist", tags=["watchlist"])


@router.get("")
def list_watchlist(live: bool = False):
    """Get all watchlist items with current prices and freshness metadata."""
    items = get_watchlist()
    enriched = []
    should_force = bool(live and is_nse_open())
    for item in items:
        ticker = item["ticker"]
        try:
            symbol = normalize_ticker(ticker)
            hist, meta = get_history_meta(symbol, period="1y", force_refresh=should_force)
            if not hist.empty:
                current = hist.iloc[-1]
                prev = hist.iloc[-2]["Close"] if len(hist) > 1 else current["Close"]
                price = float(current["Close"])
                change = price - float(prev)
                enriched.append({
                    **item,
                    "symbol": symbol,
                    "price": round(price, 2),
                    "change": round(change, 2),
                    "change_percent": round(change / float(prev) * 100, 2) if prev else 0,
                    "latest_bar": meta.get("latest_bar"),
                    "fetched_at": meta.get("fetched_at"),
                    "fetched_at_ist": meta.get("fetched_at_ist"),
                    "source": meta.get("source"),
                })
            else:
                enriched.append({**item, "symbol": symbol, "price": None, "change": None, "change_percent": None})
        except Exception:
            enriched.append({**item, "symbol": ticker, "price": None, "change": None, "change_percent": None})
    return enriched


@router.post("")
def add_watchlist_item(item: WatchlistItem):
    """Add a ticker to the watchlist."""
    symbol = normalize_ticker(item.ticker)
    # Get company name
    name = item.name
    if not name:
        try:
            t = yf.Ticker(symbol)
            name = t.info.get("shortName", item.ticker.upper())
        except Exception:
            name = item.ticker.upper()

    add_to_watchlist(item.ticker.upper(), item.exchange, name)
    return {"status": "added", "ticker": item.ticker.upper(), "name": name}


@router.delete("/{ticker}")
def delete_watchlist_item(ticker: str):
    """Remove a ticker from the watchlist."""
    remove_from_watchlist(ticker)
    return {"status": "removed", "ticker": ticker}
