"""Persistent custom stock universes (CSV / symbol lists) merged with built-in NSE/BSE universes."""

from __future__ import annotations

import csv
import io
import json
import os
import re
from typing import Any

from backend.db import ensure_db, get_db
from backend.sector_catalog import (
    ALL_CSV_SECTORS_SLUG,
    NSE_CSV_SECTORS,
    TICKER_ALIASES,
    get_sector_universes_map,
)

COMBINED_NIFTY100_CSV_SLUG = "nifty100_plus_csv"
UNIFIED_MASTER_SLUG = "unified"

BUILTIN_LABELS: dict[str, str] = {
    UNIFIED_MASTER_SLUG: "Unified (All Equities)",
    COMBINED_NIFTY100_CSV_SLUG: "NIFTY 100 + My CSV",
    "nifty100": "NIFTY 100",
    "nifty50": "NIFTY 50",
    ALL_CSV_SECTORS_SLUG: "All 15 CSV Sectors",
    **{slug: f"Sector: {meta['short_name']}" for slug, meta in NSE_CSV_SECTORS.items()},
}
_RESERVED_BUILTIN_SLUGS = {
    "nifty50",
    "nifty100",
    "bse250",
    UNIFIED_MASTER_SLUG,
    COMBINED_NIFTY100_CSV_SLUG,
    ALL_CSV_SECTORS_SLUG,
    *NSE_CSV_SECTORS.keys(),
}

_SYMBOL_RE = re.compile(r"^[A-Z0-9&_-]{1,20}$")
_SKIP_HEADER_WORDS = {
    "SYMBOL",
    "TICKER",
    "TRADINGSYMBOL",
    "TRADING_SYMBOL",
    "NSE",
    "NSE_SYMBOL",
    "STOCK",
    "COMPANY",
    "COMPANY NAME",
    "NAME",
    "SERIES",
    "ISIN",
    "INDEX",
}
_PREFERRED_HEADERS = ("symbol", "ticker", "tradingsymbol", "trading_symbol", "nse_symbol", "stock")


def _slugify(name: str) -> str:
    raw = re.sub(r"[^a-z0-9_-]+", "_", (name or "").strip().lower()).strip("_")
    if not raw:
        raw = "custom_watchlist"
    if raw in _RESERVED_BUILTIN_SLUGS:
        raw = f"custom_{raw}"
    return raw[:48]


def _clean_symbol_token(raw: str) -> str | None:
    s = (raw or "").strip().upper()
    if not s or s in _SKIP_HEADER_WORDS:
        return None
    if s.startswith("NSE:") or s.startswith("NSE/"):
        s = s[4:]
    elif s.startswith("BSE:") or s.startswith("BSE/"):
        s = s[4:]
    if s.endswith(".NS") or s.endswith(".BO"):
        s = s[:-3]
    s = s.strip()
    if not s or s in _SKIP_HEADER_WORDS:
        return None
    s = TICKER_ALIASES.get(s, s)
    if not _SYMBOL_RE.match(s):
        return None
    return s


def parse_csv_symbols(csv_text: str, max_symbols: int = 1500) -> list[str]:
    """Parse NSE/BSE ticker symbols from CSV content or plain newline/comma lists.

    Supports Screener.in, NSE India, TradingView, Kite/Dhan exports, or simple
    newline/comma separated ticker files.
    """
    text = (csv_text or "").replace("\ufeff", "").strip()
    if not text:
        return []

    symbols: list[str] = []
    seen: set[str] = set()

    def _add(tok: str) -> None:
        cleaned = _clean_symbol_token(tok)
        if cleaned and cleaned not in seen and len(symbols) < max_symbols:
            seen.add(cleaned)
            symbols.append(cleaned)

    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return []

    sample = "\n".join(lines[:5])
    # Try DictReader when a structured header row exists
    if "," in sample or "\t" in sample:
        delimiter = "\t" if ("\t" in lines[0] and "," not in lines[0]) else ","
        rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
        if rows:
            headers = [h.strip().lower().replace(" ", "_") for h in rows[0]]
            col_idx = None
            for pref in _PREFERRED_HEADERS:
                if pref in headers:
                    col_idx = headers.index(pref)
                    break
            if col_idx is not None and len(rows) > 1:
                for row in rows[1:]:
                    if col_idx < len(row):
                        _add(row[col_idx])
                if symbols:
                    return symbols

            # No named Symbol header: scan cells (prefer first valid ticker per row or all comma tokens)
            for row in rows:
                for cell in row:
                    _add(cell)
            if symbols:
                return symbols

    # Plain whitespace/newline/semicolon/comma separated
    for token in re.split(r"[\s,;]+", text):
        _add(token)
    return symbols


def list_custom_universes() -> list[dict[str, Any]]:
    ensure_db()
    with get_db() as conn:
        rows = conn.execute(
            "SELECT slug, label, symbols_json, symbol_count, created_at, updated_at FROM custom_universes ORDER BY updated_at DESC, slug ASC"
        ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        try:
            syms = json.loads(r["symbols_json"])
        except Exception:
            syms = []
        out.append(
            {
                "slug": r["slug"],
                "label": r["label"],
                "symbols": syms,
                "count": len(syms),
                "sample": syms[:5],
                "is_custom": True,
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            }
        )
    return out


def validate_csv_symbols(csv_text: str) -> dict[str, Any]:
    """Parse CSV symbols and verify each against DhanHQ instrument master."""
    parsed = parse_csv_symbols(csv_text)
    if not parsed:
        return {"symbols": [], "count": 0, "valid_count": 0, "invalid": [], "items": []}

    items: list[dict[str, Any]] = []
    invalid: list[str] = []
    valid_count = 0
    try:
        from backend.brokers.dhan_instruments import resolve_instrument
    except Exception:
        resolve_instrument = None  # type: ignore[assignment]

    for sym in parsed:
        inst = None
        if resolve_instrument is not None:
            try:
                inst = resolve_instrument(sym)
            except Exception:
                inst = None
        matched = inst is not None
        if matched:
            valid_count += 1
        else:
            invalid.append(sym)
        items.append(
            {
                "symbol": sym,
                "valid": matched,
                "dhan_symbol": getattr(inst, "symbol", sym) if inst else None,
                "name": getattr(inst, "display_name", None) if inst else None,
            }
        )

    return {
        "symbols": parsed,
        "count": len(parsed),
        "valid_count": valid_count,
        "invalid": invalid,
        "items": items,
    }


def save_custom_universe(
    name: str,
    csv_text: str | None = None,
    symbols: list[str] | None = None,
    slug: str | None = None,
) -> dict[str, Any]:
    ensure_db()
    clean_label = (name or "").strip() or "My CSV Universe"
    target_slug = _slugify(slug) if slug and slug.strip() else _slugify(clean_label)

    parsed: list[str] = []
    if symbols:
        parsed = parse_csv_symbols(",".join(symbols))
    elif csv_text:
        parsed = parse_csv_symbols(csv_text)

    if not parsed:
        raise ValueError("No valid NSE/BSE ticker symbols found in CSV. Include a 'Symbol' column or comma/newline tickers like RELIANCE, TCS.")

    with get_db() as conn:
        conn.execute(
            """INSERT INTO custom_universes (slug, label, symbols_json, symbol_count, updated_at)
               VALUES (?, ?, ?, ?, datetime('now'))
               ON CONFLICT(slug) DO UPDATE SET
                   label = excluded.label,
                   symbols_json = excluded.symbols_json,
                   symbol_count = excluded.symbol_count,
                   updated_at = datetime('now')""",
            (target_slug, clean_label, json.dumps(parsed), len(parsed)),
        )

    try:
        from backend.fast_store import fast_invalidate

        for u_slug in (target_slug, COMBINED_NIFTY100_CSV_SLUG):
            fast_invalidate(f"recommend:{u_slug}")
            fast_invalidate(f"swing:top_setups:{u_slug}:")
            fast_invalidate(f"cyclical:opp:v2:{u_slug}:")
            fast_invalidate(f"swing_movers:v1:{u_slug}")
        fast_invalidate("daily_verdict")
    except Exception:
        pass
    try:
        from backend.cyclical import invalidate_universe_cache

        invalidate_universe_cache(target_slug)
        invalidate_universe_cache(COMBINED_NIFTY100_CSV_SLUG)
    except Exception:
        pass
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        try:
            from backend.market_cache import record_active_watch

            record_active_watch(target_slug, interval="1d", period="1y", wake_if_needed=True)
        except Exception:
            pass
    return {
        "ok": True,
        "slug": target_slug,
        "label": clean_label,
        "count": len(parsed),
        "sample": parsed[:5],
        "symbols": parsed,
        "is_custom": True,
    }


def delete_custom_universe(slug: str) -> dict[str, Any]:
    ensure_db()
    key = (slug or "").strip().lower()
    if key in _RESERVED_BUILTIN_SLUGS:
        raise ValueError("Built-in universes cannot be deleted")
    with get_db() as conn:
        cur = conn.execute("DELETE FROM custom_universes WHERE slug = ?", (key,))
        if cur.rowcount == 0:
            return {"ok": False, "error": "Custom universe not found"}
    try:
        from backend.fast_store import fast_invalidate

        for u_slug in (key, COMBINED_NIFTY100_CSV_SLUG):
            fast_invalidate(f"recommend:{u_slug}")
            fast_invalidate(f"swing:top_setups:{u_slug}:")
            fast_invalidate(f"cyclical:opp:v2:{u_slug}:")
            fast_invalidate(f"swing_movers:v1:{u_slug}")
        fast_invalidate("daily_verdict")
    except Exception:
        pass
    try:
        from backend.cyclical import invalidate_universe_cache

        invalidate_universe_cache(key)
        invalidate_universe_cache(COMBINED_NIFTY100_CSV_SLUG)
    except Exception:
        pass
    try:
        from backend.market_cache import purge_universe_cache

        purge_universe_cache(key)
    except Exception:
        pass
    try:
        from backend.db import get_setting, set_setting

        raw_cfg = get_setting("auto_scan_config")
        if raw_cfg:
            parsed_cfg = json.loads(raw_cfg)
            if isinstance(parsed_cfg, dict) and str(parsed_cfg.get("universe") or "").strip().lower() == key:
                parsed_cfg["universe"] = COMBINED_NIFTY100_CSV_SLUG
                set_setting("auto_scan_config", json.dumps(parsed_cfg))
    except Exception:
        pass
    return {"ok": True, "slug": key}


def get_symbol_provenance(base_universes: dict[str, list[str]] | None = None) -> dict[str, Any]:
    """Return deduplicated membership lookup sets across NIFTY 50, NIFTY 100, 619 NSE CSV, and My CSV."""
    if base_universes is None:
        from backend.scanner import UNIVERSES as _BUILTIN_MAP

        base_map = _BUILTIN_MAP
    else:
        base_map = base_universes

    from backend.sector_catalog import build_ticker_to_sector_map

    nifty50_list = [str(s).strip().upper() for s in (base_map.get("nifty50") or []) if str(s).strip()]
    nifty50_set = set(nifty50_list)
    nifty100_list = [str(s).strip().upper() for s in (base_map.get("nifty100") or nifty50_list) if str(s).strip()]
    nifty100_set = set(nifty100_list)

    sector_map = get_sector_universes_map()
    sector619_list = [str(s).strip().upper() for s in (sector_map.get(ALL_CSV_SECTORS_SLUG) or []) if str(s).strip()]
    sector619_set = set(sector619_list)
    ticker_to_sector = build_ticker_to_sector_map()

    custom_items = list_custom_universes()
    custom_symbol_to_lists: dict[str, list[str]] = {}
    custom_symbols_ordered: list[str] = []
    seen_custom: set[str] = set()

    for item in custom_items:
        lbl = str(item.get("label") or item.get("slug") or "My CSV")
        for raw_sym in item.get("symbols") or []:
            sym = _clean_symbol_token(str(raw_sym)) or str(raw_sym).strip().upper()
            if not sym:
                continue
            custom_symbol_to_lists.setdefault(sym, [])
            if lbl not in custom_symbol_to_lists[sym]:
                custom_symbol_to_lists[sym].append(lbl)
            if sym not in seen_custom:
                seen_custom.add(sym)
                custom_symbols_ordered.append(sym)

    unified_symbols = list(
        dict.fromkeys([*nifty50_list, *nifty100_list, *custom_symbols_ordered, *sector619_list])
    )

    return {
        "nifty50_list": nifty50_list,
        "nifty50_set": nifty50_set,
        "nifty100_list": nifty100_list,
        "nifty100_set": nifty100_set,
        "sector619_list": sector619_list,
        "sector619_set": sector619_set,
        "ticker_to_sector": ticker_to_sector,
        "custom_items": custom_items,
        "custom_symbol_to_lists": custom_symbol_to_lists,
        "custom_symbols_ordered": custom_symbols_ordered,
        "custom_lists_count": len(custom_items),
        "unified_symbols": unified_symbols,
    }


def get_all_universes(base_universes: dict[str, list[str]] | None = None) -> dict[str, list[str]]:
    if base_universes is None:
        from backend.scanner import UNIVERSES as _BUILTIN_MAP

        raw_base = {k: list(v) for k, v in _BUILTIN_MAP.items()}
    else:
        raw_base = {k: list(v) for k, v in base_universes.items()}

    prov = get_symbol_provenance(base_universes=raw_base)
    combined_symbols = list(dict.fromkeys([*prov["nifty100_list"], *prov["custom_symbols_ordered"]]))

    # Order cleanly: NIFTY 100 + My CSV, Unified Master, NIFTY 100, NIFTY 50, custom CSVs, sector CSVs
    merged: dict[str, list[str]] = {
        COMBINED_NIFTY100_CSV_SLUG: combined_symbols,
        UNIFIED_MASTER_SLUG: list(prov["unified_symbols"]),
    }
    for builtin_key in ("nifty100", "nifty50"):
        if builtin_key in raw_base:
            merged[builtin_key] = list(dict.fromkeys(raw_base[builtin_key]))

    for item in prov["custom_items"]:
        if item["symbols"]:
            merged[item["slug"]] = list(item["symbols"])

    sector_map = get_sector_universes_map()
    if ALL_CSV_SECTORS_SLUG in sector_map:
        merged[ALL_CSV_SECTORS_SLUG] = list(sector_map[ALL_CSV_SECTORS_SLUG])
    for sec_slug, sec_syms in sector_map.items():
        if sec_slug != ALL_CSV_SECTORS_SLUG:
            merged[sec_slug] = list(sec_syms)

    for k, v in raw_base.items():
        if k not in merged:
            merged[k] = list(v)
    return merged


def canonicalize_universe_slug(
    universe: str,
    base_universes: dict[str, list[str]] | None = None,
    default_key: str = "nifty100",
) -> str:
    merged = get_all_universes(base_universes=base_universes)
    key = (universe or default_key).strip().lower()
    if key in merged:
        return key
    if default_key in merged:
        return default_key
    return "nifty50" if "nifty50" in merged else next(iter(merged.keys()), default_key)


def resolve_universe_tickers(
    universe: str,
    base_universes: dict[str, list[str]] | None = None,
    default_key: str = "nifty100",
) -> list[str]:
    merged = get_all_universes(base_universes=base_universes)
    key = (universe or default_key).strip().lower()
    if key in merged:
        return merged[key]
    return merged.get(default_key, merged.get("nifty50", []))


def list_universe_metadata(base_universes: dict[str, list[str]] | None = None) -> dict[str, Any]:
    prov = get_symbol_provenance(base_universes=base_universes)
    merged = get_all_universes(base_universes=base_universes)
    custom_map = {c["slug"]: c for c in prov["custom_items"]}

    legacy_dict: dict[str, Any] = {}
    items: list[dict[str, Any]] = []
    builtin_items: list[dict[str, Any]] = []
    custom_items_meta: list[dict[str, Any]] = []
    sector_items_meta: list[dict[str, Any]] = []

    for slug, stocks in merged.items():
        if slug == "bse250":
            continue
        c = custom_map.get(slug)
        sec_meta = NSE_CSV_SECTORS.get(slug)
        is_sector = bool(sec_meta or slug == ALL_CSV_SECTORS_SLUG)
        label = c["label"] if c else BUILTIN_LABELS.get(slug, slug.upper())
        entry: dict[str, Any] = {
            "slug": slug,
            "label": label,
            "count": len(stocks),
            "sample": stocks[:5],
            "is_custom": bool(c),
            "is_combined": slug == COMBINED_NIFTY100_CSV_SLUG,
            "is_master": slug == UNIFIED_MASTER_SLUG,
            "is_sector": is_sector,
            "sector_name": sec_meta["name"] if sec_meta else ("All 15 CSV Sectors" if slug == ALL_CSV_SECTORS_SLUG else None),
            "short_name": sec_meta["short_name"] if sec_meta else ("All 619 CSV" if slug == ALL_CSV_SECTORS_SLUG else None),
            "updated_at": c.get("updated_at") if c else None,
        }
        if slug in (COMBINED_NIFTY100_CSV_SLUG, UNIFIED_MASTER_SLUG):
            entry["nifty50_count"] = len(prov["nifty50_list"])
            entry["nifty100_count"] = len(prov["nifty100_list"])
            entry["sectors_619_count"] = len(prov["sector619_list"])
            entry["csv_total_symbols"] = len(prov["custom_symbols_ordered"])
            entry["csv_unique_added"] = max(0, len(stocks) - len(prov["nifty100_list"]))
            entry["custom_lists_count"] = prov["custom_lists_count"]
        if c:
            entry["symbols"] = list(stocks)
        legacy_dict[slug] = entry
        items.append(entry)
        if c:
            custom_items_meta.append(entry)
        elif is_sector:
            sector_items_meta.append(entry)
        else:
            builtin_items.append(entry)

    return {
        **legacy_dict,
        "items": items,
        "builtin_items": builtin_items,
        "custom_items": custom_items_meta,
        "sector_items": sector_items_meta,
    }


def get_unified_master_directory(base_universes: dict[str, list[str]] | None = None) -> dict[str, Any]:
    """Return one deduplicated master list of all NSE symbols with membership filters."""
    prov = get_symbol_provenance(base_universes=base_universes)
    unified = prov["unified_symbols"]
    n50 = prov["nifty50_set"]
    n100 = prov["nifty100_set"]
    s619 = prov["sector619_set"]
    sec_map = prov["ticker_to_sector"]
    csv_map = prov["custom_symbol_to_lists"]

    rows: list[dict[str, Any]] = []
    for sym in unified:
        csv_lists = csv_map.get(sym, [])
        rows.append(
            {
                "symbol": sym,
                "sector": sec_map.get(sym) or ("NIFTY 100" if sym in n100 else "Custom CSV"),
                "in_nifty50": sym in n50,
                "in_nifty100": sym in n100,
                "in_619_csv": sym in s619,
                "in_custom_csv": len(csv_lists) > 0,
                "csv_lists": csv_lists,
            }
        )

    raw_sum = (
        len(prov["nifty50_list"])
        + len(prov["nifty100_list"])
        + len(prov["sector619_list"])
        + len(prov["custom_symbols_ordered"])
    )
    return {
        "slug": UNIFIED_MASTER_SLUG,
        "total_unique": len(rows),
        "raw_combined_before_dedup": raw_sum,
        "duplicates_removed": max(0, raw_sum - len(rows)),
        "counts": {
            "all": len(rows),
            "nifty50": len(prov["nifty50_list"]),
            "nifty100": len(prov["nifty100_list"]),
            "sectors_619": len(prov["sector619_list"]),
            "my_csv": len(prov["custom_symbols_ordered"]),
        },
        "custom_lists": [
            {"slug": c["slug"], "label": c["label"], "count": c["count"]}
            for c in prov["custom_items"]
        ],
        "symbols": rows,
    }
