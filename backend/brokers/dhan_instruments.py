"""DhanHQ v2 Instrument Master Resolver (NSE_EQ, BSE_EQ, IDX_I).

Resolves ticker symbols (e.g. RELIANCE, NHPC, TCS.NS, 500325.BO, ^NSEI) to Dhan
(security_id, exchange_segment, instrument) using a built-in index/bluechip map
and a locally cached segment CSV downloaded from /v2/instrument/{segment}.
"""

from __future__ import annotations

import csv
import os
import threading
import time
from dataclasses import dataclass
from typing import Optional

import requests

from backend.brokers.dhan_config import load_dhan_config
from backend.db import get_db_path


@dataclass(frozen=True)
class DhanInstrument:
    symbol: str
    security_id: str
    exchange_segment: str
    instrument: str
    display_name: str = ""
    tick_size: float = 0.05


def round_to_tick(price: float, tick_size: float = 0.05) -> float:
    """Snap a limit price to the scrip's valid exchange tick increment."""
    tick = tick_size if tick_size and tick_size > 0 else 0.05
    ticks = round(float(price) / tick)
    return round(ticks * tick, 2)


# Built-in instant lookup for core Indian indices (no CSV download needed)
BUILTIN_INSTRUMENTS: dict[str, DhanInstrument] = {
    "^NSEI": DhanInstrument("NIFTY", "13", "IDX_I", "INDEX", "NIFTY 50"),
    "NIFTY": DhanInstrument("NIFTY", "13", "IDX_I", "INDEX", "NIFTY 50"),
    "NIFTY50": DhanInstrument("NIFTY", "13", "IDX_I", "INDEX", "NIFTY 50"),
    "NIFTY 50": DhanInstrument("NIFTY", "13", "IDX_I", "INDEX", "NIFTY 50"),
    "^NSEBANK": DhanInstrument("BANKNIFTY", "25", "IDX_I", "INDEX", "NIFTY BANK"),
    "BANKNIFTY": DhanInstrument("BANKNIFTY", "25", "IDX_I", "INDEX", "NIFTY BANK"),
    "NIFTY BANK": DhanInstrument("BANKNIFTY", "25", "IDX_I", "INDEX", "NIFTY BANK"),
    "^CNXFIN": DhanInstrument("FINNIFTY", "27", "IDX_I", "INDEX", "NIFTY FIN SERVICE"),
    "FINNIFTY": DhanInstrument("FINNIFTY", "27", "IDX_I", "INDEX", "NIFTY FIN SERVICE"),
    "^BSESN": DhanInstrument("SENSEX", "51", "IDX_I", "INDEX", "BSE SENSEX"),
    "SENSEX": DhanInstrument("SENSEX", "51", "IDX_I", "INDEX", "BSE SENSEX"),
    "^INDIAVIX": DhanInstrument("INDIAVIX", "21", "IDX_I", "INDEX", "INDIA VIX"),
    "INDIAVIX": DhanInstrument("INDIAVIX", "21", "IDX_I", "INDEX", "INDIA VIX"),
}

_CACHE_LOCK = threading.Lock()
_SEGMENT_LOAD_LOCK = threading.Lock()
_SEGMENT_MAP: dict[str, dict[str, DhanInstrument]] = {}
_SEGMENT_LOADED_AT: dict[str, float] = {}
_CSV_TTL_SECONDS = 24 * 3600


def _cache_dir() -> str:
    d = os.path.join(os.path.dirname(get_db_path()), "dhan_instruments")
    os.makedirs(d, exist_ok=True)
    return d


def _parse_segment_csv(csv_path: str, exchange_segment: str) -> dict[str, DhanInstrument]:
    mapping: dict[str, DhanInstrument] = {}
    with open(csv_path, "r", encoding="utf-8", errors="ignore", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            sec_id = (row.get("SECURITY_ID") or row.get("SEM_SMST_SECURITY_ID") or "").strip()
            trading_sym = (
                row.get("UNDERLYING_SYMBOL")
                or row.get("SEM_TRADING_SYMBOL")
                or row.get("TRADING_SYMBOL")
                or row.get("SYMBOL_NAME")
                or ""
            ).strip().upper()
            display_name = (
                row.get("DISPLAY_NAME")
                or row.get("SYMBOL_NAME")
                or row.get("UNDERLYING_SYMBOL")
                or trading_sym
            ).strip()
            inst = (row.get("INSTRUMENT") or row.get("SEM_INSTRUMENT_NAME") or "EQUITY").strip().upper()
            inst_type_code = (row.get("INSTRUMENT_TYPE") or "").strip().upper()
            series = (row.get("SERIES") or row.get("SEM_SERIES") or "").strip().upper()
            raw_tick = (row.get("SEM_TICK_SIZE") or row.get("TICK_SIZE") or "").strip()
            try:
                tick_val = float(raw_tick) if raw_tick else 0.05
                if tick_val > 5.0:  # Some feeds report paise instead of rupees
                    tick_val = tick_val / 100.0
                if tick_val <= 0:
                    tick_val = 0.05
            except ValueError:
                tick_val = 0.05
            if not sec_id or not trading_sym:
                continue
            # Prefer EQ / ES equity series when duplicates exist (skip overwriting EQ with bonds/BE)
            if exchange_segment in ("NSE_EQ", "BSE_EQ"):
                inst_type = "EQUITY"
                clean = trading_sym.removesuffix("-EQ").removesuffix("-BE")
                existing = mapping.get(clean)
                is_primary_eq = series in ("EQ", "") and inst_type_code not in ("DBT", "DEB", "PRF", "WAR")
                if existing and not is_primary_eq:
                    continue
                entry = DhanInstrument(clean, sec_id, exchange_segment, inst_type, display_name, tick_size=round(tick_val, 4))
                mapping[clean] = entry
                mapping[trading_sym] = entry
            else:
                entry = DhanInstrument(trading_sym, sec_id, exchange_segment, inst or "INDEX", display_name, tick_size=round(tick_val, 4))
                mapping[trading_sym] = entry
                sym_upper = (row.get("SYMBOL_NAME") or "").strip().upper()
                if sym_upper and sym_upper not in mapping:
                    mapping[sym_upper] = entry
    return mapping


def _load_segment(exchange_segment: str, force_refresh: bool = False) -> dict[str, DhanInstrument]:
    now = time.time()
    with _CACHE_LOCK:
        cached = _SEGMENT_MAP.get(exchange_segment)
        loaded_at = _SEGMENT_LOADED_AT.get(exchange_segment, 0.0)
        if cached and not force_refresh and (now - loaded_at) < _CSV_TTL_SECONDS:
            return cached

    with _SEGMENT_LOAD_LOCK:
        now = time.time()
        with _CACHE_LOCK:
            cached = _SEGMENT_MAP.get(exchange_segment)
            loaded_at = _SEGMENT_LOADED_AT.get(exchange_segment, 0.0)
            if cached and not force_refresh and (now - loaded_at) < _CSV_TTL_SECONDS:
                return cached

        csv_path = os.path.join(_cache_dir(), f"{exchange_segment}.csv")
        need_download = force_refresh or not os.path.exists(csv_path) or (now - os.path.getmtime(csv_path)) >= _CSV_TTL_SECONDS
        if need_download:
            cfg = load_dhan_config()
            url = f"{cfg.api_base_url}/instrument/{exchange_segment}"
            try:
                resp = requests.get(url, timeout=max(15.0, cfg.timeout_seconds))
                if resp.status_code == 200 and len(resp.content) > 100:
                    with open(csv_path, "wb") as f:
                        f.write(resp.content)
            except Exception:
                pass

        parsed: dict[str, DhanInstrument] = {}
        if os.path.exists(csv_path):
            try:
                parsed = _parse_segment_csv(csv_path, exchange_segment)
            except Exception:
                parsed = {}

        with _CACHE_LOCK:
            _SEGMENT_MAP[exchange_segment] = parsed
            _SEGMENT_LOADED_AT[exchange_segment] = now
        return parsed


def register_instruments(items: list[DhanInstrument]) -> None:
    """Register instruments in memory (used by tests and custom symbol mappings)."""
    with _CACHE_LOCK:
        for item in items:
            seg_map = _SEGMENT_MAP.setdefault(item.exchange_segment, {})
            seg_map[item.symbol.upper()] = item
            _SEGMENT_LOADED_AT[item.exchange_segment] = time.time()


_SYMBOL_ALIASES: dict[str, str] = {
    "TATAMOTORS": "TMPV",
    "ICICIPRULI": "ICICILIFE",
    "ZOMATO": "ETERNAL",
    "MCDOWELL-N": "UNITDSPR",
    "SUDEEPHRM": "SUDEEPPHRM",
}


def resolve_instrument(symbol_or_id: str, exchange_segment: Optional[str] = None) -> Optional[DhanInstrument]:
    """Resolve an NSE/BSE ticker, index symbol, or explicit securityId to a DhanInstrument."""
    raw = (symbol_or_id or "").strip().upper()
    if not raw:
        return None

    # Allow explicit security IDs when exchange_segment is passed
    if raw.isdigit() and exchange_segment:
        inst = "INDEX" if exchange_segment == "IDX_I" else "EQUITY"
        return DhanInstrument(raw, raw, exchange_segment, inst, raw)

    if raw in BUILTIN_INSTRUMENTS:
        return BUILTIN_INSTRUMENTS[raw]

    target_seg = exchange_segment
    clean = raw
    if clean.startswith("NSE:") or clean.startswith("NSE/"):
        clean = clean[4:]
        target_seg = target_seg or "NSE_EQ"
    elif clean.startswith("BSE:") or clean.startswith("BSE/"):
        clean = clean[4:]
        target_seg = target_seg or "BSE_EQ"
    elif clean.endswith(".NS"):
        clean = clean[:-3]
        target_seg = target_seg or "NSE_EQ"
    elif clean.endswith(".BO"):
        clean = clean[:-3]
        target_seg = target_seg or "BSE_EQ"
    else:
        target_seg = target_seg or "NSE_EQ"

    if clean in BUILTIN_INSTRUMENTS:
        return BUILTIN_INSTRUMENTS[clean]

    seg_map = _load_segment(target_seg)
    if clean in seg_map:
        return seg_map[clean]

    alias = _SYMBOL_ALIASES.get(clean)
    if alias and alias in seg_map:
        return seg_map[alias]

    # Fallback: try IDX_I if not found in EQ
    if target_seg == "NSE_EQ":
        idx_map = _load_segment("IDX_I")
        if clean in idx_map:
            return idx_map[clean]

    return None


def search_instruments(query: str, exchange_segment: str = "NSE_EQ", limit: int = 20) -> list[dict[str, str]]:
    """Search cached Dhan instrument master by symbol or company name."""
    q = (query or "").strip().upper()
    if not q:
        return []
    seg_map = _load_segment(exchange_segment)
    seen: set[str] = set()
    matches: list[dict[str, str]] = []
    for inst in seg_map.values():
        if inst.security_id in seen:
            continue
        if q in inst.symbol or q in inst.display_name.upper():
            seen.add(inst.security_id)
            matches.append(
                {
                    "symbol": inst.symbol,
                    "security_id": inst.security_id,
                    "exchange_segment": inst.exchange_segment,
                    "instrument": inst.instrument,
                    "display_name": inst.display_name,
                }
            )
            if len(matches) >= limit:
                break
    return matches
