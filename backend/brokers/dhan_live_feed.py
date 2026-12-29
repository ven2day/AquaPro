"""DhanHQ v2 Real-Time Multiplexed Live Market Feed (WebSocket + REST Fallback).

Used by ChartDesk (/cview) for sub-second, zero-lag NSE/BSE price streaming:
- One shared upstream DhanHQ v2 WebSocket (wss://api-feed.dhan.co?version=2&...)
  multiplexed across all connected browser tabs (ref-counted subscriptions).
- Parses binary Quote (code 4, 50B), Ticker (code 2, 16B), PrevClose (code 6, 16B),
  and Disconnect (code 50, 10B) packets in little-endian format.
- Automatic fallback to fast Dhan REST /marketfeed/quote polling (1.5s during NSE open)
  if WS is unavailable or disconnects.
- Evaluates active `chart_alerts` directly on incoming ticks (DB + optional Telegram).
"""

from __future__ import annotations

import asyncio
import json
import logging
import struct
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Optional

from backend.brokers.dhan_config import load_dhan_config
from backend.brokers.dhan_feeds import DISCONNECT_MESSAGES, EXCHANGE_SEGMENTS
from backend.brokers.dhan_instruments import resolve_instrument

_log = logging.getLogger("aquapro.dhan_live_feed")

TICKER_PACKET = 2
QUOTE_PACKET = 4
PREV_CLOSE_PACKET = 6
FULL_PACKET = 8
DISCONNECT_PACKET = 50

HEADER_SIZE = 8
TICKER_FMT = "<BHBifi"          # 16 bytes
QUOTE_FMT = "<BHBifhifiiiffff"  # 50 bytes
PREV_CLOSE_FMT = "<BHBifi"      # 16 bytes (code, len, seg, sid, prev_close_f32, prev_oi_i32)
PREV_CLOSE_FLOAT_FMT = "<BHBiff"
DISCONNECT_FMT = "<BHBIH"       # 10 bytes
FULL_HEAD_FMT = "<BHBifhifiiiffffii"  # 58 bytes header+core (code..ltt..oi)
FULL_DEPTH_FMT = "<iihhff"      # 20 bytes per depth level (x5 = 100 bytes)

QUOTE_SIZE = struct.calcsize(QUOTE_FMT)            # 50
TICKER_SIZE = struct.calcsize(TICKER_FMT)          # 16
PREV_CLOSE_SIZE = struct.calcsize(PREV_CLOSE_FMT)  # 16
DISCONNECT_SIZE = struct.calcsize(DISCONNECT_FMT)  # 10
FULL_MIN_SIZE = 162                                # 8 header + 54 core + 100 (5x20) depth


def _clean_sym(raw: str) -> str:
    s = str(raw or "").strip().upper()
    for sfx in (".NS", ".BO", "-EQ", "-BE"):
        if s.endswith(sfx):
            s = s[: -len(sfx)]
    return s


def parse_market_packet(code: int, packet: bytes) -> Optional[dict[str, Any]]:
    """Decode one DhanHQ v2 Live Market Feed binary packet."""
    if code == FULL_PACKET and len(packet) >= FULL_MIN_SIZE:
        # DhanHQ v2 Full packet (162 bytes):
        # 0..7 header (<BHBI)
        # 8..11 ltp (f), 12..13 ltq (h), 14..17 ltt (i), 18..21 atp (f), 22..25 volume (i),
        # 26..29 sell_qty (i), 30..33 buy_qty (i), 34..37 oi (i), 38..41 oi_high (i),
        # 42..45 oi_low (i), 46..49 open (f), 50..53 close (f), 54..57 high (f), 58..61 low (f),
        # 62..161 5x20B depth levels (<iihhff each: bid_qty, ask_qty, bid_orders, ask_orders, bid_px, ask_px)
        seg = packet[3]
        sid = struct.unpack("<I", packet[4:8])[0]
        ltp, ltq, ltt, atp, volume = struct.unpack("<fhifi", packet[8:26])
        sell_qty, buy_qty = struct.unpack("<ii", packet[26:34])
        oi = struct.unpack("<i", packet[34:38])[0]
        open_p, close_p, high_p, low_p = struct.unpack("<ffff", packet[46:62])
        depth: list[dict[str, Any]] = []
        for i in range(5):
            st = 62 + i * 20
            bq, aq, bo, ao, bp, ap = struct.unpack(FULL_DEPTH_FMT, packet[st : st + 20])
            depth.append(
                {
                    "bid_qty": int(bq),
                    "ask_qty": int(aq),
                    "bid_orders": int(bo),
                    "ask_orders": int(ao),
                    "bid_price": round(float(bp), 2),
                    "ask_price": round(float(ap), 2),
                }
            )
        best_bid = depth[0]["bid_price"] if depth and depth[0]["bid_price"] > 0 else 0.0
        best_ask = depth[0]["ask_price"] if depth and depth[0]["ask_price"] > 0 else 0.0
        return {
            "type": "full",
            "exchange_segment": EXCHANGE_SEGMENTS.get(seg, str(seg)),
            "security_id": str(sid),
            "ltp": round(float(ltp), 2),
            "ltq": int(ltq),
            "ltt": int(ltt),
            "atp": round(float(atp), 2),
            "volume": int(volume),
            "sell_qty": int(sell_qty),
            "buy_qty": int(buy_qty),
            "oi": int(oi),
            "open": round(float(open_p), 2),
            "close": round(float(close_p), 2),
            "high": round(float(high_p), 2),
            "low": round(float(low_p), 2),
            "best_bid": best_bid,
            "best_ask": best_ask,
            "depth": depth,
        }

    if code == QUOTE_PACKET and len(packet) >= QUOTE_SIZE:
        u = struct.unpack(QUOTE_FMT, packet[:QUOTE_SIZE])
        return {
            "type": "quote",
            "exchange_segment": EXCHANGE_SEGMENTS.get(u[2], str(u[2])),
            "security_id": str(u[3]),
            "ltp": round(float(u[4]), 2),
            "ltq": int(u[5]),
            "ltt": int(u[6]),
            "atp": round(float(u[7]), 2),
            "volume": int(u[8]),
            "sell_qty": int(u[9]),
            "buy_qty": int(u[10]),
            "open": round(float(u[11]), 2),
            "close": round(float(u[12]), 2),
            "high": round(float(u[13]), 2),
            "low": round(float(u[14]), 2),
        }

    if code == TICKER_PACKET and len(packet) >= TICKER_SIZE:
        u = struct.unpack(TICKER_FMT, packet[:TICKER_SIZE])
        return {
            "type": "ticker",
            "exchange_segment": EXCHANGE_SEGMENTS.get(u[2], str(u[2])),
            "security_id": str(u[3]),
            "ltp": round(float(u[4]), 2),
            "ltt": int(u[5]),
        }

    if code == PREV_CLOSE_PACKET and len(packet) >= PREV_CLOSE_SIZE:
        u = struct.unpack(PREV_CLOSE_FLOAT_FMT, packet[:PREV_CLOSE_SIZE])
        return {
            "type": "prev_close",
            "exchange_segment": EXCHANGE_SEGMENTS.get(u[2], str(u[2])),
            "security_id": str(u[3]),
            "prev_close": round(float(u[4]), 2),
        }

    if code == DISCONNECT_PACKET and len(packet) >= DISCONNECT_SIZE:
        u = struct.unpack(DISCONNECT_FMT, packet[:DISCONNECT_SIZE])
        return {
            "type": "disconnect",
            "exchange_segment": EXCHANGE_SEGMENTS.get(u[2], str(u[2])),
            "security_id": str(u[3]),
            "error_code": int(u[4]),
            "message": DISCONNECT_MESSAGES.get(u[4], "Unknown disconnect reason."),
        }

    return None


def parse_market_message(data: bytes) -> list[dict[str, Any]]:
    """Parse one binary WS frame containing one or more concatenated DhanHQ v2 packets."""
    out: list[dict[str, Any]] = []
    offset = 0
    total = len(data)
    while offset + HEADER_SIZE <= total:
        code = data[offset]
        msg_len = struct.unpack("<H", data[offset + 1 : offset + 3])[0]
        if msg_len < HEADER_SIZE or offset + msg_len > total:
            break
        pkt = parse_market_packet(code, data[offset : offset + msg_len])
        if pkt is not None:
            out.append(pkt)
        offset += msg_len
    return out


class DhanLiveFeedHub:
    """Shared real-time quote hub fanning DhanHQ v2 ticks to browser WebSocket clients."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._running = False
        self._ws_connected = False
        self._mode = "idle"  # idle | dhan_ws | dhan_rest | cache
        self._thread: Optional[threading.Thread] = None
        self._event_loop: Optional[asyncio.AbstractEventLoop] = None

        # ref counts: clean_symbol -> count of subscribers
        self._sym_refs: dict[str, int] = {}
        self._sec_to_sym: dict[str, str] = {}
        self._sym_to_sub: dict[str, dict[str, str]] = {}
        self._sent_subs: set[str] = set()  # "SEG:SID" currently subscribed on active WS

        # Latest tick snapshot per clean_symbol
        self._ticks: dict[str, dict[str, Any]] = {}
        self._packets_received = 0
        self._last_tick_ts_ms = 0
        self._last_error = ""
        self._reconnects = 0

        # Active alert cache (refreshed lazily when alerts mutated or every 15s)
        self._alerts_cache: list[dict[str, Any]] = []
        self._alerts_loaded_mono = 0.0

        # Downstream async listener callbacks: (loop, async_callable(tick_dict))
        self._listeners: dict[int, tuple[asyncio.AbstractEventLoop, Callable[[dict[str, Any]], Any]]] = {}
        self._next_listener_id = 1

        # Synchronous in-process tick hooks (used by FootprintRecorder)
        self._tick_hooks: list[Callable[[dict[str, Any]], None]] = []

    def register_tick_hook(self, callback: Callable[[dict[str, Any]], None]) -> None:
        with self._lock:
            if callback not in self._tick_hooks:
                self._tick_hooks.append(callback)

    def unregister_tick_hook(self, callback: Callable[[dict[str, Any]], None]) -> None:
        with self._lock:
            if callback in self._tick_hooks:
                self._tick_hooks.remove(callback)

    # --- Public status / snapshots ---

    def status(self) -> dict[str, Any]:
        with self._lock:
            now_ms = int(time.time() * 1000)
            age_ms = (now_ms - self._last_tick_ts_ms) if self._last_tick_ts_ms else None
            return {
                "running": self._running,
                "mode": self._mode,
                "connected": self._ws_connected,
                "subscribed_count": len(self._sym_refs),
                "subscribed_symbols": sorted(self._sym_refs.keys()),
                "clients": len(self._listeners),
                "packets_received": self._packets_received,
                "last_tick_age_ms": age_ms,
                "reconnects": self._reconnects,
                "last_error": self._last_error,
            }

    def get_snapshot(self, symbols: Iterable[str]) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        with self._lock:
            for raw in symbols:
                sym = _clean_sym(raw)
                tick = self._ticks.get(sym)
                if tick:
                    out[sym] = dict(tick)
        return out

    def invalidate_alerts_cache(self) -> None:
        with self._lock:
            self._alerts_loaded_mono = 0.0

    # --- Listener registration (from FastAPI WS connections) ---

    def register_listener(
        self,
        loop: asyncio.AbstractEventLoop,
        callback: Callable[[dict[str, Any]], Any],
    ) -> int:
        with self._lock:
            lid = self._next_listener_id
            self._next_listener_id += 1
            self._listeners[lid] = (loop, callback)
            return lid

    def unregister_listener(self, lid: int) -> None:
        with self._lock:
            self._listeners.pop(lid, None)

    def subscribe(self, symbols: Iterable[str]) -> list[str]:
        added: list[str] = []
        with self._lock:
            for raw in symbols:
                sym = _clean_sym(raw)
                if not sym:
                    continue
                self._sym_refs[sym] = self._sym_refs.get(sym, 0) + 1
                if sym not in self._sym_to_sub:
                    inst = resolve_instrument(sym)
                    if inst:
                        key = f"{inst.exchange_segment}:{inst.security_id}"
                        self._sym_to_sub[sym] = {
                            "ExchangeSegment": inst.exchange_segment,
                            "SecurityId": str(inst.security_id),
                        }
                        self._sec_to_sym[key] = sym
                        added.append(sym)
            self._ensure_started_locked()
        if added and self._event_loop and self._ws_connected:
            asyncio.run_coroutine_threadsafe(self._sync_ws_subscriptions(), self._event_loop)
        return added

    def unsubscribe(self, symbols: Iterable[str]) -> None:
        removed: list[str] = []
        with self._lock:
            for raw in symbols:
                sym = _clean_sym(raw)
                cnt = self._sym_refs.get(sym, 0)
                if cnt <= 1:
                    if sym in self._sym_refs:
                        self._sym_refs.pop(sym, None)
                        removed.append(sym)
                else:
                    self._sym_refs[sym] = cnt - 1
        if removed and self._event_loop and self._ws_connected:
            asyncio.run_coroutine_threadsafe(self._sync_ws_subscriptions(), self._event_loop)

    def stop(self) -> None:
        with self._lock:
            self._running = False
            self._ws_connected = False
            self._mode = "idle"
            t = self._thread
        if t and t.is_alive():
            t.join(timeout=2.0)

    # --- Internal lifecycle ---

    def _ensure_started_locked(self) -> None:
        if self._running and self._thread and self._thread.is_alive():
            return
        self._running = True
        self._thread = threading.Thread(target=self._run_thread, daemon=True, name="DhanLiveFeedHub")
        self._thread.start()

    def _run_thread(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        with self._lock:
            self._event_loop = loop
        try:
            loop.run_until_complete(self._main_loop())
        finally:
            with self._lock:
                self._event_loop = None
                self._ws_connected = False
                if self._mode == "dhan_ws":
                    self._mode = "idle"
            loop.close()

    async def _main_loop(self) -> None:
        self._active_ws: Any = None
        rest_task = asyncio.create_task(self._rest_fallback_loop())
        try:
            await self._ws_loop()
        finally:
            rest_task.cancel()
            try:
                await rest_task
            except asyncio.CancelledError:
                pass

    async def _sync_ws_subscriptions(self) -> None:
        ws = getattr(self, "_active_ws", None)
        if ws is None:
            return
        with self._lock:
            desired_map: dict[str, dict[str, str]] = {}
            for sym in self._sym_refs:
                sub = self._sym_to_sub.get(sym)
                if sub:
                    desired_map[f"{sub['ExchangeSegment']}:{sub['SecurityId']}"] = sub
            to_sub = [sub for k, sub in desired_map.items() if k not in self._sent_subs]
            to_unsub_keys = [k for k in self._sent_subs if k not in desired_map]
            to_unsub = [
                {"ExchangeSegment": k.split(":")[0], "SecurityId": k.split(":")[1]}
                for k in to_unsub_keys
            ]

        for i in range(0, len(to_sub), 100):
            batch = to_sub[i : i + 100]
            try:
                await ws.send(
                    json.dumps(
                        {
                            "RequestCode": 21,  # Full packet (includes 5-level market depth for Footprint)
                            "InstrumentCount": len(batch),
                            "InstrumentList": batch,
                        }
                    )
                )
                with self._lock:
                    for sub in batch:
                        self._sent_subs.add(f"{sub['ExchangeSegment']}:{sub['SecurityId']}")
            except Exception as exc:
                _log.debug("Dhan WS subscribe failed: %s", exc)
                return

        for i in range(0, len(to_unsub), 100):
            batch = to_unsub[i : i + 100]
            try:
                await ws.send(
                    json.dumps(
                        {
                            "RequestCode": 22,  # Full packet unsubscribe
                            "InstrumentCount": len(batch),
                            "InstrumentList": batch,
                        }
                    )
                )
                with self._lock:
                    for sub in batch:
                        self._sent_subs.discard(f"{sub['ExchangeSegment']}:{sub['SecurityId']}")
            except Exception as exc:
                _log.debug("Dhan WS unsubscribe failed: %s", exc)
                return

    async def _ws_loop(self) -> None:
        import websockets

        delay = 2.0
        while self._running:
            with self._lock:
                has_subs = bool(self._sym_refs)
            if not has_subs:
                await asyncio.sleep(0.5)
                continue

            cfg = load_dhan_config()
            if not (cfg.client_id and cfg.access_token):
                with self._lock:
                    self._mode = "cache"
                    self._ws_connected = False
                    self._last_error = "DhanHQ credentials not configured"
                await asyncio.sleep(5.0)
                continue

            url = f"{cfg.ws_url}?version=2&token={cfg.access_token}&clientId={cfg.client_id}&authType=2"
            try:
                async with websockets.connect(url, ping_interval=20, ping_timeout=15) as ws:
                    self._active_ws = ws
                    with self._lock:
                        self._ws_connected = True
                        self._mode = "dhan_ws"
                        self._last_error = ""
                        self._sent_subs.clear()
                    delay = 2.0
                    await self._sync_ws_subscriptions()
                    last_sync = time.monotonic()

                    while self._running:
                        with self._lock:
                            if not self._sym_refs:
                                break
                        if time.monotonic() - last_sync > 1.5:
                            await self._sync_ws_subscriptions()
                            last_sync = time.monotonic()
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=2.0)
                        except asyncio.TimeoutError:
                            continue
                        if isinstance(raw, bytes):
                            for pkt in parse_market_message(raw):
                                if pkt["type"] == "disconnect":
                                    with self._lock:
                                        self._last_error = pkt.get("message", "Disconnected")
                                        self._ws_connected = False
                                    raise RuntimeError(self._last_error)
                                self._ingest_ws_packet(pkt)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._active_ws = None
                with self._lock:
                    self._ws_connected = False
                    self._sent_subs.clear()
                    self._reconnects += 1
                    self._last_error = str(exc)[:200]
                if not self._running:
                    break
                await asyncio.sleep(min(delay, 30.0))
                delay = min(delay * 2.0, 30.0)
            finally:
                self._active_ws = None

    async def _rest_fallback_loop(self) -> None:
        """Keep quotes fresh via Dhan REST /marketfeed/quote whenever WS is down."""
        from backend.brokers.dhan import get_dhan_client
        from backend.market_cache import is_nse_open

        while self._running:
            with self._lock:
                ws_ok = self._ws_connected
                syms = list(self._sym_refs.keys())
            if ws_ok or not syms:
                await asyncio.sleep(1.5)
                continue

            client = get_dhan_client()
            if not (client.cfg.client_id and client.cfg.access_token):
                with self._lock:
                    self._mode = "cache"
                await asyncio.sleep(4.0)
                continue

            try:
                resp = await client.get_quote(syms[:100])
                data = (resp or {}).get("data") or {}
                if isinstance(data.get("data"), dict):
                    data = data["data"]
                now_ms = int(time.time() * 1000)
                updated_any = False
                for seg, bucket in data.items():
                    if not isinstance(bucket, dict):
                        continue
                    for sid, q in bucket.items():
                        if not isinstance(q, dict):
                            continue
                        key = f"{seg}:{sid}"
                        sym = self._sec_to_sym.get(key)
                        if not sym:
                            continue
                        ohlc = q.get("ohlc") or {}
                        ltp = float(q.get("last_price") or ohlc.get("close") or 0.0)
                        if ltp <= 0:
                            continue
                        prev_close = float(ohlc.get("close") or q.get("close") or 0.0)
                        depth_obj = q.get("depth") or {}
                        buys = depth_obj.get("buy") if isinstance(depth_obj, dict) else None
                        sells = depth_obj.get("sell") if isinstance(depth_obj, dict) else None
                        best_bid = float(buys[0].get("price") or 0.0) if isinstance(buys, list) and buys else 0.0
                        best_ask = float(sells[0].get("price") or 0.0) if isinstance(sells, list) and sells else 0.0
                        tick_patch = {
                            "ltp": round(ltp, 2),
                            "open": round(float(ohlc.get("open") or ltp), 2),
                            "high": round(float(ohlc.get("high") or ltp), 2),
                            "low": round(float(ohlc.get("low") or ltp), 2),
                            "close": round(prev_close or ltp, 2),
                            "prev_close": round(prev_close, 2) if prev_close > 0 else None,
                            "volume": int(q.get("volume") or 0),
                            "atp": round(float(q.get("average_price") or 0.0), 2),
                            "buy_qty": int(q.get("buy_quantity") or 0),
                            "sell_qty": int(q.get("sell_quantity") or 0),
                            "ltq": int(q.get("last_quantity") or 0),
                            "ltt": int(now_ms // 1000),
                            "best_bid": round(best_bid, 2) if best_bid > 0 else None,
                            "best_ask": round(best_ask, 2) if best_ask > 0 else None,
                            "source": "dhan_rest",
                            "ts_ms": now_ms,
                        }
                        self._merge_and_broadcast(sym, tick_patch)
                        updated_any = True
                if updated_any:
                    with self._lock:
                        if not self._ws_connected:
                            self._mode = "dhan_rest"
            except Exception as exc:
                with self._lock:
                    if not self._ws_connected:
                        self._last_error = str(exc)[:200]
                        self._mode = "cache"

            await asyncio.sleep(1.5 if is_nse_open() else 12.0)

    def _ingest_ws_packet(self, pkt: dict[str, Any]) -> None:
        key = f"{pkt.get('exchange_segment', '')}:{pkt.get('security_id', '')}"
        with self._lock:
            sym = self._sec_to_sym.get(key)
        if not sym:
            return
        now_ms = int(time.time() * 1000)
        patch: dict[str, Any] = {"source": "dhan_ws", "ts_ms": now_ms}
        ptype = pkt["type"]
        if ptype == "full":
            for f in ("ltp", "ltq", "ltt", "atp", "volume", "sell_qty", "buy_qty", "oi", "open", "close", "high", "low", "best_bid", "best_ask", "depth"):
                patch[f] = pkt[f]
            patch["source"] = "dhan_ws_full"
            if pkt.get("close") and pkt["close"] > 0:
                patch["close"] = pkt["close"]
        elif ptype == "quote":
            for f in ("ltp", "ltq", "ltt", "atp", "volume", "sell_qty", "buy_qty", "open", "close", "high", "low"):
                patch[f] = pkt[f]
            if pkt.get("close") and pkt["close"] > 0:
                patch["close"] = pkt["close"]
        elif ptype == "ticker":
            patch["ltp"] = pkt["ltp"]
            patch["ltt"] = pkt["ltt"]
        elif ptype == "prev_close":
            if pkt.get("prev_close") and pkt["prev_close"] > 0:
                patch["prev_close"] = pkt["prev_close"]
        self._merge_and_broadcast(sym, patch)

    def _merge_and_broadcast(self, sym: str, patch: dict[str, Any]) -> None:
        with self._lock:
            cur = dict(self._ticks.get(sym) or {"symbol": sym})
            cur.update({k: v for k, v in patch.items() if v is not None})
            ltp = float(cur.get("ltp") or 0.0)
            prev_c = float(cur.get("prev_close") or cur.get("close") or 0.0)
            if ltp > 0 and prev_c > 0:
                chg = ltp - prev_c
                cur["chg"] = round(chg, 2)
                cur["chg_pct"] = round((chg / prev_c) * 100.0, 2)
            cur["symbol"] = sym
            self._ticks[sym] = cur
            self._packets_received += 1
            self._last_tick_ts_ms = int(patch.get("ts_ms") or time.time() * 1000)
            listeners = list(self._listeners.values())
            hooks = list(self._tick_hooks)

        msg = {"type": "tick", **cur}
        for hook in hooks:
            try:
                hook(msg)
            except Exception:
                pass
        for loop, cb in listeners:
            try:
                loop.call_soon_threadsafe(cb, msg)
            except Exception:
                pass

        if ltp > 0:
            self._check_price_alerts(sym, ltp)

    def _check_price_alerts(self, sym: str, ltp: float) -> None:
        now_m = time.monotonic()
        with self._lock:
            if now_m - self._alerts_loaded_mono > 15.0:
                try:
                    from backend.db import get_db

                    with get_db() as conn:
                        rows = conn.execute(
                            "SELECT id, symbol, condition, target_price, note, notify_telegram "
                            "FROM chart_alerts WHERE active = 1"
                        ).fetchall()
                    self._alerts_cache = [dict(r) for r in rows]
                    self._alerts_loaded_mono = now_m
                except Exception:
                    return
            matches = []
            remaining = []
            for al in self._alerts_cache:
                if _clean_sym(al["symbol"]) != sym:
                    remaining.append(al)
                    continue
                cond = str(al["condition"]).upper()
                tgt = float(al["target_price"])
                hit = (cond == "ABOVE" and ltp >= tgt) or (cond == "BELOW" and ltp <= tgt)
                if hit:
                    matches.append(al)
                else:
                    remaining.append(al)
            if matches:
                self._alerts_cache = remaining

        if not matches:
            return

        now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
        try:
            from backend.db import get_db

            with get_db() as conn:
                for al in matches:
                    conn.execute(
                        "UPDATE chart_alerts SET active = 0, triggered_price = ?, triggered_at = ? WHERE id = ?",
                        (round(ltp, 2), now_iso, al["id"]),
                    )
        except Exception:
            pass

        with self._lock:
            listeners = list(self._listeners.values())
        for al in matches:
            evt = {
                "type": "alert",
                "id": al["id"],
                "symbol": sym,
                "condition": al["condition"],
                "target_price": float(al["target_price"]),
                "triggered_price": round(ltp, 2),
                "note": al.get("note") or "",
                "triggered_at": now_iso,
            }
            for loop, cb in listeners:
                try:
                    loop.call_soon_threadsafe(cb, evt)
                except Exception:
                    pass
            if al.get("notify_telegram"):
                self._send_telegram_alert(evt)

    @staticmethod
    def _send_telegram_alert(evt: dict[str, Any]) -> None:
        try:
            from backend.notifications.telegram import send_message

            txt = (
                f"🔔 ChartDesk Alert: {evt['symbol']} {evt['condition']} ₹{evt['target_price']:.2f}\n"
                f"Hit: ₹{evt['triggered_price']:.2f}"
                + (f"\nNote: {evt['note']}" if evt.get("note") else "")
            )
            send_message(txt)
        except Exception:
            pass


_HUB = DhanLiveFeedHub()


def get_dhan_live_feed_hub() -> DhanLiveFeedHub:
    return _HUB
