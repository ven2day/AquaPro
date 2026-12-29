"""Real-Time Orderflow & Footprint Recorder (DhanHQ v2 Full Packet + Quote/Tick Classifier).

Hooks into the single shared `DhanLiveFeedHub` WebSocket (RequestCode 21 = Full 162B packets
with 5-level bid/ask depth) so it never opens a duplicate Dhan WS connection:
- Computes incremental traded volume (`volume - prev_volume`, falling back to `ltq`).
- Classifies buyer- vs seller-initiated volume using the Quote Rule (`ltp >= best_ask` -> ask/buy,
  `ltp <= best_bid` -> bid/sell) with Tick Rule fallback inside the spread.
- Aggregates `(symbol, timeframe, bar_time, price_bucket) -> {bidVol, askVol}` across
  `1m`, `5m`, and `15m` simultaneously.
- Keeps a rolling Time & Sales tape (last 100 prints per symbol).
- Persists footprint bars to SQLite `footprint_bars` so recorded order flow survives restarts.
- Returns real OHLCV candles alongside recorded footprint bars so `openalgo-charts` renders
  immediately even outside NSE market hours (clearly marked via `data_mode`).
"""

from __future__ import annotations

import json
import logging
import math
import threading
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

from backend.brokers.dhan_live_feed import _clean_sym, get_dhan_live_feed_hub
from backend.db import ensure_db, get_db, get_setting, set_setting
from backend.market_cache import get_history, is_nse_open
from tradingagents.utils.market_calendar import IST
from tradingagents.utils.ticker import normalize_ticker

_log = logging.getLogger("aquapro.footprint")

TIMEFRAME_SECONDS: dict[str, int] = {
    "1m": 60,
    "5m": 300,
    "15m": 900,
}
DEFAULT_FOOTPRINT_SYMBOLS: tuple[str, ...] = ("RELIANCE", "HDFCBANK", "TCS", "INFY", "NIFTY")
_SETTINGS_KEY = "footprint_symbols"
_MAX_TAPE_LEN = 100
_FLUSH_INTERVAL_SEC = 5.0


def auto_row_size(price: float) -> float:
    """Pick a readable price bucket step for NSE equities based on LTP."""
    if price <= 0 or not math.isfinite(price):
        return 0.5
    if price < 100:
        return 0.05
    if price < 300:
        return 0.1
    if price < 800:
        return 0.25
    if price < 2000:
        return 0.5
    if price < 5000:
        return 1.0
    if price < 15000:
        return 2.5
    return 5.0


def bucket_price(price: float, step: float) -> float:
    if step <= 0 or not math.isfinite(step):
        step = 0.5
    idx = math.floor((price / step) + 0.5)
    return round(idx * step, 4)


def _normalize_tf(tf: str | None) -> str:
    s = (tf or "5m").strip().lower()
    if s in TIMEFRAME_SECONDS:
        return s
    return "5m"


def _bar_bucket_time(ts_sec: int, interval_sec: int) -> int:
    return (ts_sec // interval_sec) * interval_sec


def _compute_value_area_from_cells(
    cells_by_price: dict[float, list[float]],
    value_area_pct: float = 0.70,
) -> tuple[float | None, float | None, float | None]:
    """Return (poc, vah, val) covering `value_area_pct` of total volume around POC."""
    if not cells_by_price:
        return None, None, None
    ordered = sorted(cells_by_price.items(), key=lambda kv: kv[0])
    vols = [v[0] + v[1] for _, v in ordered]
    total = sum(vols)
    if total <= 0:
        return None, None, None
    poc_idx = max(range(len(ordered)), key=lambda i: vols[i])
    lo = hi = poc_idx
    covered = vols[poc_idx]
    target = total * value_area_pct
    while covered < target and (lo > 0 or hi < len(ordered) - 1):
        up_v = vols[hi + 1] if hi + 1 < len(ordered) else -1.0
        dn_v = vols[lo - 1] if lo - 1 >= 0 else -1.0
        if up_v >= dn_v and hi + 1 < len(ordered):
            hi += 1
            covered += up_v
        elif lo - 1 >= 0:
            lo -= 1
            covered += dn_v
        else:
            break
    return round(ordered[poc_idx][0], 2), round(ordered[hi][0], 2), round(ordered[lo][0], 2)


def compute_footprint_signal(
    fp_bars: list[dict[str, Any]],
    *,
    min_bars: int = 3,
    min_volume: float = 500.0,
) -> dict[str, Any]:
    """Compute a deterministic, bounded Order Flow signal from real recorded footprint bars.

    Returns `available=False, score_adjustment=0.0` when insufficient real tick data exists,
    so the main recommender never adds noise or fake orderflow scores.
    """
    n_bars = len(fp_bars)
    total_bid = sum(float(b.get("bidVol") or 0.0) for b in fp_bars)
    total_ask = sum(float(b.get("askVol") or 0.0) for b in fp_bars)
    total_vol = total_bid + total_ask
    if n_bars < min_bars or total_vol < min_volume:
        return {
            "available": False,
            "reason": f"Need ≥{min_bars} live bars & ≥{int(min_volume)} shares (have {n_bars} bars, {int(total_vol)} shares).",
            "signal": "NEUTRAL",
            "score_adjustment": 0.0,
            "delta": round(total_ask - total_bid, 2),
            "delta_pct": round(((total_ask - total_bid) / total_vol * 100.0), 1) if total_vol > 0 else 0.0,
            "total_bid_vol": round(total_bid, 2),
            "total_ask_vol": round(total_ask, 2),
            "total_vol": round(total_vol, 2),
            "poc": None,
            "vah": None,
            "val": None,
            "buy_imbalances": 0,
            "sell_imbalances": 0,
            "absorption": None,
            "divergence": None,
            "cvd_trend": "FLAT",
            "headline": "Insufficient live orderflow",
            "bullets": [
                "No real intraday Bid×Ask footprint data yet for this symbol.",
                "Main signal score uses daily/intraday technicals only (0.00 orderflow adjustment).",
                "Arm Record Live and wait for NSE market hours (09:15–15:30 IST).",
            ],
        }

    # Aggregate price profile + diagonal imbalances across recent bars
    merged_cells: dict[float, list[float]] = {}
    buy_imb = 0
    sell_imb = 0
    for b in fp_bars:
        cells = sorted(b.get("cells") or [], key=lambda c: float(c.get("price") or 0.0))
        for c in cells:
            p = float(c.get("price") or 0.0)
            slot = merged_cells.get(p)
            if slot is None:
                slot = [0.0, 0.0]
                merged_cells[p] = slot
            slot[0] += float(c.get("bidVol") or 0.0)
            slot[1] += float(c.get("askVol") or 0.0)
        for i in range(len(cells)):
            ask_p = float(cells[i].get("askVol") or 0.0)
            bid_p = float(cells[i].get("bidVol") or 0.0)
            if i > 0:
                bid_below = float(cells[i - 1].get("bidVol") or 0.0)
                if ask_p >= 20 and ask_p >= max(1.0, bid_below) * 3.0:
                    buy_imb += 1
            if i + 1 < len(cells):
                ask_above = float(cells[i + 1].get("askVol") or 0.0)
                if bid_p >= 20 and bid_p >= max(1.0, ask_above) * 3.0:
                    sell_imb += 1

    poc, vah, val = _compute_value_area_from_cells(merged_cells, 0.70)
    delta = total_ask - total_bid
    delta_pct = (delta / total_vol) * 100.0

    # CVD trend comparing second half vs first half
    deltas = [float(b.get("delta") or 0.0) for b in fp_bars]
    half = max(1, len(deltas) // 2)
    early_d = sum(deltas[:half])
    late_d = sum(deltas[-half:])
    cvd_trend = "UP" if late_d > early_d + 0.02 * total_vol else ("DOWN" if late_d < early_d - 0.02 * total_vol else "FLAT")

    # Absorption & Delta Divergence on latest bar
    last_bar = fp_bars[-1]
    prev_bar = fp_bars[-2]
    last_chg = float(last_bar.get("close") or 0.0) - float(last_bar.get("open") or 0.0)
    last_delta = float(last_bar.get("delta") or 0.0)
    last_vol = max(1.0, float(last_bar.get("volume") or 1.0))
    avg_vol = max(1.0, total_vol / n_bars)

    absorption: str | None = None
    if last_vol >= avg_vol * 1.4 and abs(last_chg) / max(1.0, float(last_bar.get("open") or 1.0)) < 0.0025:
        if float(last_bar.get("bidVol") or 0.0) > float(last_bar.get("askVol") or 0.0) * 1.25:
            absorption = "buy"   # heavy selling absorbed without price falling
        elif float(last_bar.get("askVol") or 0.0) > float(last_bar.get("bidVol") or 0.0) * 1.25:
            absorption = "sell"  # heavy buying absorbed without price rising

    divergence: str | None = None
    if float(last_bar.get("low") or 0.0) < float(prev_bar.get("low") or 0.0) and last_delta > 0:
        divergence = "bullish"
    elif float(last_bar.get("high") or 0.0) > float(prev_bar.get("high") or 0.0) and last_delta < 0:
        divergence = "bearish"

    # Bounded score adjustment (-0.75 to +0.75) for the main recommender
    raw_adj = 0.0
    bullets: list[str] = []
    if delta_pct >= 12.0:
        raw_adj += 0.35
        bullets.append(f"Aggressive buyers dominate (+{delta_pct:.1f}% net delta).")
    elif delta_pct >= 5.0:
        raw_adj += 0.20
        bullets.append(f"Moderate net buying pressure (+{delta_pct:.1f}% delta).")
    elif delta_pct <= -12.0:
        raw_adj -= 0.35
        bullets.append(f"Aggressive sellers dominate ({delta_pct:.1f}% net delta).")
    elif delta_pct <= -5.0:
        raw_adj -= 0.20
        bullets.append(f"Moderate net selling pressure ({delta_pct:.1f}% delta).")
    else:
        bullets.append(f"Balanced two-way orderflow ({delta_pct:+.1f}% delta).")

    if buy_imb > sell_imb + 1:
        raw_adj += 0.20
        bullets.append(f"Buy imbalances outnumber sell imbalances ({buy_imb} vs {sell_imb}).")
    elif sell_imb > buy_imb + 1:
        raw_adj -= 0.20
        bullets.append(f"Sell imbalances outnumber buy imbalances ({sell_imb} vs {buy_imb}).")

    if absorption == "buy":
        raw_adj += 0.20
        bullets.append("Possible buy absorption: heavy selling failed to push price down.")
    elif absorption == "sell":
        raw_adj -= 0.20
        bullets.append("Possible sell absorption: heavy buying failed to push price up.")

    if divergence == "bullish":
        raw_adj += 0.15
        bullets.append("Bullish delta divergence: new low printed with positive delta.")
    elif divergence == "bearish":
        raw_adj -= 0.15
        bullets.append("Bearish delta divergence: new high printed with negative delta.")

    if poc is not None:
        bullets.append(f"POC at ₹{poc:.2f} (Value Area: ₹{val:.2f} – ₹{vah:.2f}).")

    score_adj = round(max(-0.75, min(0.75, raw_adj)), 2)
    if score_adj >= 0.50:
        sig = "STRONG BUY"
    elif score_adj >= 0.20:
        sig = "BUY"
    elif score_adj <= -0.50:
        sig = "STRONG SELL"
    elif score_adj <= -0.20:
        sig = "SELL"
    else:
        sig = "NEUTRAL"

    return {
        "available": True,
        "reason": "",
        "signal": sig,
        "score_adjustment": score_adj,
        "delta": round(delta, 2),
        "delta_pct": round(delta_pct, 1),
        "total_bid_vol": round(total_bid, 2),
        "total_ask_vol": round(total_ask, 2),
        "total_vol": round(total_vol, 2),
        "poc": poc,
        "vah": vah,
        "val": val,
        "buy_imbalances": buy_imb,
        "sell_imbalances": sell_imb,
        "absorption": absorption,
        "divergence": divergence,
        "cvd_trend": cvd_trend,
        "headline": f"{sig} · Δ {delta_pct:+.1f}% · POC ₹{poc:.2f}" if poc is not None else f"{sig} · Δ {delta_pct:+.1f}%",
        "bullets": bullets,
    }


def compute_ohlcv_profile_summary(ohlcv_bars: list[dict[str, Any]], row_size: float) -> dict[str, Any]:
    """Plain-English session Volume Profile readout when live Bid×Ask ticks aren't recorded yet."""
    if not ohlcv_bars:
        return {
            "available": False,
            "reason": "No candles available.",
            "signal": "NEUTRAL",
            "score_adjustment": 0.0,
            "poc": None,
            "vah": None,
            "val": None,
            "bullets": ["No market bars loaded for this symbol."],
        }
    merged: dict[float, list[float]] = {}
    step = row_size if row_size > 0 else 0.5
    up_vol = 0.0
    dn_vol = 0.0
    for b in ohlcv_bars:
        o, h, l, c, v = float(b["open"]), float(b["high"]), float(b["low"]), float(b["close"]), float(b.get("volume") or 0.0)
        if v <= 0:
            continue
        is_up = c >= o
        if is_up:
            up_vol += v
        else:
            dn_vol += v
        lo_b = bucket_price(l, step)
        hi_b = bucket_price(h, step)
        n_steps = max(1, min(60, int(round((hi_b - lo_b) / step)) + 1))
        per = v / n_steps
        for k in range(n_steps):
            px = round(lo_b + k * step, 4)
            slot = merged.get(px)
            if slot is None:
                slot = [0.0, 0.0]
                merged[px] = slot
            if is_up:
                slot[1] += per
            else:
                slot[0] += per

    poc, vah, val = _compute_value_area_from_cells(merged, 0.70)
    last_c = float(ohlcv_bars[-1]["close"])
    tot = up_vol + dn_vol
    dpct = ((up_vol - dn_vol) / tot * 100.0) if tot > 0 else 0.0
    pos_txt = (
        f"above Value Area High (₹{vah:.2f}) — buyers holding control"
        if (vah is not None and last_c > vah)
        else (
            f"below Value Area Low (₹{val:.2f}) — sellers holding control"
            if (val is not None and last_c < val)
            else f"inside Value Area (₹{val:.2f}–₹{vah:.2f}) — balanced / mean-reverting"
            if (val is not None and vah is not None)
            else "waiting for volume distribution"
        )
    )
    bias = "BUY" if (vah is not None and last_c > vah and dpct > 5) else ("SELL" if (val is not None and last_c < val and dpct < -5) else "NEUTRAL")
    return {
        "available": False,
        "ohlcv_estimate": True,
        "reason": "OHLCV Volume Profile estimate (no live Bid×Ask ticks recorded yet).",
        "signal": bias,
        "score_adjustment": 0.0,
        "delta": round(up_vol - dn_vol, 2),
        "delta_pct": round(dpct, 1),
        "total_bid_vol": round(dn_vol, 2),
        "total_ask_vol": round(up_vol, 2),
        "total_vol": round(tot, 2),
        "poc": poc,
        "vah": vah,
        "val": val,
        "buy_imbalances": 0,
        "sell_imbalances": 0,
        "absorption": None,
        "divergence": None,
        "cvd_trend": "FLAT",
        "headline": f"OHLCV Profile · POC ₹{poc:.2f} · Est. Δ {dpct:+.1f}%" if poc is not None else "OHLCV Profile",
        "bullets": [
            f"Last close ₹{last_c:.2f} is {pos_txt}.",
            f"Estimated bar-direction volume split: {dpct:+.1f}% (not true Bid×Ask tick flow).",
            "Main signal score adds 0.00 until real live ticks are recorded during 09:15–15:30 IST.",
        ],
    }


def _build_estimated_footprint_from_1m(
    sub_bars_1m: list[dict[str, Any]],
    tf_seconds: int,
    row_size: float,
    limit: int,
) -> list[dict[str, Any]]:
    """Build display-only per-candle Bid×Ask Footprint estimates from 1m OHLCV sub-bars.

    Uses intra-bar close-location ratio `(close - low) / (high - low)` to split each 1m bar's
    volume between aggressive buyers (ask/green) and sellers (bid/red). Never persisted to
    `footprint_bars` and never used by the main recommender signal score.
    """
    if not sub_bars_1m:
        return []
    step = row_size if (row_size and row_size > 0) else 0.5
    buckets: dict[int, dict[str, Any]] = {}

    for b in sub_bars_1m:
        ts = int(b["time"])
        bt = _bar_bucket_time(ts, tf_seconds)
        o, h, l, c = float(b["open"]), float(b["high"]), float(b["low"]), float(b["close"])
        v = max(0.0, float(b.get("volume") or 0.0))
        if h < l:
            h, l = l, h

        slot = buckets.get(bt)
        if slot is None:
            slot = {
                "time": bt,
                "open": o,
                "high": h,
                "low": l,
                "close": c,
                "volume": 0.0,
                "bidVol": 0.0,
                "askVol": 0.0,
                "delta": 0.0,
                "minDelta": 0.0,
                "maxDelta": 0.0,
                "tradeCount": 0,
                "rowSize": step,
                "cells": {},
                "source": "estimated_1m" if tf_seconds > 60 else "estimated_1m_range",
            }
            buckets[bt] = slot
        else:
            if h > slot["high"]:
                slot["high"] = h
            if l < slot["low"]:
                slot["low"] = l
            slot["close"] = c

        if v <= 0:
            continue

        span = h - l
        if span > 1e-6:
            buy_frac = max(0.15, min(0.85, (c - l) / span))
        else:
            buy_frac = 0.58 if c >= o else 0.42
        ask_total = v * buy_frac
        bid_total = v - ask_total

        lo_b = bucket_price(l, step)
        hi_b = bucket_price(h, step)
        n_rows = max(1, min(40, int(round((hi_b - lo_b) / step)) + 1))
        per_ask = ask_total / n_rows
        per_bid = bid_total / n_rows
        cells = slot["cells"]
        for k in range(n_rows):
            px = round(lo_b + k * step, 4)
            cell = cells.get(px)
            if cell is None:
                cell = [0.0, 0.0]
                cells[px] = cell
            # Bias ask slightly toward upper half and bid slightly toward lower half for natural auction shape
            pos = (k / (n_rows - 1)) if n_rows > 1 else 0.5
            w_ask = 0.7 + 0.6 * pos
            w_bid = 1.3 - 0.6 * pos
            cell[0] += per_bid * w_bid
            cell[1] += per_ask * w_ask

        slot["volume"] += v
        slot["bidVol"] += bid_total
        slot["askVol"] += ask_total
        slot["delta"] += ask_total - bid_total
        if slot["delta"] < slot["minDelta"]:
            slot["minDelta"] = slot["delta"]
        if slot["delta"] > slot["maxDelta"]:
            slot["maxDelta"] = slot["delta"]
        slot["tradeCount"] += 1

    out: list[dict[str, Any]] = []
    for bt in sorted(buckets.keys())[-limit:]:
        s = buckets[bt]
        cells_sorted = [
            {"price": p, "bidVol": round(v[0], 0), "askVol": round(v[1], 0)}
            for p, v in sorted(s["cells"].items(), key=lambda kv: kv[0])
        ]
        # Re-sum exact cell totals so bar delta == sum(askVol - bidVol)
        b_sum = sum(c["bidVol"] for c in cells_sorted)
        a_sum = sum(c["askVol"] for c in cells_sorted)
        out.append(
            {
                "time": s["time"],
                "open": round(s["open"], 2),
                "high": round(s["high"], 2),
                "low": round(s["low"], 2),
                "close": round(s["close"], 2),
                "volume": round(b_sum + a_sum, 0),
                "bidVol": round(b_sum, 0),
                "askVol": round(a_sum, 0),
                "delta": round(a_sum - b_sum, 0),
                "minDelta": round(s["minDelta"], 0),
                "maxDelta": round(s["maxDelta"], 0),
                "tradeCount": int(s["tradeCount"]),
                "rowSize": step,
                "cells": cells_sorted,
                "source": s["source"],
            }
        )
    return out


def _load_persisted_symbols() -> list[str]:
    try:
        raw = get_setting(_SETTINGS_KEY)
        if raw:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                out = [_clean_sym(x) for x in parsed if _clean_sym(x)]
                return list(dict.fromkeys(out))
    except Exception:
        pass
    return []


def _save_persisted_symbols(symbols: Iterable[str]) -> list[str]:
    cleaned = list(dict.fromkeys(_clean_sym(s) for s in symbols if _clean_sym(s)))[:50]
    try:
        set_setting(_SETTINGS_KEY, json.dumps(cleaned))
    except Exception:
        pass
    return cleaned


class _LiveBarState:
    __slots__ = (
        "symbol",
        "timeframe",
        "bar_time",
        "open",
        "high",
        "low",
        "close",
        "volume",
        "bid_vol",
        "ask_vol",
        "delta",
        "min_delta",
        "max_delta",
        "trade_count",
        "row_size",
        "cells",
        "source",
        "dirty",
    )

    def __init__(self, symbol: str, timeframe: str, bar_time: int, price: float, row_size: float, source: str) -> None:
        self.symbol = symbol
        self.timeframe = timeframe
        self.bar_time = bar_time
        self.open = price
        self.high = price
        self.low = price
        self.close = price
        self.volume = 0.0
        self.bid_vol = 0.0
        self.ask_vol = 0.0
        self.delta = 0.0
        self.min_delta = 0.0
        self.max_delta = 0.0
        self.trade_count = 0
        self.row_size = row_size
        # price_bucket -> [bid_vol, ask_vol]
        self.cells: dict[float, list[float]] = {}
        self.source = source
        self.dirty = True

    def add_print(self, price: float, qty: float, side: str) -> None:
        if price > self.high:
            self.high = price
        if price < self.low:
            self.low = price
        self.close = price
        if qty <= 0:
            self.dirty = True
            return

        bp = bucket_price(price, self.row_size)
        cell = self.cells.get(bp)
        if cell is None:
            cell = [0.0, 0.0]
            self.cells[bp] = cell

        self.volume += qty
        if side == "ask":
            cell[1] += qty
            self.ask_vol += qty
            self.delta += qty
        else:
            cell[0] += qty
            self.bid_vol += qty
            self.delta -= qty

        if self.delta < self.min_delta:
            self.min_delta = self.delta
        if self.delta > self.max_delta:
            self.max_delta = self.delta
        self.trade_count += 1
        self.dirty = True

    def to_openalgo_bar(self) -> dict[str, Any]:
        cells_sorted = [
            {"price": p, "bidVol": round(v[0], 2), "askVol": round(v[1], 2)}
            for p, v in sorted(self.cells.items(), key=lambda kv: kv[0])
        ]
        return {
            "time": self.bar_time,
            "open": round(self.open, 2),
            "high": round(self.high, 2),
            "low": round(self.low, 2),
            "close": round(self.close, 2),
            "volume": round(self.volume, 2),
            "bidVol": round(self.bid_vol, 2),
            "askVol": round(self.ask_vol, 2),
            "delta": round(self.delta, 2),
            "minDelta": round(self.min_delta, 2),
            "maxDelta": round(self.max_delta, 2),
            "tradeCount": self.trade_count,
            "rowSize": self.row_size,
            "cells": cells_sorted,
            "source": self.source,
        }


class FootprintRecorder:
    """In-process orderflow aggregator backed by `DhanLiveFeedHub` and SQLite."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._started = False
        self._hook_registered = False
        self._subscribed: set[str] = set()
        # Per-symbol classifier & volume delta tracking
        self._prev_price: dict[str, float] = {}
        self._prev_side: dict[str, str] = {}
        self._prev_volume: dict[str, int] = {}
        self._prev_day: dict[str, str] = {}
        self._prev_ltt: dict[str, int] = {}
        # Active live bars: (symbol, tf, bar_time) -> _LiveBarState
        self._bars: dict[tuple[str, str, int], _LiveBarState] = {}
        # Rolling tape: symbol -> deque of classified prints
        self._tape: dict[str, deque[dict[str, Any]]] = {}
        # Latest 5-level DOM snapshot per symbol (from DhanHQ v2 Full packet)
        self._dom: dict[str, dict[str, Any]] = {}
        # Counters
        self._ticks_processed = 0
        self._trades_classified = 0
        self._last_flush_mono = time.monotonic()

    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            self._started = True
            hub = get_dhan_live_feed_hub()
            if not self._hook_registered:
                hub.register_tick_hook(self.on_tick)
                self._hook_registered = True
            saved = _load_persisted_symbols()
            if saved:
                for sym in saved:
                    self._subscribed.add(sym)
        if saved:
            try:
                get_dhan_live_feed_hub().subscribe(saved)
            except Exception as exc:
                _log.debug("Footprint initial subscribe skipped: %s", exc)

    def stop(self) -> None:
        self.flush()
        with self._lock:
            if self._hook_registered:
                try:
                    get_dhan_live_feed_hub().unregister_tick_hook(self.on_tick)
                except Exception:
                    pass
                self._hook_registered = False
            self._started = False

    def subscribe(self, symbols: Iterable[str]) -> list[str]:
        self.start()
        added: list[str] = []
        with self._lock:
            for raw in symbols:
                sym = _clean_sym(raw)
                if not sym:
                    continue
                if sym not in self._subscribed:
                    self._subscribed.add(sym)
                    added.append(sym)
            all_syms = sorted(self._subscribed)
        _save_persisted_symbols(all_syms)
        if added:
            get_dhan_live_feed_hub().subscribe(added)
        return all_syms

    def unsubscribe(self, symbols: Iterable[str]) -> list[str]:
        removed: list[str] = []
        with self._lock:
            for raw in symbols:
                sym = _clean_sym(raw)
                if sym in self._subscribed:
                    self._subscribed.discard(sym)
                    removed.append(sym)
            all_syms = sorted(self._subscribed)
        _save_persisted_symbols(all_syms)
        if removed:
            self.flush()
            get_dhan_live_feed_hub().unsubscribe(removed)
        return all_syms

    def _classify_side(self, sym: str, price: float, bid: float, ask: float) -> str:
        # Quote rule first (when real L1 bid/ask exists from Dhan Full packet)
        if bid > 0 and ask > bid:
            if price >= ask:
                self._prev_side[sym] = "ask"
                return "ask"
            if price <= bid:
                self._prev_side[sym] = "bid"
                return "bid"

        # Tick rule fallback
        prev_px = self._prev_price.get(sym)
        if prev_px is not None:
            if price > prev_px:
                side = "ask"
            elif price < prev_px:
                side = "bid"
            else:
                side = self._prev_side.get(sym, "ask")
        else:
            side = "ask"
        self._prev_side[sym] = side
        return side

    def on_tick(self, tick: dict[str, Any], *, allow_closed: bool = False) -> None:
        """Process one tick from `DhanLiveFeedHub` synchronously.

        Drops stale after-hours snapshots & REST poll replays so `footprint_bars` only stores
        real executed NSE market-hours order flow.
        """
        sym = _clean_sym(tick.get("symbol") or "")
        if not sym:
            return
        source = str(tick.get("source") or "dhan_ws_full")
        if source == "dhan_rest" and not allow_closed:
            # REST quote polling repeats frozen closing snapshots with synthetic ltt timestamps.
            return

        ltp = float(tick.get("ltp") or 0.0)
        if ltp <= 0 or not math.isfinite(ltp):
            return

        now_sec = int(tick.get("ltt") or 0)
        if now_sec <= 1_600_000_000 or now_sec > int(time.time()) + 300:
            now_sec = int(time.time())
        ist_day = datetime.fromtimestamp(now_sec, tz=timezone.utc).astimezone(IST).strftime("%Y-%m-%d")

        raw_depth = tick.get("depth")
        if isinstance(raw_depth, list) and raw_depth:
            self._update_dom_snapshot(sym, ltp, raw_depth, source, now_sec)

        if not allow_closed and source != "test" and not is_nse_open():
            return

        cum_vol = int(tick.get("volume") or 0)
        ltq = max(0, int(tick.get("ltq") or 0))
        best_bid = float(tick.get("best_bid") or 0.0)
        best_ask = float(tick.get("best_ask") or 0.0)

        should_flush = False
        with self._lock:
            self._ticks_processed += 1

            # Track day reset cleanly
            if self._prev_day.get(sym) != ist_day:
                self._prev_day[sym] = ist_day
                self._prev_volume[sym] = cum_vol if cum_vol > 0 else 0
                self._prev_price[sym] = ltp
                self._prev_ltt[sym] = now_sec
                return

            prev_vol = self._prev_volume.get(sym, 0)
            prev_ltt = self._prev_ltt.get(sym, 0)
            prev_px = self._prev_price.get(sym, ltp)

            delta_vol = 0
            if cum_vol > prev_vol and prev_vol > 0:
                delta_vol = cum_vol - prev_vol
            elif cum_vol < prev_vol and cum_vol > 0:
                delta_vol = 0
            elif source in ("dhan_ws_full", "test") and ltq > 0 and (now_sec > prev_ltt or ltp != prev_px):
                delta_vol = ltq

            if cum_vol > 0:
                self._prev_volume[sym] = cum_vol
            self._prev_ltt[sym] = now_sec

            side = self._classify_side(sym, ltp, best_bid, best_ask)
            self._prev_price[sym] = ltp

            if delta_vol <= 0:
                return

            self._trades_classified += 1
            row_size = auto_row_size(ltp)
            for tf, secs in TIMEFRAME_SECONDS.items():
                bt = _bar_bucket_time(now_sec, secs)
                key = (sym, tf, bt)
                bar = self._bars.get(key)
                if bar is None:
                    bar = _LiveBarState(sym, tf, bt, ltp, row_size, source)
                    self._bars[key] = bar
                bar.add_print(ltp, float(delta_vol), side)

            dq = self._tape.get(sym)
            if dq is None:
                dq = deque(maxlen=_MAX_TAPE_LEN)
                self._tape[sym] = dq
            dq.appendleft(
                {
                    "time": now_sec,
                    "price": round(ltp, 2),
                    "qty": int(delta_vol),
                    "side": side,
                    "bid": round(best_bid, 2) if best_bid > 0 else None,
                    "ask": round(best_ask, 2) if best_ask > 0 else None,
                    "source": source,
                }
            )

            # Cap in-memory bars per recorder to avoid unbounded growth
            if len(self._bars) > 6000:
                oldest_keys = sorted(self._bars.keys(), key=lambda k: k[2])[:2000]
                for ok in oldest_keys:
                    if not self._bars[ok].dirty:
                        self._bars.pop(ok, None)

            if time.monotonic() - self._last_flush_mono >= _FLUSH_INTERVAL_SEC:
                should_flush = True
                self._last_flush_mono = time.monotonic()

        if should_flush:
            self.flush()

    def flush(self) -> int:
        """Persist all dirty in-memory footprint bars into SQLite."""
        rows: list[tuple[Any, ...]] = []
        with self._lock:
            dirty_bars = [b for b in self._bars.values() if b.dirty]
            if not dirty_bars:
                return 0
            for b in dirty_bars:
                cells_list = [
                    {"price": p, "bidVol": round(v[0], 2), "askVol": round(v[1], 2)}
                    for p, v in sorted(b.cells.items(), key=lambda kv: kv[0])
                ]
                rows.append(
                    (
                        b.symbol,
                        b.timeframe,
                        b.bar_time,
                        round(b.open, 2),
                        round(b.high, 2),
                        round(b.low, 2),
                        round(b.close, 2),
                        round(b.volume, 2),
                        round(b.bid_vol, 2),
                        round(b.ask_vol, 2),
                        round(b.delta, 2),
                        round(b.min_delta, 2),
                        round(b.max_delta, 2),
                        int(b.trade_count),
                        float(b.row_size),
                        json.dumps(cells_list),
                        b.source,
                    )
                )
                b.dirty = False

        try:
            ensure_db()
            with get_db() as conn:
                conn.executemany(
                    """INSERT INTO footprint_bars
                       (symbol, timeframe, bar_time, open, high, low, close, volume,
                        bid_vol, ask_vol, delta, min_delta, max_delta, trade_count,
                        row_size, cells_json, source, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
                       ON CONFLICT(symbol, timeframe, bar_time) DO UPDATE SET
                        open=excluded.open, high=excluded.high, low=excluded.low, close=excluded.close,
                        volume=excluded.volume, bid_vol=excluded.bid_vol, ask_vol=excluded.ask_vol,
                        delta=excluded.delta, min_delta=excluded.min_delta, max_delta=excluded.max_delta,
                        trade_count=excluded.trade_count, row_size=excluded.row_size,
                        cells_json=excluded.cells_json, source=excluded.source,
                        updated_at=datetime('now')""",
                    rows,
                )
            return len(rows)
        except Exception as exc:
            _log.warning("Footprint flush failed: %s", exc)
            return 0

    def status(self) -> dict[str, Any]:
        hub_status = get_dhan_live_feed_hub().status()
        with self._lock:
            subs = sorted(self._subscribed)
            mem_bars = len(self._bars)
            ticks = self._ticks_processed
            classified = self._trades_classified
        db_bars = 0
        try:
            ensure_db()
            with get_db() as conn:
                row = conn.execute("SELECT COUNT(*) FROM footprint_bars").fetchone()
                db_bars = int(row[0]) if row else 0
        except Exception:
            pass
        return {
            "started": self._started,
            "market_open": bool(is_nse_open()),
            "dhan_ws_mode": hub_status.get("mode", "idle"),
            "dhan_ws_connected": bool(hub_status.get("connected", False)),
            "subscribed_symbols": subs,
            "ticks_processed": ticks,
            "trades_classified": classified,
            "in_memory_bars": mem_bars,
            "persisted_bars": db_bars,
            "last_error": hub_status.get("last_error") or "",
        }

    def _update_dom_snapshot(
        self,
        sym: str,
        ltp: float,
        raw_depth: list[dict[str, Any]],
        source: str,
        ts_sec: int,
    ) -> None:
        bids = []
        asks = []
        total_b = 0
        total_a = 0
        for lvl in raw_depth[:5]:
            bp = round(float(lvl.get("bid_price") or 0.0), 2)
            bq = max(0, int(lvl.get("bid_qty") or 0))
            bo = max(0, int(lvl.get("bid_orders") or 0))
            ap = round(float(lvl.get("ask_price") or 0.0), 2)
            aq = max(0, int(lvl.get("ask_qty") or 0))
            ao = max(0, int(lvl.get("ask_orders") or 0))
            if bp > 0:
                bids.append({"price": bp, "qty": bq, "orders": bo})
                total_b += bq
            if ap > 0:
                asks.append({"price": ap, "qty": aq, "orders": ao})
                total_a += aq
        max_q = max([x["qty"] for x in bids + asks] or [1])
        for x in bids:
            x["pct"] = round(x["qty"] / max_q * 100.0, 1)
        for x in asks:
            x["pct"] = round(x["qty"] / max_q * 100.0, 1)
        # Sort asks low->high (UI displays top->bottom reversed) and bids high->low
        asks.sort(key=lambda x: x["price"])
        bids.sort(key=lambda x: x["price"], reverse=True)
        best_bid = bids[0]["price"] if bids else 0.0
        best_ask = asks[0]["price"] if asks else 0.0
        spread = round(max(0.0, best_ask - best_bid), 2) if (best_bid > 0 and best_ask > 0) else 0.0
        spread_bps = round((spread / ltp) * 10000.0, 1) if (spread > 0 and ltp > 0) else 0.0
        ratio = round(total_b / max(1, total_a), 2) if (total_b + total_a) > 0 else 1.0
        bias = "BUY WALL" if ratio >= 1.35 else ("SELL WALL" if ratio <= 0.74 else "BALANCED")
        with self._lock:
            self._dom[sym] = {
                "symbol": sym,
                "ltp": round(ltp, 2),
                "time": ts_sec,
                "source": source,
                "bids": bids,
                "asks": asks,
                "total_bid_qty": total_b,
                "total_ask_qty": total_a,
                "imbalance_ratio": ratio,
                "spread": spread,
                "spread_bps": spread_bps,
                "liquidity_bias": bias,
            }

    def get_dom(self, symbol: str) -> dict[str, Any]:
        sym = _clean_sym(symbol)
        with self._lock:
            snap = self._dom.get(sym)
            if snap:
                return dict(snap)
        return {
            "symbol": sym,
            "ltp": 0.0,
            "time": 0,
            "source": "none",
            "bids": [],
            "asks": [],
            "total_bid_qty": 0,
            "total_ask_qty": 0,
            "imbalance_ratio": 1.0,
            "spread": 0.0,
            "spread_bps": 0.0,
            "liquidity_bias": "WAITING",
        }

    def get_tape(self, symbol: str, limit: int = 60) -> list[dict[str, Any]]:
        sym = _clean_sym(symbol)
        with self._lock:
            dq = self._tape.get(sym)
            if not dq:
                return []
            return list(dq)[: max(1, min(_MAX_TAPE_LEN, int(limit)))]

    def _rebucket_cells(self, cells: list[dict[str, Any]], target_step: float) -> list[dict[str, Any]]:
        merged: dict[float, list[float]] = {}
        for c in cells:
            p = bucket_price(float(c.get("price") or 0.0), target_step)
            slot = merged.get(p)
            if slot is None:
                slot = [0.0, 0.0]
                merged[p] = slot
            slot[0] += float(c.get("bidVol") or 0.0)
            slot[1] += float(c.get("askVol") or 0.0)
        return [
            {"price": p, "bidVol": round(v[0], 2), "askVol": round(v[1], 2)}
            for p, v in sorted(merged.items(), key=lambda kv: kv[0])
        ]

    def get_bars(
        self,
        symbol: str,
        timeframe: str = "5m",
        limit: int = 400,
        row_size: Optional[float] = None,
        period: Optional[str] = None,
    ) -> dict[str, Any]:
        sym = _clean_sym(symbol)
        tf = _normalize_tf(timeframe)
        lim = max(10, min(2000, int(limit)))
        allowed_periods = {"1d", "2d", "5d", "1mo", "3mo"}
        req_period = (period or "").strip().lower()
        eff_period = req_period if req_period in allowed_periods else ("5d" if tf == "1m" else "1mo")

        # 1. Load persisted footprint bars from SQLite
        fp_map: dict[int, dict[str, Any]] = {}
        try:
            ensure_db()
            with get_db() as conn:
                rows = conn.execute(
                    """SELECT bar_time, open, high, low, close, volume, bid_vol, ask_vol,
                              delta, min_delta, max_delta, trade_count, row_size, cells_json, source
                       FROM footprint_bars
                       WHERE symbol = ? AND timeframe = ?
                       ORDER BY bar_time DESC
                       LIMIT ?""",
                    (sym, tf, lim),
                ).fetchall()
            for r in reversed(rows):
                try:
                    cells = json.loads(r["cells_json"] or "[]")
                except Exception:
                    cells = []
                fp_map[int(r["bar_time"])] = {
                    "time": int(r["bar_time"]),
                    "open": round(float(r["open"]), 2),
                    "high": round(float(r["high"]), 2),
                    "low": round(float(r["low"]), 2),
                    "close": round(float(r["close"]), 2),
                    "volume": round(float(r["volume"]), 2),
                    "bidVol": round(float(r["bid_vol"]), 2),
                    "askVol": round(float(r["ask_vol"]), 2),
                    "delta": round(float(r["delta"]), 2),
                    "minDelta": round(float(r["min_delta"]), 2),
                    "maxDelta": round(float(r["max_delta"]), 2),
                    "tradeCount": int(r["trade_count"]),
                    "rowSize": float(r["row_size"]),
                    "cells": cells,
                    "source": str(r["source"] or "dhan_ws_full"),
                }
        except Exception as exc:
            _log.debug("Failed reading footprint_bars: %s", exc)

        # 2. Overlay freshest in-memory live bars
        with self._lock:
            is_recording = sym in self._subscribed
            for (b_sym, b_tf, b_time), state in self._bars.items():
                if b_sym == sym and b_tf == tf:
                    fp_map[b_time] = state.to_openalgo_bar()

        fp_bars = [fp_map[k] for k in sorted(fp_map.keys())][-lim:]

        # 3. Also fetch real OHLCV candles so openalgo-charts always renders immediately
        ohlcv_bars: list[dict[str, Any]] = []
        try:
            yf_sym = normalize_ticker(sym)
            fetch_period = "5d" if (tf == "1m" and eff_period in ("1mo", "3mo")) else eff_period
            df = get_history(yf_sym, period=fetch_period, interval=tf)
            if df is not None and not df.empty:
                df_tail = df.dropna(subset=["Open", "High", "Low", "Close"]).tail(lim)
                for idx, row in df_tail.iterrows():
                    try:
                        ts = int(idx.timestamp()) if hasattr(idx, "timestamp") else int(time.time())
                    except Exception:
                        continue
                    ohlcv_bars.append(
                        {
                            "time": ts,
                            "open": round(float(row["Open"]), 2),
                            "high": round(float(row["High"]), 2),
                            "low": round(float(row["Low"]), 2),
                            "close": round(float(row["Close"]), 2),
                            "volume": round(float(row.get("Volume") or 0.0), 2),
                        }
                    )
        except Exception as exc:
            _log.debug("OHLCV fallback fetch failed for %s: %s", sym, exc)

        # Ensure OHLCV prices determine a clean default row_size
        ref_price = (
            fp_bars[-1]["close"]
            if fp_bars
            else (ohlcv_bars[-1]["close"] if ohlcv_bars else 100.0)
        )
        eff_row_size = float(row_size) if (row_size and row_size > 0) else auto_row_size(ref_price)

        if row_size and row_size > 0 and fp_bars:
            for b in fp_bars:
                b["cells"] = self._rebucket_cells(b["cells"], eff_row_size)
                b["rowSize"] = eff_row_size

        # 4. Build display-only per-candle Bid×Ask estimates from 1m OHLCV sub-bars
        #    so users can inspect red/green Bid×Ask clusters on every candle even outside market hours.
        #    Never written to SQLite `footprint_bars` and never used in the main signal score.
        estimated_bars: list[dict[str, Any]] = []
        try:
            sub_source: list[dict[str, Any]] = []
            if tf == "1m":
                sub_source = ohlcv_bars
            else:
                yf_sym = normalize_ticker(sym)
                sub_period = "5d" if eff_period in ("1d", "2d", "5d") else "5d"
                df_1m = get_history(yf_sym, period=sub_period, interval="1m")
                if df_1m is not None and not df_1m.empty:
                    df_1m_tail = df_1m.dropna(subset=["Open", "High", "Low", "Close"]).tail(2000)
                    for idx, row in df_1m_tail.iterrows():
                        try:
                            ts = int(idx.timestamp()) if hasattr(idx, "timestamp") else int(time.time())
                        except Exception:
                            continue
                        sub_source.append(
                            {
                                "time": ts,
                                "open": float(row["Open"]),
                                "high": float(row["High"]),
                                "low": float(row["Low"]),
                                "close": float(row["Close"]),
                                "volume": float(row.get("Volume") or 0.0),
                            }
                        )
            if not sub_source:
                sub_source = ohlcv_bars
            # Use a slightly wider row step for estimated clusters so every candle stays crisp & readable
            est_step = eff_row_size
            if tf in ("5m", "15m") and sub_source:
                avg_rng = sum(max(0.0, float(x["high"]) - float(x["low"])) for x in ohlcv_bars[-30:]) / max(1, min(30, len(ohlcv_bars)))
                min_est_step = round(max(eff_row_size, avg_rng / 8.0), 2)
                if min_est_step > est_step:
                    # Snap to friendly tick multiple
                    for cand in (0.1, 0.25, 0.5, 1.0, 2.0, 2.5, 5.0, 10.0, 20.0):
                        if cand >= min_est_step:
                            est_step = cand
                            break
            estimated_bars = _build_estimated_footprint_from_1m(sub_source, TIMEFRAME_SECONDS[tf], est_step, lim)
        except Exception as exc:
            _log.debug("Estimated footprint build failed for %s: %s", sym, exc)

        # Determine honest data mode & orderflow signal analysis
        if fp_bars and len(fp_bars) >= 3:
            data_mode = "live_recorded"
        elif fp_bars:
            data_mode = "hybrid"
        elif estimated_bars:
            data_mode = "estimated_ohlcv"
        else:
            data_mode = "ohlcv_fallback"

        analysis = (
            compute_footprint_signal(fp_bars)
            if fp_bars
            else compute_ohlcv_profile_summary(ohlcv_bars, eff_row_size)
        )

        total_bid = round(sum(float(b["bidVol"]) for b in fp_bars), 2)
        total_ask = round(sum(float(b["askVol"]) for b in fp_bars), 2)
        total_delta = round(total_ask - total_bid, 2)
        total_trades = sum(int(b.get("tradeCount") or 0) for b in fp_bars)

        # Build CVD + per-bar Delta strip from live bars (or estimated bars when market closed)
        src_for_cvd = fp_bars if len(fp_bars) >= 2 else estimated_bars
        cvd_running = 0.0
        cvd_series: list[dict[str, Any]] = []
        for idx, b in enumerate(src_for_cvd[-80:]):
            bd = float(b.get("delta") or 0.0)
            bv = max(1.0, float(b.get("volume") or 1.0))
            cvd_running += bd
            prev_b = src_for_cvd[-80:][idx - 1] if idx > 0 else b
            is_div = (
                (float(b.get("low") or 0.0) < float(prev_b.get("low") or 0.0) and bd > 0)
                or (float(b.get("high") or 0.0) > float(prev_b.get("high") or 0.0) and bd < 0)
            )
            cvd_series.append(
                {
                    "time": int(b["time"]),
                    "delta": round(bd, 0),
                    "cvd": round(cvd_running, 0),
                    "deltaPct": round((bd / bv) * 100.0, 1),
                    "volume": round(bv, 0),
                    "divergence": bool(is_div),
                }
            )

        return {
            "symbol": sym,
            "timeframe": tf,
            "row_size": eff_row_size,
            "estimated_row_size": estimated_bars[-1]["rowSize"] if estimated_bars else eff_row_size,
            "data_mode": data_mode,
            "recording": is_recording,
            "market_open": bool(is_nse_open()),
            "ohlcv": ohlcv_bars,
            "footprint": fp_bars,
            "estimated_footprint": estimated_bars,
            "cvd_series": cvd_series,
            "dom": self.get_dom(sym),
            "tape": self.get_tape(sym, limit=60),
            "analysis": analysis,
            "summary": {
                "footprint_bars": len(fp_bars),
                "estimated_bars": len(estimated_bars),
                "ohlcv_bars": len(ohlcv_bars),
                "total_bid_vol": total_bid,
                "total_ask_vol": total_ask,
                "total_delta": total_delta,
                "total_trades": total_trades,
            },
            "status": self.status(),
        }

    def get_signal(self, symbol: str, timeframe: str = "5m", limit: int = 24) -> dict[str, Any]:
        """Fast DB/RAM-only Order Flow signal lookup for the main recommender (no network calls)."""
        sym = _clean_sym(symbol)
        tf = _normalize_tf(timeframe)
        fp_map: dict[int, dict[str, Any]] = {}
        try:
            ensure_db()
            with get_db() as conn:
                rows = conn.execute(
                    """SELECT bar_time, open, high, low, close, volume, bid_vol, ask_vol,
                              delta, min_delta, max_delta, trade_count, row_size, cells_json, source
                       FROM footprint_bars
                       WHERE symbol = ? AND timeframe = ?
                       ORDER BY bar_time DESC
                       LIMIT ?""",
                    (sym, tf, max(3, min(120, int(limit)))),
                ).fetchall()
            for r in reversed(rows):
                if str(r["source"] or "") == "dhan_rest":
                    continue
                try:
                    cells = json.loads(r["cells_json"] or "[]")
                except Exception:
                    cells = []
                fp_map[int(r["bar_time"])] = {
                    "time": int(r["bar_time"]),
                    "open": float(r["open"]),
                    "high": float(r["high"]),
                    "low": float(r["low"]),
                    "close": float(r["close"]),
                    "volume": float(r["volume"]),
                    "bidVol": float(r["bid_vol"]),
                    "askVol": float(r["ask_vol"]),
                    "delta": float(r["delta"]),
                    "cells": cells,
                }
        except Exception:
            pass
        with self._lock:
            for (b_sym, b_tf, b_time), state in self._bars.items():
                if b_sym == sym and b_tf == tf and state.source != "dhan_rest":
                    fp_map[b_time] = state.to_openalgo_bar()
        fp_bars = [fp_map[k] for k in sorted(fp_map.keys())][-limit:]
        return compute_footprint_signal(fp_bars)


_RECORDER = FootprintRecorder()


def get_footprint_recorder() -> FootprintRecorder:
    return _RECORDER
