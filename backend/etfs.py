"""NSE ETF Research & Comparison Engine (CNC Delivery Swing Focus, ₹0 AI cost).

Provides live OHLCV-backed analytics across liquid NSE broad-market, sector,
factor, and defensive ETFs:
- Multi-horizon returns (1D, 1W, 1M, 3M, 6M, 1Y)
- Risk metrics (20D annualized volatility, 1Y max drawdown)
- Liquidity metrics (20D average daily traded value in ₹ Cr)
- Technicals (RSI 14, EMA 20/50, SMA 200) & standardized 4-level signals
  (STRONG BUY | BUY | HOLD | SELL | STRONG SELL — CNC delivery, no shorts)
- Side-by-side ETF comparator (detects same-index duplicates like AUTOBEES vs AUTOIETF)
- Nifty 50 vs Nifty 100 & Cash Shares vs ETFs risk ladder guide
"""

from __future__ import annotations

import math
from typing import Any, Optional

import numpy as np
import pandas as pd

from backend.market_cache import prefetch_histories
from backend.signal_primitives import wilder_rsi
from tradingagents.utils.ticker import normalize_ticker

# Curated liquid NSE ETF catalog (CNC delivery eligible, no F&O / expiry needed)
ETF_CATALOG: list[dict[str, Any]] = [
    # Broad market
    {"symbol": "NIFTYBEES", "index": "Nifty 50", "category": "broad", "fund": "Nippon India", "expense_ratio": 0.04, "risk": "Low"},
    {"symbol": "JUNIORBEES", "index": "Nifty Next 50", "category": "broad", "fund": "Nippon India", "expense_ratio": 0.15, "risk": "High"},
    {"symbol": "NIF100IETF", "index": "Nifty 100", "category": "broad", "fund": "ICICI Prudential", "expense_ratio": 0.15, "risk": "Low"},
    {"symbol": "MONIFTY500", "index": "Nifty 500", "category": "broad", "fund": "Motilal Oswal", "expense_ratio": 0.20, "risk": "High"},
    {"symbol": "MID150BEES", "index": "Nifty Midcap 150", "category": "broad", "fund": "Nippon India", "expense_ratio": 0.21, "risk": "High"},
    {"symbol": "HDFCSML250", "index": "Nifty Smallcap 250", "category": "broad", "fund": "HDFC MF", "expense_ratio": 0.25, "risk": "Very High"},
    # Sectors
    {"symbol": "BANKBEES", "index": "Nifty Bank", "category": "sector", "fund": "Nippon India", "expense_ratio": 0.19, "risk": "Moderate"},
    {"symbol": "AUTOBEES", "index": "Nifty Auto", "category": "sector", "fund": "Nippon India", "expense_ratio": 0.23, "risk": "High"},
    {"symbol": "AUTOIETF", "index": "Nifty Auto", "category": "sector", "fund": "ICICI Prudential", "expense_ratio": 0.21, "risk": "High"},
    {"symbol": "ITBEES", "index": "Nifty IT", "category": "sector", "fund": "Nippon India", "expense_ratio": 0.22, "risk": "High"},
    {"symbol": "PHARMABEES", "index": "Nifty Pharma", "category": "sector", "fund": "Nippon India", "expense_ratio": 0.22, "risk": "Moderate"},
    {"symbol": "PSUBNKBEES", "index": "Nifty PSU Bank", "category": "sector", "fund": "Nippon India", "expense_ratio": 0.49, "risk": "Very High"},
    {"symbol": "FMCGIETF", "index": "Nifty FMCG", "category": "sector", "fund": "ICICI Prudential", "expense_ratio": 0.22, "risk": "Moderate"},
    {"symbol": "METAL", "index": "Nifty Metal", "category": "sector", "fund": "ICICI Prudential", "expense_ratio": 0.25, "risk": "Very High"},
    {"symbol": "MODEFENCE", "index": "Nifty India Defence", "category": "sector", "fund": "Motilal Oswal", "expense_ratio": 0.40, "risk": "Very High"},
    {"symbol": "CPSEETF", "index": "Nifty CPSE", "category": "sector", "fund": "Nippon India", "expense_ratio": 0.05, "risk": "High"},
    {"symbol": "INFRABEES", "index": "Nifty Infrastructure", "category": "sector", "fund": "Nippon India", "expense_ratio": 0.40, "risk": "High"},
    {"symbol": "CONSUMBEES", "index": "Nifty India Consumption", "category": "sector", "fund": "Nippon India", "expense_ratio": 0.25, "risk": "Moderate"},
    # Factor / smart beta
    {"symbol": "ALPHA", "index": "Nifty Alpha 50", "category": "factor", "fund": "Kotak MF", "expense_ratio": 0.30, "risk": "Very High"},
    {"symbol": "LOWVOLIETF", "index": "Nifty 100 Low Vol 30", "category": "factor", "fund": "ICICI Prudential", "expense_ratio": 0.25, "risk": "Low"},
    {"symbol": "MOM30IETF", "index": "Nifty 200 Momentum 30", "category": "factor", "fund": "ICICI Prudential", "expense_ratio": 0.25, "risk": "High"},
    {"symbol": "NV20IETF", "index": "Nifty 50 Value 20", "category": "factor", "fund": "ICICI Prudential", "expense_ratio": 0.25, "risk": "Moderate"},
    # Defensive / Hedge
    {"symbol": "GOLDBEES", "index": "Domestic Gold", "category": "defensive", "fund": "Nippon India", "expense_ratio": 0.80, "risk": "Low"},
    {"symbol": "SILVERBEES", "index": "Domestic Silver", "category": "defensive", "fund": "Nippon India", "expense_ratio": 0.56, "risk": "Moderate"},
    {"symbol": "LIQUIDBEES", "index": "NIFTY 1D Rate", "category": "defensive", "fund": "Nippon India", "expense_ratio": 0.65, "risk": "Lowest"},
]

ETF_BY_SYMBOL: dict[str, dict[str, Any]] = {e["symbol"]: e for e in ETF_CATALOG}

RISK_LADDER: list[dict[str, str]] = [
    {"tier": "1", "bucket": "LIQUIDBEES (Cash / Overnight)", "examples": "LIQUIDBEES", "risk": "Lowest", "note": "Park idle cash during downtrends."},
    {"tier": "2", "bucket": "Gold Hedge", "examples": "GOLDBEES", "risk": "Low", "note": "Uncorrelated diversifier; still fluctuates."},
    {"tier": "3", "bucket": "Nifty 50 / Low-Vol ETFs", "examples": "NIFTYBEES, LOWVOLIETF", "risk": "Low", "note": "Best liquidity & tightest spreads for CNC swing."},
    {"tier": "4", "bucket": "Nifty 100 / Next 50 / Midcap ETFs", "examples": "NIF100IETF, JUNIORBEES, MID150BEES", "risk": "Moderate–High", "note": "More volatile than Nifty 50; check iNAV & volume."},
    {"tier": "5", "bucket": "Sector ETFs", "examples": "BANKBEES, AUTOBEES, ITBEES, PHARMABEES", "risk": "High", "note": "No single-stock blowup, but whole sector moves together."},
    {"tier": "6", "bucket": "Nifty 50 / 100 Single Cash Shares", "examples": "RELIANCE, HDFCBANK, TCS, INFY", "risk": "High", "note": "Higher swing upside, but earnings/company gaps hit hard."},
    {"tier": "7", "bucket": "Mid / Small-Cap Single Shares", "examples": "Individual mid/small caps", "risk": "Very High", "note": "Highest upside & highest circuit/blowup risk."},
]

NIFTY50_VS_100: list[dict[str, str]] = [
    {"factor": "Single-company shock", "shares": "Blue-chips can still gap -6% to -15% on results", "etf": "Spread across 50 or 100 companies"},
    {"factor": "Nifty 50 vs Nifty 100 risk", "shares": "Next 50 names swing harder than Nifty 50", "etf": "NIFTYBEES slightly lower risk than NIF100IETF"},
    {"factor": "CNC Liquidity & Spread", "shares": "Very liquid on large caps", "etf": "NIFTYBEES far more liquid than NIF100IETF"},
    {"factor": "Market-wide crash", "shares": "Falls (often harder than index)", "etf": "Falls with the index (cash/SL still needed)"},
    {"factor": "Swing upside", "shares": "Higher single-stock rallies", "etf": "Smoother, steadier 3%–8% swings"},
]


def _ret_pct(closes: np.ndarray, bars_back: int) -> Optional[float]:
    if len(closes) <= bars_back or closes[-bars_back - 1] <= 0:
        return None
    return round(float((closes[-1] - closes[-bars_back - 1]) / closes[-bars_back - 1] * 100.0), 2)


def _ema(arr: np.ndarray, span: int) -> Optional[float]:
    if len(arr) < span:
        return None
    val = float(pd.Series(arr).ewm(span=span, adjust=False).mean().iloc[-1])
    return round(val, 2) if math.isfinite(val) else None


def _compute_etf_metrics(meta: dict[str, Any], df: Optional[pd.DataFrame]) -> dict[str, Any]:
    base = {
        **meta,
        "price": None,
        "ret_1d": None,
        "ret_1w": None,
        "ret_1m": None,
        "ret_3m": None,
        "ret_6m": None,
        "ret_1y": None,
        "vol_20d_pct": None,
        "max_dd_1y_pct": None,
        "avg_value_cr": None,
        "liquidity": "UNKNOWN",
        "rsi": None,
        "ema20": None,
        "ema50": None,
        "sma200": None,
        "dist_52w_high_pct": None,
        "signal": "HOLD",
        "score": 0.0,
        "reason": "No market data available yet",
        "available": False,
    }
    if df is None or df.empty or "Close" not in df.columns:
        return base

    clean = df.dropna(subset=["Close"])
    if len(clean) < 5:
        return base

    closes = clean["Close"].to_numpy(dtype=float)
    volumes = clean["Volume"].to_numpy(dtype=float) if "Volume" in clean.columns else np.zeros_like(closes)
    highs = clean["High"].to_numpy(dtype=float) if "High" in clean.columns else closes

    price = float(closes[-1])
    if price <= 0 or not math.isfinite(price):
        return base

    # Volatility (20D annualized %)
    vol_20d: Optional[float] = None
    if len(closes) >= 21:
        rets = np.diff(closes[-21:]) / np.where(closes[-21:-1] > 0, closes[-21:-1], 1.0)
        std = float(np.std(rets, ddof=1))
        if math.isfinite(std):
            vol_20d = round(std * math.sqrt(252.0) * 100.0, 1)

    # 1Y Max Drawdown %
    running_max = np.maximum.accumulate(closes)
    dds = (closes - running_max) / np.where(running_max > 0, running_max, 1.0) * 100.0
    max_dd = round(float(np.min(dds)), 1)

    # 20D avg daily traded value (₹ Cr)
    tail_n = min(20, len(closes))
    avg_val_cr = round(float(np.mean(closes[-tail_n:] * volumes[-tail_n:]) / 1e7), 2)
    if avg_val_cr >= 5.0:
        liq = "HIGH"
    elif avg_val_cr >= 1.0:
        liq = "MEDIUM"
    else:
        liq = "THIN"

    # Technicals
    rsi_val: Optional[float] = None
    try:
        r = wilder_rsi(closes, period=14)
        if r is not None and math.isfinite(r):
            rsi_val = round(float(r), 1)
    except Exception:
        rsi_val = None

    ema20 = _ema(closes, 20)
    ema50 = _ema(closes, 50)
    sma200 = round(float(np.mean(closes[-200:])), 2) if len(closes) >= 200 else None
    high_52w = float(np.max(highs)) if len(highs) else price
    dist_52h = round((price - high_52w) / high_52w * 100.0, 1) if high_52w > 0 else 0.0

    # Standardized 4-level CNC swing signal (STRONG BUY / BUY / HOLD / SELL / STRONG SELL)
    score = 0.0
    reasons: list[str] = []
    if meta["symbol"] == "LIQUIDBEES":
        sig = "HOLD"
        reasons.append("Cash parking ETF — low drawdown")
    else:
        if ema20 and ema50:
            if price > ema20 > ema50:
                score += 1.5
                reasons.append("Above EMA20 & EMA50")
            elif price > ema50:
                score += 0.75
                reasons.append("Above EMA50")
            elif price < ema20 < ema50:
                score -= 1.5
                reasons.append("Below EMA20 & EMA50")
            else:
                score -= 0.5
        if sma200:
            if price > sma200:
                score += 1.0
                reasons.append("Above SMA200")
            else:
                score -= 1.0
                reasons.append("Below SMA200")
        if rsi_val is not None:
            if rsi_val <= 32:
                score += 1.5
                reasons.append(f"RSI oversold ({rsi_val})")
            elif 42 <= rsi_val <= 62 and ema50 and price >= ema50:
                score += 0.75
                reasons.append(f"Healthy pullback RSI ({rsi_val})")
            elif rsi_val >= 72:
                score -= 1.25
                reasons.append(f"RSI overbought ({rsi_val})")
        ret_1m = _ret_pct(closes, 21)
        if ret_1m is not None:
            if ret_1m >= 3.0 and (rsi_val is None or rsi_val < 70):
                score += 0.5
            elif ret_1m <= -5.0 and (rsi_val is None or rsi_val > 35):
                score -= 0.5

        score = round(score, 2)
        if score >= 3.0:
            sig = "STRONG BUY"
        elif score >= 1.5:
            sig = "BUY"
        elif score <= -2.5:
            sig = "STRONG SELL"
        elif score <= -1.25:
            sig = "SELL"
        else:
            sig = "HOLD"

    return {
        **meta,
        "price": round(price, 2),
        "ret_1d": _ret_pct(closes, 1),
        "ret_1w": _ret_pct(closes, 5),
        "ret_1m": _ret_pct(closes, 21),
        "ret_3m": _ret_pct(closes, 63),
        "ret_6m": _ret_pct(closes, 126),
        "ret_1y": _ret_pct(closes, 240) if len(closes) > 240 else _ret_pct(closes, len(closes) - 1),
        "vol_20d_pct": vol_20d,
        "max_dd_1y_pct": max_dd,
        "avg_value_cr": avg_val_cr,
        "liquidity": liq,
        "rsi": rsi_val,
        "ema20": ema20,
        "ema50": ema50,
        "sma200": sma200,
        "dist_52w_high_pct": dist_52h,
        "signal": sig,
        "score": round(score, 2),
        "reason": " · ".join(reasons) if reasons else "Balanced range",
        "available": True,
    }


def get_etf_overview(force_refresh: bool = False) -> dict[str, Any]:
    symbols = [e["symbol"] for e in ETF_CATALOG]
    frames = prefetch_histories(
        symbols,
        period="1y",
        interval="1d",
        max_workers=8,
        force_refresh=force_refresh,
    )
    rows: list[dict[str, Any]] = []
    for meta in ETF_CATALOG:
        sym = normalize_ticker(meta["symbol"])
        df = frames.get(sym)
        rows.append(_compute_etf_metrics(meta, df))

    counts = {
        "total": len(rows),
        "broad": sum(1 for r in rows if r["category"] == "broad"),
        "sector": sum(1 for r in rows if r["category"] == "sector"),
        "factor": sum(1 for r in rows if r["category"] == "factor"),
        "defensive": sum(1 for r in rows if r["category"] == "defensive"),
        "strong_buy": sum(1 for r in rows if r["signal"] == "STRONG BUY"),
        "buy": sum(1 for r in rows if r["signal"] == "BUY"),
        "hold": sum(1 for r in rows if r["signal"] == "HOLD"),
        "sell": sum(1 for r in rows if r["signal"] == "SELL"),
        "strong_sell": sum(1 for r in rows if r["signal"] == "STRONG SELL"),
        "high_liquidity": sum(1 for r in rows if r["liquidity"] == "HIGH"),
    }

    return {
        "etfs": rows,
        "counts": counts,
        "risk_ladder": RISK_LADDER,
        "nifty50_vs_100": NIFTY50_VS_100,
    }


def compare_etfs(symbol_a: str, symbol_b: str) -> dict[str, Any]:
    sa = symbol_a.strip().upper().replace(".NS", "").replace(".BO", "")
    sb = symbol_b.strip().upper().replace(".NS", "").replace(".BO", "")
    meta_a = ETF_BY_SYMBOL.get(sa, {"symbol": sa, "index": "Unknown", "category": "custom", "fund": "—", "expense_ratio": None, "risk": "—"})
    meta_b = ETF_BY_SYMBOL.get(sb, {"symbol": sb, "index": "Unknown", "category": "custom", "fund": "—", "expense_ratio": None, "risk": "—"})

    frames = prefetch_histories([sa, sb], period="1y", interval="1d", max_workers=2)
    a = _compute_etf_metrics(meta_a, frames.get(normalize_ticker(sa)))
    b = _compute_etf_metrics(meta_b, frames.get(normalize_ticker(sb)))

    same_index = bool(
        a.get("index")
        and b.get("index")
        and a["index"] != "Unknown"
        and str(a["index"]).lower() == str(b["index"]).lower()
    )
    av_a = float(a.get("avg_value_cr") or 0.0)
    av_b = float(b.get("avg_value_cr") or 0.0)
    liq_winner = sa if av_a > av_b else (sb if av_b > av_a else None)
    er_a = a.get("expense_ratio")
    er_b = b.get("expense_ratio")
    er_winner = sa if (er_a is not None and er_b is not None and er_a < er_b) else (sb if (er_a is not None and er_b is not None and er_b < er_a) else None)

    verdict_parts: list[str] = []
    if same_index:
        verdict_parts.append(f"Both track **{a['index']}** — no need to hold both for diversification.")
    if liq_winner:
        verdict_parts.append(f"**{liq_winner}** has higher 20D traded value (better for CNC swing trading & tighter spreads).")
    if er_winner and er_winner != liq_winner:
        verdict_parts.append(f"**{er_winner}** has the slightly lower expense ratio (matters mostly for multi-year holds).")
    if not verdict_parts:
        verdict_parts.append("Always check live iNAV and place CNC LIMIT orders.")

    return {
        "a": a,
        "b": b,
        "same_index": same_index,
        "liquidity_winner": liq_winner,
        "expense_winner": er_winner,
        "verdict": " ".join(verdict_parts),
    }
