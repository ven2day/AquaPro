"""Local position tracking with explicit, read-only DhanHQ v2 & Zerodha Kite synchronization."""

from datetime import datetime, timezone
from threading import Lock
from typing import Any

from backend.db import (
    delete_position,
    get_db,
    get_position,
    get_setting,
    list_positions,
    replace_kite_positions,
    set_setting,
    upsert_position,
)

POSITIONS_LAST_SYNC = "dhan_positions_last_sync_at"
KITE_POSITIONS_LAST_SYNC = "kite_positions_last_sync_at"
PRICES_LAST_REFRESH = "portfolio_prices_last_refresh_at"
_SYNC_LOCK = Lock()


class PositionsError(RuntimeError):
    """Raised for invalid manual position input."""


def _num(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _derived(quantity: float, average_price: float, last_price: float) -> dict:
    invested = quantity * average_price
    current = quantity * last_price
    pnl = current - invested
    return {
        "invested_value": round(invested, 2), "current_value": round(current, 2),
        "pnl": round(pnl, 2), "pnl_pct": round(pnl / invested * 100, 2) if invested else 0.0,
    }


def get_positions_view() -> dict:
    """Return stored local and synced positions without making external network calls."""
    positions = list_positions()
    total_invested = round(sum(_num(row.get("invested_value")) for row in positions), 2)
    total_current = round(sum(_num(row.get("current_value")) for row in positions), 2)
    total_pnl = round(sum(_num(row.get("pnl")) for row in positions), 2)
    total_day_pnl = round(sum(_num(row.get("day_change")) * _num(row.get("quantity")) for row in positions), 2)
    enriched = [{**row, "allocation_pct": round(_num(row.get("current_value")) / total_current * 100, 2)
                 if total_current else 0.0} for row in positions]
    manual_count = sum(row.get("source") == "manual" for row in positions)
    dhan_count = sum(row.get("source") == "dhan" for row in positions)
    kite_count = sum(row.get("source") == "kite" for row in positions)
    active_sources = [name for name, cnt in (("manual", manual_count), ("dhan", dhan_count), ("kite", kite_count)) if cnt > 0]
    source_mode = active_sources[0] if len(active_sources) == 1 else "mixed" if active_sources else "empty"

    dhan_last_sync = get_setting(POSITIONS_LAST_SYNC)
    kite_last_sync = get_setting(KITE_POSITIONS_LAST_SYNC)
    prices_last_refresh = get_setting(PRICES_LAST_REFRESH)
    sync_candidates = [ts for ts in (dhan_last_sync, kite_last_sync, prices_last_refresh) if ts]
    last_sync = max(sync_candidates) if sync_candidates else None

    return {
        "positions": enriched,
        "count": len(enriched),
        "last_sync": last_sync,
        "dhan_last_sync": dhan_last_sync,
        "kite_last_sync": kite_last_sync,
        "prices_last_refresh": prices_last_refresh,
        "source_mode": source_mode,
        "summary": {
            "total_positions": len(enriched),
            "total_invested": total_invested,
            "total_current": total_current,
            "total_pnl": total_pnl,
            "total_pnl_pct": round(total_pnl / total_invested * 100, 2) if total_invested else 0.0,
            "total_day_pnl": total_day_pnl,
            "day_pnl_pct": round(total_day_pnl / (total_current - total_day_pnl) * 100, 2)
            if total_current - total_day_pnl else 0.0,
            "manual_count": manual_count,
            "dhan_count": dhan_count,
            "kite_count": kite_count,
        },
    }


def positions_are_current(view: dict) -> bool:
    """Manual and broker-synced local positions are always available for review."""
    return bool(view.get("positions"))


def save_manual_position(data: dict) -> dict:
    symbol = (data.get("tradingsymbol") or "").strip().upper()
    if not symbol:
        raise PositionsError("Symbol is required")
    quantity = _num(data.get("quantity"))
    average_price = _num(data.get("average_price"))
    if quantity <= 0:
        raise PositionsError("Quantity must be greater than zero")
    if average_price <= 0:
        raise PositionsError("Average price must be greater than zero")
    last_price = _num(data.get("last_price")) or average_price
    row = {
        "tradingsymbol": symbol, "exchange": (data.get("exchange") or "NSE").strip().upper(),
        "isin": data.get("isin"), "product": data.get("product") or "CNC", "quantity": quantity,
        "t1_quantity": 0, "average_price": round(average_price, 2), "last_price": round(last_price, 2),
        "close_price": round(last_price, 2), "day_change": 0.0, "day_change_pct": 0.0,
        "source": "manual", "notes": (data.get("notes") or "").strip() or None,
        **_derived(quantity, average_price, last_price),
    }
    upsert_position(row)
    return row


def update_position_fields(tradingsymbol: str, exchange: str, data: dict) -> dict:
    existing = get_position(tradingsymbol, exchange)
    if not existing:
        raise PositionsError(f"Position {tradingsymbol} ({exchange}) not found")
    quantity = _num(data.get("quantity", existing["quantity"]))
    average_price = _num(data.get("average_price", existing["average_price"]))
    if quantity <= 0 or average_price <= 0:
        raise PositionsError("Quantity and average price must be greater than zero")
    last_price = _num(data.get("last_price")) or _num(existing.get("last_price")) or average_price
    merged = {**existing, "quantity": quantity, "average_price": round(average_price, 2),
              "last_price": round(last_price, 2),
              "notes": data.get("notes") if data.get("notes") is not None else existing.get("notes"),
              **_derived(quantity, average_price, last_price)}
    upsert_position(merged)
    return merged


def sync_positions_from_dhan() -> dict:
    """Fetch and apply read-only DhanHQ v2 holdings without touching manual positions."""
    from backend.brokers._loop import run_sync
    from backend.brokers.dhan import get_dhan_client

    with _SYNC_LOCK:
        holdings = run_sync(get_dhan_client().get_holdings())
        normalized = []
        for h in holdings:
            sym = (h.get("tradingSymbol") or "").strip().upper()
            qty = _num(h.get("totalQty") or h.get("dpQty") or h.get("availableQty"))
            avg = _num(h.get("avgCostPrice"))
            last = _num(h.get("lastTradedPrice")) or avg
            if not sym or qty <= 0:
                continue
            exch = "BSE" if "BSE" in str(h.get("exchange") or "").upper() else "NSE"
            normalized.append({
                "tradingsymbol": sym,
                "exchange": exch,
                "isin": h.get("isin"),
                "product": "CNC",
                "quantity": qty,
                "t1_quantity": _num(h.get("t1Qty")),
                "average_price": round(avg, 2),
                "last_price": round(last, 2),
                "close_price": round(last, 2),
                "day_change": 0.0,
                "day_change_pct": 0.0,
                "source": "dhan",
                "notes": "Synced from DhanHQ v2",
                **_derived(qty, avg, last),
            })
        with get_db() as conn:
            conn.execute("DELETE FROM positions WHERE source = 'dhan'")
        for row in normalized:
            upsert_position(row)
        synced_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        set_setting("dhan_positions_last_sync_at", synced_at)
        return {"status": "synced", "synced_at": synced_at, "synced_count": len(normalized), "summary": get_positions_view()["summary"]}


def sync_positions_from_kite() -> dict:
    """Fetch and apply read-only Zerodha Kite Connect v3 holdings without deleting manual positions."""
    from backend.brokers._loop import run_sync
    from backend.brokers.kite import get_kite_client

    with _SYNC_LOCK:
        holdings = run_sync(get_kite_client().get_holdings())
        merged_by_key: dict[tuple[str, str], dict] = {}
        for h in holdings:
            sym = (h.get("tradingsymbol") or "").strip().upper()
            settled_qty = _num(h.get("quantity"))
            t1_qty = _num(h.get("t1_quantity"))
            qty = settled_qty + t1_qty
            if qty <= 0:
                qty = _num(h.get("authorised_quantity"))
            avg = _num(h.get("average_price"))
            last = _num(h.get("last_price")) or avg
            close_p = _num(h.get("close_price")) or last
            if not sym or qty <= 0:
                continue
            exch = "BSE" if "BSE" in str(h.get("exchange") or "").upper() else "NSE"
            day_chg = _num(h.get("day_change")) if h.get("day_change") is not None else round(last - close_p, 2)
            day_pct = _num(h.get("day_change_percentage") if h.get("day_change_percentage") is not None else h.get("day_change_pct"))
            key = (sym, exch)
            if key in merged_by_key:
                prev = merged_by_key[key]
                tot_qty = prev["quantity"] + qty
                w_avg = ((prev["quantity"] * prev["average_price"]) + (qty * avg)) / tot_qty if tot_qty else avg
                merged_by_key[key] = {
                    **prev,
                    "quantity": tot_qty,
                    "t1_quantity": prev["t1_quantity"] + t1_qty,
                    "average_price": round(w_avg, 2),
                    "last_price": round(last, 2),
                    "close_price": round(close_p, 2),
                    "day_change": round(day_chg, 2),
                    "day_change_pct": round(day_pct, 2),
                    **_derived(tot_qty, w_avg, last),
                }
            else:
                merged_by_key[key] = {
                    "tradingsymbol": sym,
                    "exchange": exch,
                    "isin": h.get("isin"),
                    "product": (h.get("product") or "CNC").strip().upper(),
                    "quantity": qty,
                    "t1_quantity": t1_qty,
                    "average_price": round(avg, 2),
                    "last_price": round(last, 2),
                    "close_price": round(close_p, 2),
                    "day_change": round(day_chg, 2),
                    "day_change_pct": round(day_pct, 2),
                    "source": "kite",
                    "notes": "Synced from Zerodha Kite (read-only)",
                    **_derived(qty, avg, last),
                }

        normalized = list(merged_by_key.values())
        stats = replace_kite_positions(normalized)
        synced_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        set_setting(KITE_POSITIONS_LAST_SYNC, synced_at)
        return {
            "status": "synced",
            "broker": "kite",
            "synced_at": synced_at,
            "synced_count": len(normalized),
            "stats": stats,
            "summary": get_positions_view()["summary"],
        }


def remove_position(tradingsymbol: str, exchange: str = "NSE") -> bool:
    return delete_position(tradingsymbol, exchange)


def refresh_stored_positions_prices(
    force: bool = False,
    sources: tuple[str, ...] | None = None,
) -> dict:
    """Update live LTP, day change, and P&L for stored positions using market data (no Kite login needed)."""
    from backend.market_cache import prefetch_histories

    rows = list_positions()
    if sources:
        allowed = {s.lower() for s in sources}
        rows = [r for r in rows if str(r.get("source") or "").lower() in allowed]
    if not rows:
        return {"status": "empty", "updated_count": 0, "refreshed_at": None}

    ticker_map: dict[tuple[str, str], str] = {}
    for r in rows:
        sym = str(r.get("tradingsymbol") or "").strip().upper()
        exch = str(r.get("exchange") or "NSE").strip().upper()
        if not sym:
            continue
        suffix = ".BO" if exch == "BSE" else ".NS"
        ticker_map[(sym, exch)] = f"{sym}{suffix}"

    frames = prefetch_histories(
        list(set(ticker_map.values())),
        period="5d",
        interval="1d",
        ttl_seconds=(60 if force else None),
        max_workers=6,
        force_refresh=force,
    )

    updated = 0
    with _SYNC_LOCK:
        for r in rows:
            sym = str(r.get("tradingsymbol") or "").strip().upper()
            exch = str(r.get("exchange") or "NSE").strip().upper()
            yf_sym = ticker_map.get((sym, exch))
            df = frames.get(yf_sym) if yf_sym else None
            if df is None or getattr(df, "empty", True) or "Close" not in df.columns:
                continue
            closes = df["Close"].dropna()
            if closes.empty:
                continue
            last_price = round(float(closes.iloc[-1]), 2)
            if last_price <= 0:
                continue
            prev_close = round(float(closes.iloc[-2]), 2) if len(closes) >= 2 else round(_num(r.get("close_price")) or last_price, 2)
            day_change = round(last_price - prev_close, 2)
            day_change_pct = round((day_change / prev_close) * 100, 2) if prev_close > 0 else 0.0
            qty = _num(r.get("quantity"))
            avg = _num(r.get("average_price"))
            upsert_position(
                {
                    **r,
                    "last_price": last_price,
                    "close_price": prev_close,
                    "day_change": day_change,
                    "day_change_pct": day_change_pct,
                    **_derived(qty, avg, last_price),
                }
            )
            updated += 1

    refreshed_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if updated > 0:
        set_setting(PRICES_LAST_REFRESH, refreshed_at)
    return {"status": "refreshed", "updated_count": updated, "refreshed_at": refreshed_at}


def auto_refresh_portfolio(force_prices: bool = False) -> dict:
    """Best-effort automatic portfolio sync: active brokers first, then live market prices for all remaining rows."""
    from backend.brokers.dhan import dhan_ready
    from backend.brokers.kite_config import is_kite_token_known_invalid, is_kite_configured

    dhan_synced = False
    kite_synced = False
    synced_sources: list[str] = []

    if dhan_ready():
        try:
            sync_positions_from_dhan()
            dhan_synced = True
            synced_sources.append("dhan")
        except Exception:
            pass

    if is_kite_configured() and not is_kite_token_known_invalid()[0]:
        try:
            sync_positions_from_kite()
            kite_synced = True
            synced_sources.append("kite")
        except Exception:
            pass

    # Refresh prices via market cache / Dhan quotes for any stored positions not just synced from their broker
    all_rows = list_positions()
    remaining_sources = tuple({str(r.get("source") or "manual").lower() for r in all_rows} - set(synced_sources))
    price_res = {"updated_count": 0}
    if remaining_sources or force_prices:
        target_sources = remaining_sources if remaining_sources and not force_prices else None
        if target_sources or all_rows:
            price_res = refresh_stored_positions_prices(force=force_prices, sources=target_sources)

    return {
        "dhan_synced": dhan_synced,
        "kite_synced": kite_synced,
        "prices_updated": int(price_res.get("updated_count") or 0),
        "view": get_positions_view(),
    }
