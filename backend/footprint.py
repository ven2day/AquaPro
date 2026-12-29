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

    def on_tick(self, tick: dict[str, Any]) -> None:
        """Process one tick from `DhanLiveFeedHub` synchronously."""
        sym = _clean_sym(tick.get("symbol") or "")
        if not sym:
            return
        ltp = float(tick.get("ltp") or 0.0)
        if ltp <= 0 or not math.isfinite(ltp):
            return

        now_sec = int(tick.get("ltt") or 0)
        if now_sec <= 1_600_000_000 or now_sec > int(time.time()) + 300:
            now_sec = int(time.time())
        ist_day = datetime.fromtimestamp(now_sec, tz=timezone.utc).astimezone(IST).strftime("%Y-%m-%d")

        cum_vol = int(tick.get("volume") or 0)
        ltq = max(0, int(tick.get("ltq") or 0))
        best_bid = float(tick.get("best_bid") or 0.0)
        best_ask = float(tick.get("best_ask") or 0.0)
        source = str(tick.get("source") or "dhan_ws_full")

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
                # Feed reset (e.g., new session)
                delta_vol = ltq
            elif ltq > 0 and (now_sec != prev_ltt or ltp != prev_px):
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
        limit: int = 120,
        row_size: Optional[float] = None,
    ) -> dict[str, Any]:
        sym = _clean_sym(symbol)
        tf = _normalize_tf(timeframe)
        lim = max(10, min(500, int(limit)))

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
            period = "5d" if tf in ("1m", "5m") else "1mo"
            df = get_history(yf_sym, period=period, interval=tf)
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

        # Determine honest data mode
        if fp_bars and len(fp_bars) >= 3:
            data_mode = "live_recorded"
        elif fp_bars:
            data_mode = "hybrid"
        else:
            data_mode = "ohlcv_fallback"

        total_bid = round(sum(float(b["bidVol"]) for b in fp_bars), 2)
        total_ask = round(sum(float(b["askVol"]) for b in fp_bars), 2)
        total_delta = round(total_ask - total_bid, 2)
        total_trades = sum(int(b.get("tradeCount") or 0) for b in fp_bars)

        return {
            "symbol": sym,
            "timeframe": tf,
            "row_size": eff_row_size,
            "data_mode": data_mode,
            "recording": is_recording,
            "market_open": bool(is_nse_open()),
            "ohlcv": ohlcv_bars,
            "footprint": fp_bars,
            "tape": self.get_tape(sym, limit=60),
            "summary": {
                "footprint_bars": len(fp_bars),
                "ohlcv_bars": len(ohlcv_bars),
                "total_bid_vol": total_bid,
                "total_ask_vol": total_ask,
                "total_delta": total_delta,
                "total_trades": total_trades,
            },
            "status": self.status(),
        }


_RECORDER = FootprintRecorder()


def get_footprint_recorder() -> FootprintRecorder:
    return _RECORDER
