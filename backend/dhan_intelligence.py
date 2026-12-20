"""DhanHQ v2 Multi-Stream Signal & Price-Prediction Intelligence Engine.

Integrates all 5 DhanHQ v2 intelligence streams into AquaPro's unified
recommendation, strategy, and forward-simulation engine with zero LLM cost
and tiered caching to respect Dhan's 4 req/s token-bucket limit:

1. Market Movers Batch (`PRICE_GAINERS`, `PRICE_LOSERS`, `VOLUME_SHOCKERS`, `OI_GAINERS`)
2. Sentiment News Headlines (`POSITIVE` catalyst boost vs `NEGATIVE` risk veto)
3. 24-Indicator Technical Consensus & Pivot (`R1`/`R2`/`S1`) price target calibration
4. Company Info & Shareholding Quality (`ROE`, `Debt/Equity`, `P/E`, `Promoter+FII+DII %`)
5. CAS Live Feed (3:15-3:30 PM IST Closing Auction Order-Book Imbalance & BTST Next-Open Prediction)
"""

from __future__ import annotations

import math
import re
import threading
import time
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

from tradingagents.utils.market_calendar import IST
from backend.brokers.dhan_instruments import resolve_instrument
from backend.orderblocks import apply_p90_flow_strength, evaluate_flow_confluence

_CACHE_LOCK = threading.Lock()
_MOVERS_CACHE: dict[str, Any] = {"ts": 0.0, "data": {}}
_NEWS_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_TECH_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_COMPANY_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_QUOTE_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_LAST_AUTO_CAS_TS: float = 0.0

MOVERS_TTL_SECONDS = 180.0       # 3 minutes
NEWS_TTL_SECONDS = 300.0         # 5 minutes
TECH_DAILY_TTL_SECONDS = 900.0   # 15 minutes
TECH_INTRADAY_TTL_SECONDS = 300.0  # 5 minutes
COMPANY_TTL_SECONDS = 43200.0    # 12 hours
QUOTE_TTL_SECONDS = 45.0         # 45 seconds live market quote & depth imbalance

# Cap uncached per-stock REST calls per scan so cold scans finish in ~1.5-2s
MAX_UNCACHED_TECH_CALLS_PER_SCAN = 6
MAX_UNCACHED_COMPANY_CALLS_PER_SCAN = 6
TOP_CANDIDATE_ENRICH_LIMIT = 18


def clear_dhan_intelligence_cache() -> None:
    """Clear all in-memory Dhan intelligence caches (used by tests and force_refresh)."""
    global _LAST_AUTO_CAS_TS
    with _CACHE_LOCK:
        _MOVERS_CACHE["ts"] = 0.0
        _MOVERS_CACHE["data"] = {}
        _NEWS_CACHE.clear()
        _TECH_CACHE.clear()
        _COMPANY_CACHE.clear()
        _QUOTE_CACHE.clear()
        _LAST_AUTO_CAS_TS = 0.0


def _to_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        f = float(val)
        return f if math.isfinite(f) else None
    if isinstance(val, str):
        cleaned = val.strip().replace(",", "").rstrip("%")
        if not cleaned:
            return None
        try:
            f = float(cleaned)
            return f if math.isfinite(f) else None
        except ValueError:
            return None
    return None


def _clean_symbol(raw: Any) -> str:
    s = str(raw or "").strip().upper()
    if not s:
        return ""
    for suffix in (".NS", ".BO", "-EQ", "-BE"):
        if s.endswith(suffix):
            s = s[: -len(suffix)]
    # Strip F&O expiry tails if present (e.g., "RELIANCE 27MAR2026 FUT" -> "RELIANCE")
    if " " in s:
        s = s.split()[0].strip()
    return s


def _extract_list_from_payload(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, list):
        return [x for x in raw if isinstance(x, dict)]
    if not isinstance(raw, dict):
        return []
    for key in ("data", "movers", "headlines", "latestNews", "news", "items", "list", "results"):
        sub = raw.get(key)
        if isinstance(sub, list):
            return [x for x in sub if isinstance(x, dict)]
        if isinstance(sub, dict):
            for nested in sub.values():
                if isinstance(nested, list) and any(isinstance(i, dict) for i in nested):
                    return [x for x in nested if isinstance(x, dict)]
    for val in raw.values():
        if isinstance(val, list) and any(isinstance(i, dict) for i in val):
            return [x for x in val if isinstance(x, dict)]
    return []


def _build_universe_lookup(tickers: Iterable[str]) -> tuple[set[str], dict[str, str], dict[str, str]]:
    """Return (symbol_set, sec_id_to_symbol, display_word_to_symbol) for fast matching."""
    from backend.brokers.dhan_instruments import resolve_instrument

    sym_set: set[str] = set()
    sec_to_sym: dict[str, str] = {}
    name_to_sym: dict[str, str] = {}

    for t in tickers:
        clean = _clean_symbol(t)
        if not clean:
            continue
        sym_set.add(clean)
        try:
            inst = resolve_instrument(clean)
            if inst:
                sec_to_sym[str(inst.security_id)] = clean
                if inst.symbol:
                    name_to_sym[_clean_symbol(inst.symbol)] = clean
                if inst.display_name and len(inst.display_name.strip()) >= 4:
                    name_to_sym[inst.display_name.strip().upper()] = clean
        except Exception:
            pass
    return sym_set, sec_to_sym, name_to_sym


# ---------------------------------------------------------------------------
# 1. Market Movers Batch
# ---------------------------------------------------------------------------

def fetch_market_movers_map(
    client: Any,
    sec_to_sym: dict[str, str],
    name_to_sym: dict[str, str],
    force_refresh: bool = False,
) -> dict[str, dict[str, Any]]:
    """Return per-symbol mover tags (`PRICE_GAINER`, `PRICE_LOSER`, `VOLUME_SHOCKER`, `OI_GAINER`)."""
    now = time.monotonic()
    with _CACHE_LOCK:
        if not force_refresh and _MOVERS_CACHE["data"] and (now - float(_MOVERS_CACHE["ts"])) < MOVERS_TTL_SECONDS:
            return dict(_MOVERS_CACHE["data"])

    movers_by_sym: dict[str, dict[str, Any]] = {}

    queries: list[tuple[str, dict[str, Any]]] = [
        ("PRICE_GAINER", {"exchange_segment": "NSE_EQ", "instrument": "EQUITY", "category": "PRICE_GAINERS", "universe": "NIFTY_200", "limit": 50}),
        ("PRICE_LOSER", {"exchange_segment": "NSE_EQ", "instrument": "EQUITY", "category": "PRICE_LOSERS", "universe": "NIFTY_200", "limit": 50}),
        ("VOLUME_SHOCKER", {"exchange_segment": "NSE_EQ", "instrument": "EQUITY", "category": "VOLUME_SHOCKERS", "universe": "NIFTY_200", "limit": 50}),
        ("OI_GAINER", {"exchange_segment": "NSE_FNO", "instrument": "FUTSTK", "category": "OI_GAINERS", "universe": None, "limit": 40}),
    ]

    for tag, kwargs in queries:
        try:
            from backend.brokers._loop import run_sync

            raw = run_sync(client.get_market_movers(**kwargs))
            rows = _extract_list_from_payload(raw)
            for idx, row in enumerate(rows):
                sec_id = str(row.get("securityId") or row.get("security_id") or "").strip()
                raw_sym = (
                    row.get("symbol")
                    or row.get("tradingSymbol")
                    or row.get("underlyingSymbol")
                    or row.get("scripName")
                    or row.get("displayName")
                    or ""
                )
                sym = sec_to_sym.get(sec_id) or name_to_sym.get(_clean_symbol(raw_sym)) or _clean_symbol(raw_sym)
                if not sym:
                    continue
                entry = movers_by_sym.setdefault(sym, {"tags": [], "change_pct": None, "oi_change_pct": None, "rank": idx + 1})
                if tag not in entry["tags"]:
                    entry["tags"].append(tag)
                chg = _to_float(row.get("changePct") or row.get("pChange") or row.get("percentChange") or row.get("netChangePct"))
                if chg is not None and entry["change_pct"] is None:
                    entry["change_pct"] = chg
                oi_chg = _to_float(row.get("oiChangePct") or row.get("oiPerChange") or row.get("openInterestChangePct"))
                if oi_chg is not None:
                    entry["oi_change_pct"] = oi_chg
        except Exception:
            continue

    with _CACHE_LOCK:
        _MOVERS_CACHE["ts"] = now
        _MOVERS_CACHE["data"] = movers_by_sym
    return dict(movers_by_sym)


# ---------------------------------------------------------------------------
# 2. Sentiment News Headlines Batch
# ---------------------------------------------------------------------------

def _normalize_sentiment(raw: Any, headline: str = "") -> str:
    s = str(raw or "").strip().upper()
    if s in ("POSITIVE", "BULLISH", "POS", "BUY", "1", "+1"):
        return "POSITIVE"
    if s in ("NEGATIVE", "BEARISH", "NEG", "SELL", "-1"):
        return "NEGATIVE"
    if s in ("NEUTRAL", "0", "HOLD"):
        return "NEUTRAL"
    low = headline.lower()
    pos_kw = ("surge", "jumps", "wins order", "bags order", "record profit", "beats estimate", "upgrade", "rally", "rallies", "breakout", "dividend")
    neg_kw = ("plunge", "falls", "slumps", "misses estimate", "downgrade", "penalty", "probe", "fraud", "loss widens", "default")
    if any(k in low for k in pos_kw) and not any(k in low for k in neg_kw):
        return "POSITIVE"
    if any(k in low for k in neg_kw) and not any(k in low for k in pos_kw):
        return "NEGATIVE"
    return "NEUTRAL"


def fetch_news_sentiment_map(
    client: Any,
    target_symbols: list[str],
    sym_set: set[str],
    sec_to_sym: dict[str, str],
    name_to_sym: dict[str, str],
    force_refresh: bool = False,
) -> dict[str, dict[str, Any]]:
    """Batch-fetch Dhan sentiment-tagged news headlines and map them to symbols."""
    now = time.monotonic()
    result_map: dict[str, dict[str, Any]] = {}
    uncached: list[str] = []

    with _CACHE_LOCK:
        for s in target_symbols:
            clean = _clean_symbol(s)
            if not clean:
                continue
            cached = _NEWS_CACHE.get(clean)
            if not force_refresh and cached and (now - cached[0]) < NEWS_TTL_SECONDS:
                if cached[1]:
                    result_map[clean] = dict(cached[1])
            else:
                uncached.append(clean)

    if not uncached and result_map:
        return result_map

    batch_targets = uncached[:45] if uncached else [s for s in target_symbols[:30] if _clean_symbol(s)]
    collected_items: list[tuple[Optional[str], dict[str, Any]]] = []

    if batch_targets:
        try:
            from backend.brokers._loop import run_sync

            raw = run_sync(
                client.get_news_headlines(
                    categories=["ALL", "COMPANIES", "EARNINGS", "CORPORATE_ACTIONS"],
                    limit=50,
                    stock_symbols=batch_targets,
                )
            )
            for item in _extract_list_from_payload(raw):
                # If only 1 stock was queried and item lacks explicit stock tags, attribute to that stock
                hint = batch_targets[0] if len(batch_targets) == 1 else None
                collected_items.append((hint, item))
        except Exception:
            pass

    per_sym_articles: dict[str, list[dict[str, str]]] = {}

    for hint_sym, item in collected_items:
        headline = str(item.get("headline") or item.get("title") or "").strip()
        if not headline:
            continue
        sentiment = _normalize_sentiment(item.get("sentiment") or item.get("sentimentLabel"), headline)
        matched_syms: set[str] = set()

        for key in ("symbol", "tradingSymbol", "scripName", "securityId"):
            val = item.get(key)
            if val:
                sv = str(val).strip()
                if sv in sec_to_sym:
                    matched_syms.add(sec_to_sym[sv])
                else:
                    cs = _clean_symbol(sv)
                    if cs in sym_set:
                        matched_syms.add(cs)
                    elif cs in name_to_sym:
                        matched_syms.add(name_to_sym[cs])

        for list_key in ("stockList", "stocks", "symbols", "tickers", "companies"):
            arr = item.get(list_key)
            if isinstance(arr, list):
                for entry in arr:
                    if isinstance(entry, dict):
                        sid = str(entry.get("securityId") or entry.get("id") or "").strip()
                        esym = _clean_symbol(entry.get("symbol") or entry.get("tradingSymbol") or entry.get("name") or "")
                        if sid and sid in sec_to_sym:
                            matched_syms.add(sec_to_sym[sid])
                        elif esym in sym_set:
                            matched_syms.add(esym)
                        elif esym in name_to_sym:
                            matched_syms.add(name_to_sym[esym])
                    else:
                        sval = str(entry).strip()
                        if sval in sec_to_sym:
                            matched_syms.add(sec_to_sym[sval])
                        else:
                            cs = _clean_symbol(sval)
                            if cs in sym_set:
                                matched_syms.add(cs)

        if not matched_syms:
            upper_hl = headline.upper()
            for sym in batch_targets:
                if len(sym) >= 3 and re.search(rf"\b{re.escape(sym)}\b", upper_hl):
                    matched_syms.add(sym)
            if not matched_syms:
                for disp_name, sym in name_to_sym.items():
                    if len(disp_name) >= 5 and disp_name in upper_hl and sym in batch_targets:
                        matched_syms.add(sym)
            if not matched_syms and hint_sym:
                matched_syms.add(hint_sym)

        for sym in matched_syms:
            per_sym_articles.setdefault(sym, []).append({"headline": headline, "sentiment": sentiment})

    with _CACHE_LOCK:
        for sym in batch_targets:
            arts = per_sym_articles.get(sym, [])
            if not arts:
                _NEWS_CACHE[sym] = (now, {})
                continue
            pos = sum(1 for a in arts if a["sentiment"] == "POSITIVE")
            neg = sum(1 for a in arts if a["sentiment"] == "NEGATIVE")
            net = "POSITIVE" if pos > neg else ("NEGATIVE" if neg > pos else "NEUTRAL")
            # Prefer a headline matching the dominant sentiment
            chosen = next((a["headline"] for a in arts if a["sentiment"] == net), arts[0]["headline"])
            summary = {
                "sentiment": net,
                "positive_count": pos,
                "negative_count": neg,
                "total_count": len(arts),
                "latest_headline": chosen[:140],
            }
            _NEWS_CACHE[sym] = (now, summary)
            result_map[sym] = summary

    return result_map


# ---------------------------------------------------------------------------
# 3. 24-Indicator Technical Consensus & Pivot Levels
# ---------------------------------------------------------------------------

def _extract_indicator_scalar(root: dict[str, Any], key: str) -> Optional[float]:
    val = root.get(key)
    if val is None:
        return None
    f = _to_float(val)
    if f is not None:
        return f
    if isinstance(val, dict):
        for sub_k in ("value", "val", "hist", "histogram", "adx", "rsi", "k", "percentK"):
            if sub_k in val:
                sf = _to_float(val.get(sub_k))
                if sf is not None:
                    return sf
    return None


def _extract_period_ma(root: dict[str, Any], prefix: str, period: int) -> Optional[float]:
    direct = _extract_indicator_scalar(root, f"{prefix}_{period}")
    if direct is not None:
        return direct
    arr = root.get(prefix)
    if isinstance(arr, list):
        for item in arr:
            if isinstance(item, dict):
                p = _to_float(item.get("period") or item.get("length"))
                if p is not None and int(p) == period:
                    return _to_float(item.get("value") or item.get("val"))
    return None


def _extract_pivots(root: dict[str, Any]) -> dict[str, Optional[float]]:
    pivots: dict[str, Optional[float]] = {"pivot": None, "r1": None, "r2": None, "s1": None, "s2": None}
    for key in ("PIVOT_CLASSIC", "PIVOT_FIBONACCI", "PIVOT_CAMARILLA", "pivots", "PIVOT"):
        node = root.get(key)
        if not isinstance(node, dict):
            continue
        for k, v in node.items():
            kl = k.strip().lower()
            num = _to_float(v)
            if num is None or num <= 0:
                continue
            if kl in ("p", "pp", "pivot") and pivots["pivot"] is None:
                pivots["pivot"] = round(num, 2)
            elif kl in ("r1", "res1", "resistance1") and pivots["r1"] is None:
                pivots["r1"] = round(num, 2)
            elif kl in ("r2", "res2", "resistance2") and pivots["r2"] is None:
                pivots["r2"] = round(num, 2)
            elif kl in ("s1", "sup1", "support1") and pivots["s1"] is None:
                pivots["s1"] = round(num, 2)
            elif kl in ("s2", "sup2", "support2") and pivots["s2"] is None:
                pivots["s2"] = round(num, 2)
        if pivots["r1"] is not None or pivots["s1"] is not None:
            break
    return pivots


def parse_dhan_technicals(raw: Any, current_price: float) -> dict[str, Any]:
    """Evaluate Dhan's 24 indicators into bullish/bearish vote counts + pivot targets."""
    if not isinstance(raw, dict):
        return {}
    root = raw.get("data") if isinstance(raw.get("data"), dict) else raw
    if not isinstance(root, dict):
        return {}

    bull = 0
    bear = 0

    # Moving averages (12 indicators: SMA 5/10/20/50/100/200, EMA 5/10/20/50/100/200)
    for prefix in ("SMA", "EMA"):
        for period in (5, 10, 20, 50, 100, 200):
            ma_val = _extract_period_ma(root, prefix, period)
            if ma_val is not None and ma_val > 0 and current_price > 0:
                if current_price > ma_val * 1.001:
                    bull += 1
                elif current_price < ma_val * 0.999:
                    bear += 1

    rsi = _extract_indicator_scalar(root, "RSI_14")
    if rsi is not None:
        if 52 <= rsi <= 69 or rsi < 32:
            bull += 1
        elif rsi > 73 or (35 <= rsi <= 45):
            bear += 1

    macd_hist = _extract_indicator_scalar(root, "MACD_HIST")
    if macd_hist is not None:
        if macd_hist > 0:
            bull += 1
        elif macd_hist < 0:
            bear += 1

    roc = _extract_indicator_scalar(root, "ROC")
    if roc is not None:
        if roc > 0.25:
            bull += 1
        elif roc < -0.25:
            bear += 1

    uo = _extract_indicator_scalar(root, "UO")
    if uo is not None:
        if uo >= 53:
            bull += 1
        elif uo <= 47:
            bear += 1

    willr = _extract_indicator_scalar(root, "WILLR")
    if willr is not None:
        if willr < -80 or (-50 < willr <= -20):
            bull += 1
        elif willr > -15 or (-80 <= willr < -55):
            bear += 1

    stoch = _extract_indicator_scalar(root, "STOCH")
    if stoch is not None:
        if stoch < 22 or (50 < stoch <= 78):
            bull += 1
        elif stoch > 84 or (22 <= stoch < 50):
            bear += 1

    stoch_rsi = _extract_indicator_scalar(root, "STOCHRSI_14")
    if stoch_rsi is not None:
        if stoch_rsi < 20 or (50 < stoch_rsi <= 80):
            bull += 1
        elif stoch_rsi > 85 or (20 <= stoch_rsi < 50):
            bear += 1

    adx = _extract_indicator_scalar(root, "ADX_14")
    pivots = _extract_pivots(root)
    total_votes = bull + bear

    consensus = "NEUTRAL"
    if total_votes >= 4:
        if bull >= max(bear + 3, int(math.ceil(total_votes * 0.62))):
            consensus = "BULLISH"
        elif bear >= max(bull + 3, int(math.ceil(total_votes * 0.62))):
            consensus = "BEARISH"

    return {
        "bullish_count": bull,
        "bearish_count": bear,
        "total_votes": total_votes,
        "consensus": consensus,
        "adx_14": round(adx, 1) if adx is not None else None,
        "macd_hist": round(macd_hist, 3) if macd_hist is not None else None,
        "pivots": pivots,
    }


def get_cached_or_fetch_technicals(
    client: Any,
    symbol: str,
    current_price: float,
    timeframe: str,
    allow_network: bool,
    force_refresh: bool = False,
) -> tuple[dict[str, Any], bool]:
    """Return (parsed_tech, did_network_call)."""
    clean = _clean_symbol(symbol)
    tf = "15" if timeframe in ("2h", "4h", "15", "5", "1") else "D"
    cache_key = f"{clean}:{tf}"
    ttl = TECH_INTRADAY_TTL_SECONDS if tf != "D" else TECH_DAILY_TTL_SECONDS
    now = time.monotonic()

    with _CACHE_LOCK:
        cached = _TECH_CACHE.get(cache_key)
        if not force_refresh and cached and (now - cached[0]) < ttl:
            return parse_dhan_technicals(cached[1], current_price), False

    if not allow_network:
        return {}, False

    try:
        from backend.brokers._loop import run_sync

        raw = run_sync(client.get_technical_indicators(clean, timeframe=tf))
        if isinstance(raw, dict) and raw:
            with _CACHE_LOCK:
                _TECH_CACHE[cache_key] = (now, raw)
            return parse_dhan_technicals(raw, current_price), True
    except Exception:
        pass
    return {}, False


# ---------------------------------------------------------------------------
# 4. Company Info & Institutional Shareholding Quality
# ---------------------------------------------------------------------------

def parse_dhan_company_info(raw: Any) -> dict[str, Any]:
    """Extract ROE, P/E, Debt/Equity, Sector, and Promoter+FII+DII shareholding from Dhan Company Info."""
    if not isinstance(raw, dict) or not raw:
        return {}
    root = raw.get("data") if isinstance(raw.get("data"), dict) else raw
    if not isinstance(root, dict):
        return {}

    co = root.get("CO") or root.get("companyInfo") or root.get("co") or {}
    ratios = root.get("RATIOS") or root.get("ratios") or {}
    shp = root.get("SHP") or root.get("shareholding") or root.get("shp") or {}

    if not isinstance(co, dict):
        co = {}
    if not isinstance(ratios, dict):
        ratios = {}
    if not isinstance(shp, dict):
        shp = {}

    def _pick(dicts: list[dict[str, Any]], keys: tuple[str, ...]) -> Optional[float]:
        for d in dicts:
            for k in keys:
                if k in d:
                    v = _to_float(d.get(k))
                    if v is not None:
                        return v
        return None

    roe = _pick([ratios, co, root], ("roe", "ROE", "returnOnEquity", "roce", "ROCE"))
    pe = _pick([ratios, co, root], ("pe", "peRatio", "PE", "trailingPE", "p_e"))
    de = _pick([ratios, co, root], ("debtToEquity", "debt_to_equity", "deRatio", "debtEquity"))
    promoters = _pick([shp, co, root], ("promoters", "promoter", "promoterHolding", "promoterPct"))
    fii = _pick([shp, co, root], ("fii", "FII", "fpi", "foreignInstitutions", "fiiHolding"))
    dii = _pick([shp, co, root], ("dii", "DII", "domesticInstitutions", "diiHolding", "mutualFunds"))

    inst_backing: Optional[float] = None
    parts = [x for x in (promoters, fii, dii) if x is not None and 0 <= x <= 100]
    if parts:
        total_pct = sum(parts)
        if 0 < total_pct <= 100.5:
            inst_backing = round(min(100.0, total_pct), 1)

    sector = str(co.get("sector") or co.get("industry") or root.get("sector") or "").strip() or None
    is_financial = bool(sector and any(w in sector.lower() for w in ("bank", "financ", "nbfc", "insur")))

    quality = "NEUTRAL"
    reasons: list[str] = []
    if roe is not None and roe >= 14.0 and (de is None or is_financial or de <= 1.3):
        quality = "STRONG"
        reasons.append(f"ROE {roe:.1f}%")
        if pe is not None and 0 < pe <= 45:
            reasons.append(f"P/E {pe:.1f}")
        if inst_backing is not None and inst_backing >= 65:
            reasons.append(f"Backing {inst_backing:.0f}%")
    elif inst_backing is not None and inst_backing >= 72 and (roe is None or roe >= 10.0) and (de is None or is_financial or de <= 1.5):
        quality = "STRONG"
        reasons.append(f"Promoter+Inst {inst_backing:.0f}%")
        if roe is not None:
            reasons.append(f"ROE {roe:.1f}%")
    elif (roe is not None and roe < 0) or (de is not None and not is_financial and de > 2.5):
        quality = "WEAK"
        if roe is not None and roe < 0:
            reasons.append(f"Neg ROE {roe:.1f}%")
        if de is not None and not is_financial and de > 2.5:
            reasons.append(f"High D/E {de:.2f}")

    return {
        "sector": sector,
        "roe": round(roe, 2) if roe is not None else None,
        "pe_ratio": round(pe, 2) if pe is not None else None,
        "debt_to_equity": round(de, 2) if de is not None else None,
        "promoter_pct": round(promoters, 1) if promoters is not None else None,
        "fii_pct": round(fii, 1) if fii is not None else None,
        "dii_pct": round(dii, 1) if dii is not None else None,
        "institutional_holding_pct": inst_backing,
        "quality": quality,
        "summary": " · ".join(reasons) if reasons else None,
    }


def get_cached_or_fetch_company_info(
    client: Any,
    symbol: str,
    allow_network: bool,
    force_refresh: bool = False,
) -> tuple[dict[str, Any], bool]:
    """Return (parsed_company_info, did_network_call)."""
    clean = _clean_symbol(symbol)
    now = time.monotonic()
    with _CACHE_LOCK:
        cached = _COMPANY_CACHE.get(clean)
        if not force_refresh and cached and (now - cached[0]) < COMPANY_TTL_SECONDS:
            return parse_dhan_company_info(cached[1]), False

    if not allow_network:
        return {}, False

    try:
        from backend.brokers._loop import run_sync

        raw = run_sync(client.get_company_info(clean, metrics=["CO", "RATIOS", "SHP"]))
        if isinstance(raw, dict) and raw:
            with _CACHE_LOCK:
                _COMPANY_CACHE[clean] = (now, raw)
            return parse_dhan_company_info(raw), True
    except Exception:
        pass
    return {}, False


# ---------------------------------------------------------------------------
# 5. CAS Live Feed (Closing Auction Order-Book Imbalance & BTST Prediction)
# ---------------------------------------------------------------------------

def is_cas_auction_window_ist(now_ist: Optional[datetime] = None) -> bool:
    """Return True on weekdays between 15:10 and 15:35 IST (NSE Closing Auction window)."""
    dt = now_ist or datetime.now(timezone.utc).astimezone(IST)
    if dt.weekday() >= 5:
        return False
    mins = dt.hour * 60 + dt.minute
    return (15 * 60 + 10) <= mins <= (15 * 60 + 35)


def get_cas_imbalance_map(auto_subscribe_symbols: Optional[list[str]] = None) -> dict[str, dict[str, Any]]:
    """Read live CAS snapshots and compute Buy/Sell order imbalance & BTST next-open projections."""
    global _LAST_AUTO_CAS_TS
    try:
        from backend.brokers.dhan import dhan_ready
        from backend.brokers.dhan_feeds import get_cas_manager

        mgr = get_cas_manager()
        st = mgr.status()

        # Auto-start CAS feed during 15:10-15:35 IST if Dhan is ready and feed isn't running yet
        now_mono = time.monotonic()
        if (
            auto_subscribe_symbols
            and not st.get("running")
            and is_cas_auction_window_ist()
            and dhan_ready()
            and (now_mono - _LAST_AUTO_CAS_TS) > 120.0
        ):
            with _CACHE_LOCK:
                _LAST_AUTO_CAS_TS = now_mono
            try:
                mgr.start(auto_subscribe_symbols[:25])
                st = mgr.status()
            except Exception:
                pass

        snapshots = st.get("snapshots") or []
        if isinstance(snapshots, dict):
            snap_list = list(snapshots.values())
        elif isinstance(snapshots, list):
            snap_list = snapshots
        else:
            snap_list = []

        out: dict[str, dict[str, Any]] = {}
        for snap in snap_list:
            if not isinstance(snap, dict):
                continue
            sym = _clean_symbol(snap.get("symbol") or snap.get("index_name") or "")
            if not sym:
                continue
            iep = _to_float(snap.get("iep") or snap.get("ltp") or snap.get("indicative_value"))
            ref = _to_float(snap.get("reference_price"))
            buy_qty = int(_to_float(snap.get("total_buy_quantity")) or 0)
            sell_qty = int(_to_float(snap.get("total_sell_quantity")) or 0)
            imbalance = int(_to_float(snap.get("imbalance_quantity")) or (buy_qty - sell_qty))

            if buy_qty == 0 and sell_qty == 0 and isinstance(snap.get("depth"), list):
                for lvl in snap["depth"]:
                    if isinstance(lvl, dict):
                        buy_qty += int(_to_float(lvl.get("bid_quantity")) or 0)
                        sell_qty += int(_to_float(lvl.get("ask_quantity")) or 0)
                if imbalance == 0:
                    imbalance = buy_qty - sell_qty

            if buy_qty <= 0 and sell_qty <= 0 and (iep is None or iep <= 0):
                continue

            ratio = round(buy_qty / max(sell_qty, 1), 2) if buy_qty > 0 else 0.0
            iep_gap_pct = (
                round((iep - ref) / ref * 100.0, 2)
                if (iep is not None and iep > 0 and ref is not None and ref > 0)
                else 0.0
            )

            btst_signal: Optional[str] = None
            if (ratio >= 1.35 and buy_qty >= 500) or (imbalance > 0 and iep_gap_pct >= 0.3):
                btst_signal = "BULLISH_BTST"
            elif (0 < ratio <= 0.74 and sell_qty >= 500) or (imbalance < 0 and iep_gap_pct <= -0.3):
                btst_signal = "BEARISH_CLOSE"

            out[sym] = {
                "cas_active": True,
                "iep": round(iep, 2) if iep and iep > 0 else None,
                "reference_price": round(ref, 2) if ref and ref > 0 else None,
                "iep_vs_ref_pct": iep_gap_pct,
                "total_buy_qty": buy_qty,
                "total_sell_qty": sell_qty,
                "imbalance_qty": imbalance,
                "buy_sell_ratio": ratio,
                "btst_signal": btst_signal,
            }
        return out
    except Exception:
        return {}


# ---------------------------------------------------------------------------
# 6. Market Quote + Order-Book Depth Imbalance & Session VWAP (DhanHQ v2)
# ---------------------------------------------------------------------------

def fetch_quote_depth_map(
    client: Any,
    target_symbols: list[str],
    sym_set: set[str],
    sec_to_sym: dict[str, str],
    force_refresh: bool = False,
) -> dict[str, dict[str, Any]]:
    """Fetch live DhanHQ v2 quote + 5-level depth imbalance + session average_price (VWAP)."""
    now = time.monotonic()
    result_map: dict[str, dict[str, Any]] = {}
    uncached: list[str] = []

    with _CACHE_LOCK:
        for s in target_symbols:
            clean = _clean_symbol(s)
            if not clean:
                continue
            cached = _QUOTE_CACHE.get(clean)
            if not force_refresh and cached and (now - cached[0]) < QUOTE_TTL_SECONDS:
                if cached[1]:
                    result_map[clean] = dict(cached[1])
            else:
                uncached.append(clean)

    # Pre-filter using resolve_instrument because DhanClient.get_quote raises on any unresolved symbol
    resolvable = [s for s in uncached[:250] if resolve_instrument(s) is not None]
    if not resolvable:
        return result_map

    try:
        from backend.brokers._loop import run_sync

        raw = run_sync(client.get_quote(resolvable))
    except Exception:
        return result_map

    if not isinstance(raw, dict):
        return result_map

    root = raw.get("data") if isinstance(raw.get("data"), dict) else raw
    if not isinstance(root, dict):
        return result_map

    # Support {"NSE_EQ": {sec_id: {...}}} or flat {sec_id/symbol: {...}}
    candidate_maps: list[dict[str, Any]] = []
    for val in root.values():
        if isinstance(val, dict) and any(isinstance(v, dict) for v in val.values()):
            candidate_maps.append(val)
    if not candidate_maps:
        candidate_maps = [root]

    for seg_map in candidate_maps:
        for k, q in seg_map.items():
            if not isinstance(q, dict):
                continue
            k_str = str(k).strip()
            sym = sec_to_sym.get(k_str)
            if not sym:
                cs = _clean_symbol(k_str)
                if cs in sym_set or cs in resolvable:
                    sym = cs
            if not sym:
                continue

            ltp = _to_float(q.get("last_price") or q.get("ltp"))
            avg_price = _to_float(q.get("average_price") or q.get("avg_price") or q.get("vwap"))
            tbq = _to_float(q.get("buy_quantity") or q.get("total_buy_quantity")) or 0.0
            tsq = _to_float(q.get("sell_quantity") or q.get("total_sell_quantity")) or 0.0
            vol = _to_float(q.get("volume"))

            if tbq <= 0 and tsq <= 0 and isinstance(q.get("depth"), dict):
                depth_obj = q["depth"]
                for lvl in (depth_obj.get("buy") or []):
                    if isinstance(lvl, dict):
                        tbq += _to_float(lvl.get("quantity") or lvl.get("qty")) or 0.0
                for lvl in (depth_obj.get("sell") or []):
                    if isinstance(lvl, dict):
                        tsq += _to_float(lvl.get("quantity") or lvl.get("qty")) or 0.0

            tot_book = tbq + tsq
            imb_pct = round((tbq - tsq) / tot_book * 100.0, 1) if tot_book > 0 else None

            if ltp is None and avg_price is None and imb_pct is None and vol is None:
                continue

            entry = {
                "dhan_ltp": round(ltp, 2) if ltp and ltp > 0 else None,
                "dhan_vwap": round(avg_price, 2) if avg_price and avg_price > 0 else None,
                "tbq": round(tbq, 0),
                "tsq": round(tsq, 0),
                "book_imbalance_pct": imb_pct,
                "volume": round(vol, 0) if vol is not None else None,
            }
            with _CACHE_LOCK:
                _QUOTE_CACHE[sym] = (now, entry)
            result_map[sym] = entry

    return result_map


# ---------------------------------------------------------------------------
# Unified Enrichment & Price-Prediction Projector
# ---------------------------------------------------------------------------

def _reclassify_item(item: dict[str, Any], new_score: float) -> None:
    """Recompute direction, signal counts, confidence, and success_probability after Dhan signals."""
    sigs = item.get("signals") or []
    weighted = [
        s for s in sigs
        if not s.get("evidence_only") and abs(float(s.get("weight") or 0.0)) > 1e-9
    ]
    bull_count = sum(1 for s in weighted if s.get("direction") == "BULLISH")
    bear_count = sum(1 for s in weighted if s.get("direction") in ("BEARISH", "FADE"))
    item["bullish_signal_count"] = bull_count
    item["bearish_signal_count"] = bear_count

    rounded = round(new_score, 2)
    if rounded >= 4.0:
        direction = "STRONG BUY"
    elif rounded >= 2.0:
        direction = "BUY"
    elif rounded <= -4.0:
        direction = "STRONG SELL"
    elif rounded <= -2.0:
        direction = "SELL"
    else:
        direction = "NEUTRAL"

    aligned = bull_count if rounded >= 0 else bear_count
    confidence = "HIGH" if (aligned >= 4 or abs(rounded) >= 5.5) else ("MEDIUM" if aligned >= 2 else "LOW")
    abs_score = abs(rounded)
    raw_prob = 50.0 + min(abs_score * 3.5, 22.0) + min(aligned * 2.0, 12.0)
    if direction == "NEUTRAL":
        raw_prob = min(raw_prob, 54.0)
    prob = int(round(min(max(raw_prob, 50.0), 85.0), 0))

    item["score"] = rounded
    item["direction"] = direction
    item["confidence"] = confidence
    item["success_probability"] = prob


def enrich_universe_with_dhan_intelligence(
    items_by_ticker: dict[str, dict[str, Any]],
    weights: dict[str, float],
    interval: str = "1d",
    force_refresh: bool = False,
    client_override: Any = None,
) -> dict[str, Any]:
    """Enrich analyzed universe items in-place with all 5 Dhan streams & price predictions.

    Returns a summary dict suitable for `payload["dhan_intelligence"]`.
    """
    from backend.brokers.dhan import dhan_ready, get_dhan_client

    if not items_by_ticker:
        return {"enabled": False, "enriched_count": 0}

    client = client_override
    if client is None:
        if not dhan_ready():
            return {"enabled": False, "enriched_count": 0}
        client = get_dhan_client()

    if force_refresh:
        with _CACHE_LOCK:
            _MOVERS_CACHE["ts"] = 0.0
            _NEWS_CACHE.clear()

    tickers = list(items_by_ticker.keys())
    sym_set, sec_to_sym, name_to_sym = _build_universe_lookup(tickers)

    # Prioritize top technical movers + all user CSV stocks for news, 24-tech, company info, and CAS
    ranked_candidates = sorted(
        items_by_ticker.values(),
        key=lambda r: (
            1 if r.get("in_custom_csv") else 0,
            abs(float(r.get("score") or 0.0)),
            abs(float(r.get("change_pct") or 0.0)),
        ),
        reverse=True,
    )
    priority_symbols = [_clean_symbol(r.get("ticker")) for r in ranked_candidates[:TOP_CANDIDATE_ENRICH_LIMIT] if r.get("ticker")]
    csv_symbols = [_clean_symbol(r.get("ticker")) for r in ranked_candidates if r.get("in_custom_csv") and r.get("ticker")]
    news_targets = list(dict.fromkeys(priority_symbols + csv_symbols))[:45]

    # 1. Batch Market Movers
    movers_map = fetch_market_movers_map(client, sec_to_sym, name_to_sym, force_refresh=force_refresh)

    # 2. Batch Sentiment News
    news_map = fetch_news_sentiment_map(
        client,
        target_symbols=news_targets,
        sym_set=sym_set,
        sec_to_sym=sec_to_sym,
        name_to_sym=name_to_sym,
        force_refresh=force_refresh,
    )

    # 3. Live CAS Order-Book Imbalance (auto-subscribing top candidates during 15:10-15:35 IST)
    cas_map = get_cas_imbalance_map(auto_subscribe_symbols=news_targets[:25])

    # 3b. Live DhanHQ v2 Market Quote Depth Imbalance & Session VWAP (average_price)
    quote_map = fetch_quote_depth_map(
        client,
        target_symbols=news_targets,
        sym_set=sym_set,
        sec_to_sym=sec_to_sym,
        force_refresh=force_refresh,
    )

    # 4 & 5. Per-candidate 24-Technicals & Company Info (with strict per-scan uncached budget)
    tech_network_calls = 0
    company_network_calls = 0
    deep_set = set(priority_symbols[:TOP_CANDIDATE_ENRICH_LIMIT]) | set(csv_symbols[:15])

    enriched_count = 0
    news_hits = 0
    mover_hits = 0
    tech_hits = 0
    company_hits = 0
    cas_hits = 0
    quote_depth_hits = 0

    scale = 0.75 if interval in ("2h", "4h") else 1.0

    for tkr, item in items_by_ticker.items():
        clean = _clean_symbol(tkr)
        price = float(item.get("price") or 0.0)
        chg_pct = float(item.get("change_pct") or 0.0)
        added_score = 0.0
        new_signals: list[dict[str, Any]] = []

        # --- Stream A: Market Movers (evidence-only, no duplicate score inflation) ---
        mv = movers_map.get(clean)
        mover_tags: list[str] = list(mv.get("tags", [])) if mv else []
        if mover_tags:
            mover_hits += 1
            if "VOLUME_SHOCKER" in mover_tags and "PRICE_GAINER" in mover_tags:
                new_signals.append({
                    "type": "Dhan Mover (Top Gainer + Volume Shocker)",
                    "direction": "BULLISH",
                    "value": "NSE Top Gainer & Volume Shocker",
                    "weight": 0.0,
                    "evidence_only": True,
                })
            elif "VOLUME_SHOCKER" in mover_tags and chg_pct >= 0.5:
                new_signals.append({
                    "type": "Dhan Mover (Volume Shocker)",
                    "direction": "BULLISH",
                    "value": f"NSE Volume Shocker ({chg_pct:+.1f}%)",
                    "weight": 0.0,
                    "evidence_only": True,
                })
            elif "PRICE_GAINER" in mover_tags:
                new_signals.append({
                    "type": "Dhan Mover (NSE Top Gainer)",
                    "direction": "BULLISH",
                    "value": f"Rank #{mv.get('rank', '-')} NSE Gainer",  # type: ignore[union-attr]  # TODO: fix pre-existing mypy error
                    "weight": 0.0,
                    "evidence_only": True,
                })
            elif "PRICE_LOSER" in mover_tags:
                new_signals.append({
                    "type": "Dhan Mover (NSE Top Loser)",
                    "direction": "BEARISH",
                    "value": f"Rank #{mv.get('rank', '-')} NSE Loser",  # type: ignore[union-attr]  # TODO: fix pre-existing mypy error
                    "weight": 0.0,
                    "evidence_only": True,
                })

            if "OI_GAINER" in mover_tags:
                oi_pct = mv.get("oi_change_pct")  # type: ignore[union-attr]  # TODO: fix pre-existing mypy error
                oi_label = f"OI +{oi_pct:.1f}%" if oi_pct is not None else "High F&O OI Surge"
                if chg_pct >= 0.35:
                    w = round(float(weights.get("dhan_oi_long_buildup", 1.25)) * scale, 2)
                    added_score += w
                    new_signals.append({
                        "type": "Dhan F&O Long Buildup",
                        "direction": "BULLISH",
                        "value": f"{oi_label} with +{chg_pct:.1f}% price",
                        "weight": w,
                    })
                elif chg_pct <= -0.35:
                    w = round(float(weights.get("dhan_oi_short_buildup", -1.25)) * scale, 2)
                    added_score += w
                    new_signals.append({
                        "type": "Dhan F&O Short Buildup",
                        "direction": "BEARISH",
                        "value": f"{oi_label} with {chg_pct:.1f}% price",
                        "weight": w,
                    })

        # --- Stream B: Sentiment News ---
        nw = news_map.get(clean)
        if nw and nw.get("sentiment") in ("POSITIVE", "NEGATIVE"):
            news_hits += 1
            hl_short = str(nw.get("latest_headline") or "")[:72]
            if nw["sentiment"] == "POSITIVE":
                w = round(float(weights.get("dhan_news_bullish", 1.5)) * scale, 2)
                added_score += w
                new_signals.append({
                    "type": "Dhan News Catalyst (Bullish)",
                    "direction": "BULLISH",
                    "value": hl_short or "Positive news sentiment",
                    "weight": w,
                })
            else:
                w = round(float(weights.get("dhan_news_bearish", -1.75)) * scale, 2)
                added_score += w
                new_signals.append({
                    "type": "Dhan News Risk (Bearish)",
                    "direction": "BEARISH",
                    "value": hl_short or "Negative news sentiment",
                    "weight": w,
                })

        # --- Stream C & D: 24-Technicals Consensus (evidence-only) + Company Info Quality ---
        tech_info: dict[str, Any] = {}
        comp_info: dict[str, Any] = {}
        if clean in deep_set:
            if interval not in ("2h", "4h"):
                tech_info, did_tech = get_cached_or_fetch_technicals(
                    client,
                    clean,
                    current_price=price,
                    timeframe=interval,
                    allow_network=(tech_network_calls < MAX_UNCACHED_TECH_CALLS_PER_SCAN),
                    force_refresh=force_refresh,
                )
                if did_tech:
                    tech_network_calls += 1
                if tech_info.get("total_votes", 0) > 0:
                    tech_hits += 1
                    adx_val = tech_info.get("adx_14")
                    adx_txt = f" · ADX {adx_val:.0f}" if adx_val is not None else ""
                    if tech_info.get("consensus") == "BULLISH":
                        new_signals.append({
                            "type": "Dhan 24-Tech Consensus (Bullish)",
                            "direction": "BULLISH",
                            "value": f"{tech_info['bullish_count']}/{tech_info['total_votes']} Bullish{adx_txt}",
                            "weight": 0.0,
                            "evidence_only": True,
                        })
                    elif tech_info.get("consensus") == "BEARISH":
                        new_signals.append({
                            "type": "Dhan 24-Tech Consensus (Bearish)",
                            "direction": "BEARISH",
                            "value": f"{tech_info['bearish_count']}/{tech_info['total_votes']} Bearish{adx_txt}",
                            "weight": 0.0,
                            "evidence_only": True,
                        })

            comp_info, did_comp = get_cached_or_fetch_company_info(
                client,
                clean,
                allow_network=(company_network_calls < MAX_UNCACHED_COMPANY_CALLS_PER_SCAN),
                force_refresh=force_refresh,
            )
            if did_comp:
                company_network_calls += 1
            if comp_info:
                company_hits += 1
                if comp_info.get("sector") and not item.get("sector"):
                    item["sector"] = comp_info["sector"]
                if comp_info.get("quality") == "STRONG":
                    w = round(float(weights.get("dhan_fundamental_bullish", 1.0)) * scale, 2)
                    added_score += w
                    item["long_term_score"] = round(float(item.get("long_term_score") or 0.0) + abs(w), 2)
                    new_signals.append({
                        "type": "Dhan Fundamental Quality",
                        "direction": "BULLISH",
                        "value": comp_info.get("summary") or "Strong ROE & Institutional Backing",
                        "weight": w,
                    })
                elif comp_info.get("quality") == "WEAK":
                    w = round(float(weights.get("dhan_fundamental_bearish", -1.0)) * scale, 2)
                    added_score += w
                    new_signals.append({
                        "type": "Dhan Fundamental Caution",
                        "direction": "BEARISH",
                        "value": comp_info.get("summary") or "Weak ROE / High Debt",
                        "weight": w,
                    })

        # --- Stream E: CAS Live Feed (Closing Auction Order-Book Imbalance & BTST) ---
        cas = cas_map.get(clean)
        if cas:
            cas_hits += 1
            ratio = cas.get("buy_sell_ratio") or 0.0
            iep = cas.get("iep")
            iep_pct = cas.get("iep_vs_ref_pct") or 0.0
            if cas.get("btst_signal") == "BULLISH_BTST":
                w = round(float(weights.get("dhan_cas_bullish", 1.75)) * scale, 2)
                added_score += w
                item["short_term_score"] = round(float(item.get("short_term_score") or 0.0) + w, 2)
                iep_txt = f" · IEP ₹{iep} ({iep_pct:+.2f}%)" if iep else ""
                new_signals.append({
                    "type": "CAS Auction Imbalance (BTST Bullish)",
                    "direction": "BULLISH",
                    "value": f"Buy/Sell {ratio:.2f}x{iep_txt}",
                    "weight": w,
                })
            elif cas.get("btst_signal") == "BEARISH_CLOSE":
                w = round(float(weights.get("dhan_cas_bearish", -1.75)) * scale, 2)
                added_score += w
                iep_txt = f" · IEP ₹{iep} ({iep_pct:+.2f}%)" if iep else ""
                new_signals.append({
                    "type": "CAS Auction Pressure (Bearish)",
                    "direction": "BEARISH",
                    "value": f"Buy/Sell {ratio:.2f}x{iep_txt}",
                    "weight": w,
                })

        # --- Stream F: Market Quote Depth Imbalance & Session VWAP ---
        qd = quote_map.get(clean)
        if qd:
            quote_depth_hits += 1

        existing_fc = item.get("flow_confluence") if isinstance(item.get("flow_confluence"), dict) else None
        merged_fc = existing_fc
        if qd:
            dhan_ltp = float(qd.get("dhan_ltp") or 0.0)
            if dhan_ltp > 0 and price > 0 and abs(dhan_ltp - price) / price <= 0.25:
                item["price"] = round(dhan_ltp, 2)
                price = round(dhan_ltp, 2)
            eff_ltp = dhan_ltp if dhan_ltp > 0 else price
            eff_vwap = qd.get("dhan_vwap") or (existing_fc.get("vwap") if existing_fc else None)
            eff_poc = existing_fc.get("poc") if existing_fc else None
            eff_buy = existing_fc.get("buy_pct") if existing_fc else None
            eff_cvd = existing_fc.get("cvd") if existing_fc else None
            eff_imb = (
                qd.get("book_imbalance_pct")
                if qd.get("book_imbalance_pct") is not None
                else (existing_fc.get("book_imbalance_pct") if existing_fc else None)
            )
            # Keep 20d profile volume paired with 20d CVD so threshold scale stays consistent
            eff_vol = (existing_fc.get("volume") if existing_fc else None) or qd.get("volume")
            merged_fc = evaluate_flow_confluence(
                ltp=eff_ltp,
                vwap=eff_vwap,
                poc=eff_poc,
                buy_pct=eff_buy,
                cvd=eff_cvd,
                volume=eff_vol,
                book_imbalance_pct=eff_imb,
            )
            item["flow_confluence"] = merged_fc

        # Apply score adjustments & build price projection when any Dhan stream matched
        has_any_dhan = bool(new_signals or mover_tags or nw or tech_info or comp_info or cas or qd)
        if not has_any_dhan:
            continue

        enriched_count += 1
        if new_signals:
            item["signals"] = list(item.get("signals") or []) + new_signals
            _reclassify_item(item, float(item.get("score") or 0.0) + added_score)

        # Calibrate Price Prediction & Trade Plan using CAS IEP + Dhan Pivot R1/R2/S1 + News/Tech Momentum
        tp = dict(item.get("trade_plan") or {})
        pivots = tech_info.get("pivots") or {}
        piv_r1 = pivots.get("r1")
        piv_r2 = pivots.get("r2")
        piv_s1 = pivots.get("s1")

        predicted_next_open: Optional[float] = None
        basis_parts: list[str] = []

        if cas and cas.get("iep") and cas["iep"] > 0:
            # Project next session opening from Closing Auction IEP + order-book imbalance drift
            imb_drift = 0.0
            if cas.get("btst_signal") == "BULLISH_BTST":
                imb_drift = min(0.008, max(0.0025, ((cas.get("buy_sell_ratio") or 1.35) - 1.0) * 0.004))
            elif cas.get("btst_signal") == "BEARISH_CLOSE":
                imb_drift = -min(0.008, max(0.0025, (1.0 - min(cas.get("buy_sell_ratio") or 0.7, 0.95)) * 0.006))
            predicted_next_open = round(float(cas["iep"]) * (1.0 + imb_drift), 2)
            basis_parts.append(f"CAS IEP ₹{cas['iep']} ({cas.get('buy_sell_ratio', 1.0):.2f}x depth)")
        elif price > 0 and abs(float(item.get("score") or 0.0)) >= 2.0:
            atr = float(tp.get("atr_14") or (price * 0.015))
            dir_sign = 1.0 if float(item.get("score") or 0.0) > 0 else -1.0
            catalyst_mult = 0.30 if (nw and nw.get("sentiment") in ("POSITIVE", "NEGATIVE")) else 0.18
            predicted_next_open = round(price + dir_sign * atr * catalyst_mult, 2)
            basis_parts.append("ATR + Dhan momentum drift")

        # Blend Dhan Pivot R1/S1 into Trade Plan Target 1 when aligned and realistic (within 0.6% - 8% of price)
        if tp and price > 0:
            is_bull = float(item.get("score") or 0.0) >= 0
            if is_bull and piv_r1 and price * 1.006 <= piv_r1 <= price * 1.08:
                blended_t1 = round((float(tp.get("target_1") or piv_r1) * 0.6) + (piv_r1 * 0.4), 2)
                if blended_t1 > price:
                    tp["target_1"] = blended_t1
                    basis_parts.append(f"Pivot R1 ₹{piv_r1}")
                if piv_r2 and piv_r2 > tp["target_1"] and piv_r2 <= price * 1.14:
                    tp["target_2"] = round((float(tp.get("target_2") or piv_r2) * 0.5) + (piv_r2 * 0.5), 2)
            elif (not is_bull) and piv_s1 and price * 0.92 <= piv_s1 <= price * 0.994:
                blended_t1 = round((float(tp.get("target_1") or piv_s1) * 0.6) + (piv_s1 * 0.4), 2)
                if blended_t1 < price:
                    tp["target_1"] = blended_t1
                    basis_parts.append(f"Pivot S1 ₹{piv_s1}")
            item["trade_plan"] = tp

        low_proj = piv_s1 if (piv_s1 and price > 0 and piv_s1 < price) else tp.get("stop_loss")
        high_proj = tp.get("target_1") or piv_r1
        pred_range = (
            [round(float(low_proj), 2), round(float(high_proj), 2)]
            if (low_proj and high_proj)
            else None
        )

        item["dhan_intel"] = {
            "news_sentiment": nw.get("sentiment") if nw else None,
            "latest_headline": nw.get("latest_headline") if nw else None,
            "mover_tags": mover_tags,
            "tech_consensus": tech_info.get("consensus") if tech_info else None,
            "tech_bullish_count": tech_info.get("bullish_count") if tech_info else None,
            "tech_bearish_count": tech_info.get("bearish_count") if tech_info else None,
            "tech_total_votes": tech_info.get("total_votes") if tech_info else None,
            "adx_14": tech_info.get("adx_14") if tech_info else None,
            "pivot_s1": piv_s1,
            "pivot_r1": piv_r1,
            "pivot_r2": piv_r2,
            "roe": comp_info.get("roe") if comp_info else None,
            "pe_ratio": comp_info.get("pe_ratio") if comp_info else None,
            "debt_to_equity": comp_info.get("debt_to_equity") if comp_info else None,
            "institutional_holding_pct": comp_info.get("institutional_holding_pct") if comp_info else None,
            "fundamental_quality": comp_info.get("quality") if comp_info else None,
            "cas_active": bool(cas and cas.get("cas_active")),
            "cas_iep": cas.get("iep") if cas else None,
            "cas_reference_price": cas.get("reference_price") if cas else None,
            "cas_iep_vs_ref_pct": cas.get("iep_vs_ref_pct") if cas else None,
            "cas_buy_sell_ratio": cas.get("buy_sell_ratio") if cas else None,
            "cas_imbalance_qty": cas.get("imbalance_qty") if cas else None,
            "btst_signal": cas.get("btst_signal") if cas else None,
            "flow_label": merged_fc.get("label") if merged_fc else None,
            "flow_side": merged_fc.get("side") if merged_fc else None,
            "flow_agree": merged_fc.get("agree") if merged_fc else None,
            "flow_total": merged_fc.get("total_checks") if merged_fc else None,
            "flow_strength": merged_fc.get("strength_score") if merged_fc else None,
            "book_imbalance_pct": (
                qd.get("book_imbalance_pct")
                if qd and qd.get("book_imbalance_pct") is not None
                else (merged_fc.get("book_imbalance_pct") if merged_fc else None)
            ),
            "vwap": merged_fc.get("vwap") if merged_fc else None,
            "poc": merged_fc.get("poc") if merged_fc else None,
            "predicted_next_open": predicted_next_open,
            "predicted_price_range": pred_range,
            "prediction_basis": " + ".join(basis_parts) if basis_parts else None,
        }

    apply_p90_flow_strength(items_by_ticker.values())
    for item in items_by_ticker.values():
        di = item.get("dhan_intel")
        fc = item.get("flow_confluence")
        if isinstance(di, dict) and isinstance(fc, dict):
            di["flow_strength"] = fc.get("strength_score")

    return {
        "enabled": True,
        "enriched_count": enriched_count,
        "movers_matched": mover_hits,
        "news_catalysts": news_hits,
        "tech_24_evaluated": tech_hits,
        "company_fundamentals_evaluated": company_hits,
        "cas_live_matched": cas_hits,
        "quote_depth_matched": quote_depth_hits,
        "cas_window_active": is_cas_auction_window_ist(),
    }
