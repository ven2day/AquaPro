"""NSE Bhavcopy Cash-Market Delivery Volume & Institutional Accumulation Tracker.

Downloads `sec_bhavdata_full_<ddmmyyyy>.csv` from NSE India archives (one ~400KB file
covers all ~2,800 EQ-series equities for a trading day), persists into SQLite
`nse_delivery_cache`, and computes per-symbol Delivery Qty Z-scores and
Silent Accumulation / Distribution warnings.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
import io
import logging
import math
import os
import threading
import time
from typing import Any

import numpy as np
import pandas as pd
import requests

from backend.db import ensure_db, get_db
from tradingagents.utils.market_calendar import IST, is_trading_day

logger = logging.getLogger("aquapro.nse_delivery")

_LOCK = threading.Lock()
_LAST_SYNC_MONO: float = 0.0
_MISSING_DATE_CACHE: set[str] = set()
_NSE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/csv,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Referer": "https://www.nseindia.com/",
}


def _clean_sym(symbol: str) -> str:
    return str(symbol or "").strip().upper().replace(".NS", "").replace(".BO", "")


def _fetch_single_bhavcopy(dt: date) -> tuple[str, list[tuple[str, str, float, float, float, float]]]:
    """Download one day's sec_bhavdata_full CSV and return normalized EQ tuples."""
    iso = dt.isoformat()
    ds = dt.strftime("%d%m%Y")
    url = f"https://archives.nseindia.com/products/content/sec_bhavdata_full_{ds}.csv"
    resp = requests.get(url, headers=_NSE_HEADERS, timeout=6.0)
    if resp.status_code != 200 or not resp.text or "DELIV_QTY" not in resp.text[:400]:
        return iso, []

    df = pd.read_csv(io.StringIO(resp.text))
    df.columns = [str(c).strip() for c in df.columns]
    if "SERIES" not in df.columns or "SYMBOL" not in df.columns:
        return iso, []

    df["SERIES"] = df["SERIES"].astype(str).str.strip()
    eq = df[df["SERIES"] == "EQ"].copy()
    if eq.empty:
        return iso, []

    rows: list[tuple[str, str, float, float, float, float]] = []
    for sym, close_v, trd_v, dqty_v, dpct_v in zip(
        eq["SYMBOL"],
        eq["CLOSE_PRICE"],
        eq["TTL_TRD_QNTY"],
        eq["DELIV_QTY"],
        eq["DELIV_PER"],
    ):
        s_clean = _clean_sym(sym)
        if not s_clean:
            continue
        try:
            c_f = float(close_v)
            t_f = float(trd_v)
            dq_s = str(dqty_v).strip()
            dp_s = str(dpct_v).strip()
            if dq_s in ("", "-", "nan", "NaN") or dp_s in ("", "-", "nan", "NaN"):
                continue
            dq_f = float(dq_s)
            dp_f = float(dp_s)
            if math.isfinite(c_f) and math.isfinite(dq_f) and math.isfinite(dp_f) and dq_f >= 0:
                rows.append((s_clean, iso, c_f, t_f, dq_f, dp_f))
        except Exception:
            continue
    return iso, rows


def refresh_nse_delivery_cache(days_back: int = 32, max_downloads: int = 20) -> dict[str, Any]:
    """Incrementally backfill missing trading days of NSE Bhavcopy delivery data."""
    global _LAST_SYNC_MONO
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return {"skipped": "pytest", "inserted_dates": 0}

    ensure_db()
    now_ist = datetime.now(IST)
    today = now_ist.date()

    # Before 18:15 IST, today's full sec_bhavdata isn't usually published yet
    end_dt = today if (now_ist.hour > 18 or (now_ist.hour == 18 and now_ist.minute >= 15)) else (today - timedelta(days=1))

    candidate_dates: list[date] = []
    cur = end_dt
    for _ in range(max(10, days_back)):
        if is_trading_day(cur) and cur.isoformat() not in _MISSING_DATE_CACHE:
            candidate_dates.append(cur)
        cur -= timedelta(days=1)

    with get_db() as conn:
        existing_rows = conn.execute(
            "SELECT DISTINCT trade_date FROM nse_delivery_cache WHERE trade_date >= ?",
            ((end_dt - timedelta(days=days_back + 5)).isoformat(),),
        ).fetchall()
    existing_dates = {str(r["trade_date"]) for r in existing_rows}

    to_fetch = [d for d in candidate_dates if d.isoformat() not in existing_dates][:max_downloads]
    if not to_fetch:
        _LAST_SYNC_MONO = time.monotonic()
        return {"already_cached": len(existing_dates), "inserted_dates": 0}

    inserted_dates = 0
    total_rows = 0
    all_tuples: list[tuple[str, str, float, float, float, float]] = []

    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = {pool.submit(_fetch_single_bhavcopy, d): d for d in to_fetch}
        for fut in as_completed(futs):
            d = futs[fut]
            try:
                iso, rows = fut.result()
                if rows:
                    all_tuples.extend(rows)
                    inserted_dates += 1
                else:
                    # Only negative-cache older dates (not today/yesterday in case NSE publishes late)
                    if (today - d).days >= 2:
                        _MISSING_DATE_CACHE.add(iso)
            except Exception as exc:
                logger.debug("NSE bhavcopy fetch failed for %s: %s", d, exc)

    if all_tuples:
        with get_db() as conn:
            conn.executemany(
                """INSERT OR REPLACE INTO nse_delivery_cache
                   (symbol, trade_date, close_price, ttl_trd_qty, deliv_qty, deliv_pct)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                all_tuples,
            )
        total_rows = len(all_tuples)

    _LAST_SYNC_MONO = time.monotonic()
    return {
        "inserted_dates": inserted_dates,
        "inserted_rows": total_rows,
        "cached_dates": len(existing_dates) + inserted_dates,
    }


def ensure_delivery_cache_warm(min_dates: int = 10) -> None:
    """Refresh NSE delivery history if empty or stale (>4 hours since check)."""
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return
    with _LOCK:
        if (time.monotonic() - _LAST_SYNC_MONO) < 14400.0 and _LAST_SYNC_MONO > 0:
            return
        try:
            ensure_db()
            with get_db() as conn:
                cnt = conn.execute("SELECT COUNT(DISTINCT trade_date) AS n FROM nse_delivery_cache").fetchone()["n"]
            if int(cnt or 0) < min_dates or (time.monotonic() - _LAST_SYNC_MONO) >= 14400.0:
                refresh_nse_delivery_cache(days_back=34, max_downloads=22)
        except Exception as exc:
            logger.debug("Delivery cache warm skipped: %s", exc)


def get_delivery_metrics_batch(symbols: list[str]) -> dict[str, dict[str, Any]]:
    """Compute delivery %, delivery quantity Z-score & Silent Accumulation tags in one SQL query."""
    clean_syms = list(dict.fromkeys(_clean_sym(s) for s in symbols if _clean_sym(s)))
    if not clean_syms:
        return {}

    ensure_db()
    by_sym: dict[str, list[tuple[str, float, float, float, float]]] = {}

    with get_db() as conn:
        for i in range(0, len(clean_syms), 400):
            chunk = clean_syms[i : i + 400]
            placeholders = ",".join("?" for _ in chunk)
            rows = conn.execute(
                f"""SELECT symbol, trade_date, close_price, ttl_trd_qty, deliv_qty, deliv_pct
                    FROM nse_delivery_cache
                    WHERE symbol IN ({placeholders})
                    ORDER BY symbol ASC, trade_date ASC""",
                chunk,
            ).fetchall()
            for r in rows:
                sym = str(r["symbol"]).upper()
                by_sym.setdefault(sym, []).append((
                    str(r["trade_date"]),
                    float(r["close_price"] or 0.0),
                    float(r["ttl_trd_qty"] or 0.0),
                    float(r["deliv_qty"] or 0.0),
                    float(r["deliv_pct"] or 0.0),
                ))

    out: dict[str, dict[str, Any]] = {}
    for sym, pts in by_sym.items():
        if len(pts) < 5:
            continue
        pts = pts[-25:]
        latest_dt, latest_close, latest_trd, latest_dqty, latest_dpct = pts[-1]
        prev_close = pts[-2][1] if len(pts) >= 2 else latest_close
        anchor_5d = pts[-6][1] if len(pts) >= 6 else pts[0][1]

        ret_1d = ((latest_close / prev_close) - 1.0) * 100.0 if prev_close > 0 else 0.0
        ret_5d = ((latest_close / anchor_5d) - 1.0) * 100.0 if anchor_5d > 0 else 0.0

        hist_pts = pts[:-1] if len(pts) >= 6 else pts
        dqtys = np.asarray([p[3] for p in hist_pts], dtype=np.float64)
        dpcts = np.asarray([p[4] for p in hist_pts], dtype=np.float64)

        avg_dqty = float(np.mean(dqtys)) if len(dqtys) > 0 else 0.0
        std_dqty = float(np.std(dqtys)) if len(dqtys) > 1 else 0.0
        avg_dpct = float(np.mean(dpcts)) if len(dpcts) > 0 else 0.0
        std_eff = max(std_dqty, avg_dqty * 0.10)

        deliv_z = (latest_dqty - avg_dqty) / std_eff if std_eff > 1e-6 else 0.0
        deliv_ratio = latest_dqty / avg_dqty if avg_dqty > 0 else 1.0

        # Check recent 3-day sustained delivery elevation too
        recent3_z = max(
            ((p[3] - avg_dqty) / std_eff if std_eff > 1e-6 else 0.0)
            for p in pts[-3:]
        )

        # Classification: institutional accumulation vs distribution (guard split/bonus drops)
        tag = "NORMAL"
        likely_split = ret_1d <= -35.0 and deliv_ratio >= 1.8
        if likely_split:
            tag = "CORPORATE_ACTION_OR_SPLIT"
        elif deliv_z >= 1.5 or deliv_ratio >= 1.7:
            if ret_1d <= -1.2 or ret_5d <= -3.5:
                tag = "DISTRIBUTION_WARNING"
            elif abs(ret_5d) <= 4.5 and ret_1d >= -0.6:
                tag = "SILENT_ACCUMULATION"
            elif ret_1d > 1.2:
                tag = "HIGH_DELIV_BREAKOUT"
        elif latest_dpct >= max(65.0, avg_dpct + 10.0) and abs(ret_5d) <= 4.0 and deliv_ratio >= 1.25:
            tag = "SILENT_ACCUMULATION"

        out[sym] = {
            "symbol": sym,
            "as_of_date": latest_dt,
            "sample_days": len(pts),
            "latest_deliv_pct": round(latest_dpct, 2),
            "avg_20d_deliv_pct": round(avg_dpct, 2),
            "latest_deliv_qty": int(round(latest_dqty)),
            "avg_20d_deliv_qty": int(round(avg_dqty)),
            "deliv_ratio": round(deliv_ratio, 2),
            "deliv_qty_zscore": round(deliv_z, 2),
            "recent3_max_zscore": round(recent3_z, 2),
            "ret_1d_pct": round(ret_1d, 2),
            "ret_5d_pct": round(ret_5d, 2),
            "accumulation_tag": tag,
            "history": [
                {"date": p[0], "close": round(p[1], 2), "deliv_qty": int(round(p[3])), "deliv_pct": round(p[4], 2)}
                for p in pts[-12:]
            ],
        }
    return out


def get_delivery_metrics(symbol: str) -> dict[str, Any] | None:
    clean = _clean_sym(symbol)
    if not clean:
        return None
    return get_delivery_metrics_batch([clean]).get(clean)
