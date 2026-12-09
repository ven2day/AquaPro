"""DhanHQ v2 CAS Live Feed & Live Market Feed Manager (WebSocket).

Implements:
- Official DhanHQ v2 binary packet parser for Closing Auction Session (CAS) Live Feed:
  - CAS_PACKET (code 9, 128 bytes): IEP, total_buy_quantity, total_sell_quantity, 5-level depth, imbalance_quantity, reference_price
  - INDEX_VALUE_PACKET (code 10, 12 bytes)
  - INDEX_NAME_PACKET (33 bytes)
  - DISCONNECT_PACKET (code 50, 10 bytes)
- Thread-safe background WebSocket manager with exponential backoff & subscription registry
  honoring ATLASPRO_LIVE_* environment configuration.
"""

from __future__ import annotations

import asyncio
import json
import struct
import threading
import time
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

from backend.brokers.dhan_config import load_dhan_config
from backend.brokers.dhan_instruments import resolve_instrument

EXCHANGE_SEGMENTS: dict[int, str] = {
    0: "IDX_I",
    1: "NSE_EQ",
    2: "NSE_FNO",
    3: "NSE_CURRENCY",
    4: "BSE_EQ",
    5: "MCX_COMM",
    7: "BSE_CURRENCY",
    8: "BSE_FNO",
}

DISCONNECT_MESSAGES: dict[int, str] = {
    805: "Connection limit exceeded.",
    806: "Subscribe to Dhan Data APIs to continue.",
    807: "Access token is expired.",
    808: "Invalid client ID.",
    809: "Authentication failed.",
}

CAS_PACKET = 9
INDEX_VALUE_PACKET = 10
DISCONNECT_PACKET = 50

HEADER_SIZE = 8
CAS_PACKET_SIZE = 128
INDEX_VALUE_PACKET_SIZE = 12
INDEX_NAME_PACKET_SIZE = 33
DISCONNECT_PACKET_SIZE = 10


def parse_cas_packet(code: Optional[int], packet: bytes) -> Optional[dict[str, Any]]:
    """Decode one DhanHQ CAS binary packet into a JSON-serializable dict."""
    if code is None and len(packet) >= INDEX_NAME_PACKET_SIZE:
        _length, rcode, exch_seg, name, value = struct.unpack("<HBB21sd", packet[0:33])
        return {
            "type": "CAS_INDEX",
            "response_code": rcode,
            "exchange_segment": EXCHANGE_SEGMENTS.get(exch_seg, str(exch_seg)),
            "index_name": name.decode("utf-8", errors="ignore").strip("\x00 "),
            "indicative_value": round(float(value), 2),
        }

    if code == CAS_PACKET and len(packet) >= CAS_PACKET_SIZE:
        _code, _length, exch_seg, security_id = struct.unpack("<BHBI", packet[0:8])
        iep, buy_qty, sell_qty = struct.unpack("<fii", packet[8:20])
        depth = []
        for i in range(5):
            start = 20 + i * 20
            bid_qty, ask_qty, bid_orders, ask_orders, bid_price, ask_price = struct.unpack(
                "<iihhff", packet[start: start + 20]
            )
            depth.append(
                {
                    "bid_quantity": bid_qty,
                    "ask_quantity": ask_qty,
                    "bid_orders": bid_orders,
                    "ask_orders": ask_orders,
                    "bid_price": round(float(bid_price), 2),
                    "ask_price": round(float(ask_price), 2),
                }
            )
        imbalance_qty, reference_price = struct.unpack("<if", packet[120:128])
        return {
            "type": "CAS",
            "exchange_segment": EXCHANGE_SEGMENTS.get(exch_seg, str(exch_seg)),
            "security_id": str(security_id),
            "iep": round(float(iep), 2),
            "total_buy_quantity": int(buy_qty),
            "total_sell_quantity": int(sell_qty),
            "imbalance_quantity": int(imbalance_qty),
            "reference_price": round(float(reference_price), 2),
            "depth": depth,
            "received_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }

    if code == INDEX_VALUE_PACKET and len(packet) >= INDEX_VALUE_PACKET_SIZE:
        _code, _length, exch_seg, security_id, value = struct.unpack("<BHBIf", packet[0:12])
        return {
            "type": "CAS_INDEX_VALUE",
            "exchange_segment": EXCHANGE_SEGMENTS.get(exch_seg, str(exch_seg)),
            "security_id": str(security_id),
            "indicative_value": round(float(value), 2),
            "received_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }

    if code == DISCONNECT_PACKET and len(packet) >= DISCONNECT_PACKET_SIZE:
        _code, _length, exch_seg, security_id, reason = struct.unpack("<BHBIH", packet[0:10])
        return {
            "type": "DISCONNECT",
            "exchange_segment": EXCHANGE_SEGMENTS.get(exch_seg, str(exch_seg)),
            "security_id": str(security_id),
            "error_code": int(reason),
            "message": DISCONNECT_MESSAGES.get(reason, "Unknown disconnect reason."),
        }

    return None


def parse_cas_message(data: bytes) -> list[dict[str, Any]]:
    """Parse one binary WebSocket frame (which may hold concatenated CAS packets)."""
    packets: list[dict[str, Any]] = []
    offset = 0
    total = len(data)
    while offset + 4 <= total:
        code: Optional[int] = data[offset]
        if code in (CAS_PACKET, INDEX_VALUE_PACKET, DISCONNECT_PACKET):
            msg_length = struct.unpack("<H", data[offset + 1: offset + 3])[0]
        elif struct.unpack("<H", data[offset: offset + 2])[0] == INDEX_NAME_PACKET_SIZE:
            msg_length = INDEX_NAME_PACKET_SIZE
            code = None
        else:
            break

        if msg_length < HEADER_SIZE or offset + msg_length > total:
            break
        parsed = parse_cas_packet(code, data[offset: offset + msg_length])
        if parsed is not None:
            packets.append(parsed)
        offset += msg_length
    return packets


class CASFeedManager:
    """Thread-safe background WebSocket manager for DhanHQ CAS Live Feed."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._running = False
        self._connected = False
        self._thread: Optional[threading.Thread] = None
        self._subscriptions: list[dict[str, str]] = []
        self._symbol_lookup: dict[str, str] = {}
        self._snapshots: dict[str, dict[str, Any]] = {}
        self._packets_received: int = 0
        self._updated_at: str = ""
        self._last_error: str = ""
        self._reconnects: int = 0

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "running": self._running,
                "connected": self._connected,
                "subscriptions": list(self._subscriptions),
                "subscribed_symbols": list(dict.fromkeys(self._symbol_lookup.values())),
                "snapshots_count": len(self._snapshots),
                "packets_received": self._packets_received,
                "snapshots": list(self._snapshots.values()),
                "last_error": self._last_error,
                "reconnects": self._reconnects,
                "updated_at": self._updated_at,
            }

    def start(self, symbols: Iterable[str]) -> dict[str, Any]:
        cfg = load_dhan_config()
        if not (cfg.client_id and cfg.access_token):
            raise RuntimeError("DhanHQ v2 credentials are required to start CAS Live Feed.")

        subs: list[dict[str, str]] = []
        lookup: dict[str, str] = {}
        for sym in symbols:
            inst = resolve_instrument(sym)
            if inst:
                subs.append({"ExchangeSegment": inst.exchange_segment, "SecurityId": inst.security_id})
                lookup[f"{inst.exchange_segment}:{inst.security_id}"] = inst.symbol
            if len(subs) >= cfg.live_max_subscriptions:
                break

        if not subs:
            raise RuntimeError("No valid NSE/BSE symbols could be resolved for CAS Live Feed.")

        self.stop()
        with self._lock:
            self._subscriptions = subs
            self._symbol_lookup = lookup
            self._snapshots.clear()
            self._packets_received = 0
            self._updated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            self._running = True
            self._connected = False
            self._last_error = ""
            self._reconnects = 0
            self._thread = threading.Thread(target=self._run_thread, daemon=True, name="DhanCASFeed")
            self._thread.start()
        return self.status()

    def stop(self) -> dict[str, Any]:
        with self._lock:
            self._running = False
            self._connected = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        return self.status()

    def _run_thread(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._ws_loop())
        finally:
            loop.close()

    async def _ws_loop(self) -> None:
        import websockets

        cfg = load_dhan_config()
        delay = cfg.live_reconnect_initial_seconds
        attempts = 0
        url = f"{cfg.ws_url}?version=2&token={cfg.access_token}&clientId={cfg.client_id}&authType=2"

        while self._running and attempts < cfg.live_reconnect_max_attempts:
            try:
                async with websockets.connect(url) as ws:
                    with self._lock:
                        self._connected = True
                        self._last_error = ""
                        subs = list(self._subscriptions)

                    # RequestCode 23 = CAS Subscribe in batches of up to 100
                    for i in range(0, len(subs), 100):
                        batch = subs[i: i + 100]
                        await ws.send(
                            json.dumps(
                                {
                                    "RequestCode": 23,
                                    "InstrumentCount": len(batch),
                                    "InstrumentList": batch,
                                }
                            )
                        )
                    delay = cfg.live_reconnect_initial_seconds
                    attempts = 0

                    while self._running:
                        raw = await asyncio.wait_for(ws.recv(), timeout=15.0)
                        if isinstance(raw, bytes):
                            for pkt in parse_cas_message(raw):
                                if pkt.get("type") == "DISCONNECT":
                                    with self._lock:
                                        self._last_error = pkt.get("message", "Disconnected")
                                        self._connected = False
                                    break
                                seg = pkt.get("exchange_segment", "")
                                sid = pkt.get("security_id", "")
                                key = f"{seg}:{sid}" if sid else pkt.get("index_name", "IDX")
                                pkt["symbol"] = self._symbol_lookup.get(key, sid or pkt.get("index_name", ""))
                                with self._lock:
                                    self._snapshots[key] = pkt
                                    self._packets_received += 1
                                    self._updated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            except asyncio.TimeoutError:
                continue
            except Exception as exc:
                attempts += 1
                with self._lock:
                    self._connected = False
                    self._reconnects += 1
                    self._last_error = str(exc)
                if not self._running:
                    break
                await asyncio.sleep(min(delay, cfg.live_reconnect_max_seconds))
                delay = min(delay * 2, cfg.live_reconnect_max_seconds)


_CAS_MANAGER = CASFeedManager()


def get_cas_manager() -> CASFeedManager:
    return _CAS_MANAGER
