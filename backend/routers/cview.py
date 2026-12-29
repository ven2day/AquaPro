"""ChartDesk (/cview) API — live DhanHQ v2 WS stream + drawings, alerts, journal & layouts."""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from backend.brokers.dhan_live_feed import get_dhan_live_feed_hub
from backend.db import get_db

router = APIRouter(prefix="/api/cview", tags=["cview"])


def _clean_sym(raw: str) -> str:
    s = str(raw or "").strip().upper()
    for sfx in (".NS", ".BO", "-EQ", "-BE"):
        if s.endswith(sfx):
            s = s[: -len(sfx)]
    return s


# --- Models ---

class DrawingIn(BaseModel):
    id: Optional[str] = None
    tool: str = Field(..., pattern="^(hline|trend|ray|fib|box|ruler)$")
    data: dict[str, Any]
    color: str = "#38bdf8"
    label: str = ""


class AlertIn(BaseModel):
    symbol: str
    condition: str = Field(..., pattern="^(ABOVE|BELOW)$")
    target_price: float = Field(..., gt=0)
    note: str = ""
    notify_telegram: bool = True


class AlertPatch(BaseModel):
    active: Optional[bool] = None
    target_price: Optional[float] = Field(default=None, gt=0)
    note: Optional[str] = None


class JournalIn(BaseModel):
    symbol: str
    side: str = Field(..., pattern="^(BUY|SELL|LONG|SHORT)$")
    entry_price: Optional[float] = None
    exit_price: Optional[float] = None
    qty: Optional[float] = None
    tag: str = ""
    notes: str = ""
    trade_date: Optional[str] = None


class LayoutIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=60)
    layout: dict[str, Any]


# --- Live Feed Status, Snapshot & WebSocket Multiplexer ---

@router.get("/status")
async def cview_feed_status() -> dict[str, Any]:
    return get_dhan_live_feed_hub().status()


@router.get("/snapshot")
async def cview_snapshot(symbols: str = Query(..., description="Comma-separated NSE tickers")) -> dict[str, Any]:
    hub = get_dhan_live_feed_hub()
    syms = [_clean_sym(s) for s in symbols.split(",") if s.strip()][:50]
    if syms:
        hub.subscribe(syms)
    snap = hub.get_snapshot(syms)
    missing = [s for s in syms if s not in snap]
    if missing:
        try:
            from backend.brokers.dhan import get_dhan_client

            client = get_dhan_client()
            if client.cfg.client_id and client.cfg.access_token:
                resp = await client.get_quote(missing)
                data = (resp or {}).get("data") or {}
                if isinstance(data.get("data"), dict):
                    data = data["data"]
                from backend.brokers.dhan_instruments import resolve_instrument

                rev: dict[str, str] = {}
                for s in missing:
                    inst = resolve_instrument(s)
                    if inst:
                        rev[f"{inst.exchange_segment}:{inst.security_id}"] = s
                for seg, bucket in data.items():
                    if not isinstance(bucket, dict):
                        continue
                    for sid, q in bucket.items():
                        sym = rev.get(f"{seg}:{sid}")
                        if not sym or not isinstance(q, dict):
                            continue
                        ohlc = q.get("ohlc") or {}
                        ltp = float(q.get("last_price") or ohlc.get("close") or 0.0)
                        prev_c = float(ohlc.get("close") or q.get("close") or ltp or 0.0)
                        if ltp <= 0:
                            continue
                        chg = round(ltp - prev_c, 2) if prev_c > 0 else 0.0
                        chg_pct = round((chg / prev_c) * 100.0, 2) if prev_c > 0 else 0.0
                        snap[sym] = {
                            "symbol": sym,
                            "ltp": round(ltp, 2),
                            "open": round(float(ohlc.get("open") or ltp), 2),
                            "high": round(float(ohlc.get("high") or ltp), 2),
                            "low": round(float(ohlc.get("low") or ltp), 2),
                            "close": round(prev_c, 2),
                            "prev_close": round(prev_c, 2),
                            "volume": int(q.get("volume") or 0),
                            "atp": round(float(q.get("average_price") or 0.0), 2),
                            "buy_qty": int(q.get("buy_quantity") or 0),
                            "sell_qty": int(q.get("sell_quantity") or 0),
                            "chg": chg,
                            "chg_pct": chg_pct,
                            "source": "dhan_rest",
                        }
        except Exception:
            pass
    # Fill any still-missing symbols (e.g. weekend / Dhan 502 maintenance) from cached daily bars
    still_missing = [s for s in syms if s not in snap]
    if still_missing:
        try:
            from backend.market_cache import get_cached_history_only
            from tradingagents.utils.ticker import normalize_ticker

            for sym in still_missing:
                norm = normalize_ticker(sym)
                df = get_cached_history_only(norm, period="1y", interval="1d")
                if df is None or df.empty:
                    df = get_cached_history_only(norm, period="5d", interval="1d")
                if df is None or df.empty:
                    continue
                cur = df.iloc[-1]
                prev = df.iloc[-2] if len(df) >= 2 else cur
                ltp = float(cur.get("Close") or 0.0)
                prev_c = float(prev.get("Close") or ltp)
                if ltp <= 0:
                    continue
                chg = round(ltp - prev_c, 2) if prev_c > 0 else 0.0
                chg_pct = round((chg / prev_c) * 100.0, 2) if prev_c > 0 else 0.0
                snap[sym] = {
                    "symbol": sym,
                    "ltp": round(ltp, 2),
                    "open": round(float(cur.get("Open") or ltp), 2),
                    "high": round(float(cur.get("High") or ltp), 2),
                    "low": round(float(cur.get("Low") or ltp), 2),
                    "close": round(ltp, 2),
                    "prev_close": round(prev_c, 2),
                    "volume": int(cur.get("Volume") or 0),
                    "chg": chg,
                    "chg_pct": chg_pct,
                    "source": "cache",
                }
        except Exception:
            pass
    return {"status": hub.status(), "quotes": snap}


_MOVERS_CACHE: dict[str, Any] = {"ts": 0.0, "as_of": "", "rows": []}


@router.get("/movers")
async def cview_movers(
    id: str = Query("day_gainers", pattern="^(day_gainers|day_losers|most_actives|trending)$"),
    count: int = Query(25, ge=1, le=50),
) -> dict[str, Any]:
    """Fresh NSE movers (gainers/losers/most_actives/trending) from latest-session bars + live WS ticks."""
    import math as _math
    import time as _time

    now_m = _time.monotonic()
    hub = get_dhan_live_feed_hub()
    if not _MOVERS_CACHE["rows"] or (now_m - float(_MOVERS_CACHE["ts"])) > 30.0:
        def _load_latest_movers() -> tuple[str, list[dict[str, Any]]]:
            from backend.scanner import UNIVERSES
            from backend.universe_store import get_symbol_provenance

            prov = get_symbol_provenance(base_universes=UNIVERSES)
            allowed = {
                _clean_sym(s) for s in prov.get("unified_symbols", [])
                if s and not str(s).startswith("^")
            }
            latest_date = ""
            parsed: list[dict[str, Any]] = []
            with get_db() as conn:
                max_row = conn.execute(
                    "SELECT MAX(latest_bar) AS d FROM market_ohlcv_cache WHERE interval = '1d' AND period = '1y'"
                ).fetchone()
                latest_date = str((max_row["d"] if max_row else "") or "")[:10]
                if not latest_date:
                    return "", []
                db_rows = conn.execute(
                    "SELECT symbol, latest_bar, ohlcv_json FROM market_ohlcv_cache "
                    "WHERE interval = '1d' AND period = '1y' AND latest_bar = ?",
                    (latest_date,),
                ).fetchall()
            seen: set[str] = set()
            for r in db_rows:
                raw_sym = str(r["symbol"] or "")
                if not raw_sym or raw_sym.startswith("^"):
                    continue
                clean = _clean_sym(raw_sym)
                if clean in seen or (allowed and clean not in allowed):
                    continue
                raw_json = r["ohlcv_json"]
                if not raw_json:
                    continue
                try:
                    arr = json.loads(raw_json)
                except Exception:
                    continue
                if not isinstance(arr, list) or len(arr) < 1:
                    continue
                cur = arr[-1]
                prev = arr[-2] if len(arr) >= 2 else cur
                if not isinstance(cur, (list, tuple)) or len(cur) < 6 or not isinstance(prev, (list, tuple)) or len(prev) < 5:
                    continue
                try:
                    ltp = float(cur[4])
                    prev_c = float(prev[4])
                except (TypeError, ValueError):
                    continue
                if not (_math.isfinite(ltp) and _math.isfinite(prev_c) and ltp > 0 and prev_c > 0):
                    continue
                try:
                    o = float(cur[1]) if cur[1] is not None and _math.isfinite(float(cur[1])) else ltp
                    h = float(cur[2]) if cur[2] is not None and _math.isfinite(float(cur[2])) else ltp
                    lo = float(cur[3]) if cur[3] is not None and _math.isfinite(float(cur[3])) else ltp
                    vol = int(float(cur[5])) if cur[5] is not None and _math.isfinite(float(cur[5])) else 0
                except (TypeError, ValueError):
                    o, h, lo, vol = ltp, ltp, ltp, 0
                seen.add(clean)
                parsed.append({
                    "symbol": clean,
                    "bar_date": str(r["latest_bar"] or latest_date)[:10],
                    "ltp": round(ltp, 2),
                    "open": round(o, 2),
                    "high": round(h, 2),
                    "low": round(lo, 2),
                    "prev_close": round(prev_c, 2),
                    "volume": max(0, vol),
                    "chg": round(ltp - prev_c, 2),
                    "chg_pct": round(((ltp - prev_c) / prev_c) * 100.0, 2),
                    "source": "cache",
                })
            return latest_date, parsed

        latest_date, fresh = await asyncio.to_thread(_load_latest_movers)
        if fresh:
            _MOVERS_CACHE["ts"] = now_m
            _MOVERS_CACHE["as_of"] = latest_date
            _MOVERS_CACHE["rows"] = fresh

    base_rows = _MOVERS_CACHE["rows"]
    live = hub.get_snapshot([r["symbol"] for r in base_rows]) if base_rows else {}
    rows: list[dict[str, Any]] = []
    for r in base_rows:
        lq = live.get(r["symbol"])
        if isinstance(lq, dict) and float(lq.get("ltp") or 0.0) > 0:
            ltp = float(lq["ltp"])
            prev_c = float(lq.get("prev_close") or r["prev_close"])
            chg = round(ltp - prev_c, 2) if prev_c > 0 else r["chg"]
            chg_pct = round((chg / prev_c) * 100.0, 2) if prev_c > 0 else r["chg_pct"]
            rows.append({
                **r,
                "ltp": round(ltp, 2),
                "open": round(float(lq.get("open") or r["open"]), 2),
                "high": round(float(lq.get("high") or r["high"]), 2),
                "low": round(float(lq.get("low") or r["low"]), 2),
                "prev_close": round(prev_c, 2),
                "volume": int(lq.get("volume") or r["volume"]),
                "chg": chg,
                "chg_pct": chg_pct,
                "source": str(lq.get("source") or "dhan_ws"),
            })
        else:
            rows.append(r)

    if id == "day_gainers":
        ranked = sorted(rows, key=lambda x: x["chg_pct"], reverse=True)
    elif id == "day_losers":
        ranked = sorted(rows, key=lambda x: x["chg_pct"])
    elif id == "most_actives":
        ranked = sorted(rows, key=lambda x: x["volume"], reverse=True)
    else:
        ranked = sorted(rows, key=lambda x: abs(x["chg_pct"]), reverse=True)

    return {
        "id": id,
        "as_of": _MOVERS_CACHE["as_of"],
        "total": len(rows),
        "quotes": ranked[:count],
    }


@router.websocket("/ws")
async def cview_live_ws(websocket: WebSocket) -> None:
    """Multiplexed live DhanHQ v2 tick stream for ChartDesk panes & watchlist."""
    await websocket.accept()
    hub = get_dhan_live_feed_hub()
    loop = asyncio.get_running_loop()
    out_q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=250)
    subscribed: set[str] = set()

    def _enqueue(msg: dict[str, Any]) -> None:
        sym = msg.get("symbol")
        if msg.get("type") == "tick" and sym not in subscribed:
            return
        try:
            out_q.put_nowait(msg)
        except asyncio.QueueFull:
            try:
                out_q.get_nowait()
                out_q.put_nowait(msg)
            except Exception:
                pass

    lid = hub.register_listener(loop, _enqueue)

    async def _sender() -> None:
        while True:
            msg = await out_q.get()
            await websocket.send_json(msg)

    sender_task = asyncio.create_task(_sender())
    try:
        await websocket.send_json({"type": "status", **hub.status()})
        while True:
            raw = await websocket.receive_text()
            try:
                cmd = json.loads(raw)
            except Exception:
                continue
            action = str(cmd.get("action") or "").lower()
            syms = [_clean_sym(s) for s in (cmd.get("symbols") or []) if str(s).strip()][:60]
            if action == "subscribe" and syms:
                new_syms = [s for s in syms if s not in subscribed]
                if new_syms:
                    subscribed.update(new_syms)
                    hub.subscribe(new_syms)
                    # Push cached ticks immediately for instant zero-flash render
                    snap = hub.get_snapshot(new_syms)
                    for tick in snap.values():
                        await websocket.send_json({"type": "tick", **tick})
                await websocket.send_json({"type": "status", **hub.status()})
            elif action == "unsubscribe" and syms:
                rem = [s for s in syms if s in subscribed]
                if rem:
                    for s in rem:
                        subscribed.discard(s)
                    hub.unsubscribe(rem)
            elif action == "ping":
                await websocket.send_json({"type": "pong", **hub.status()})
    except WebSocketDisconnect:
        pass
    finally:
        sender_task.cancel()
        try:
            await sender_task
        except asyncio.CancelledError:
            pass
        hub.unregister_listener(lid)
        if subscribed:
            hub.unsubscribe(list(subscribed))


# --- Drawings CRUD (persisted per symbol) ---

@router.get("/drawings/{symbol}")
def list_drawings(symbol: str) -> dict[str, Any]:
    sym = _clean_sym(symbol)
    with get_db() as conn:
        rows = conn.execute(
            "SELECT id, symbol, tool, data_json, color, label, created_at, updated_at "
            "FROM chart_drawings WHERE symbol = ? ORDER BY created_at ASC",
            (sym,),
        ).fetchall()
    items = []
    for r in rows:
        try:
            d = json.loads(r["data_json"])
        except Exception:
            d = {}
        items.append(
            {
                "id": r["id"],
                "symbol": r["symbol"],
                "tool": r["tool"],
                "data": d,
                "color": r["color"],
                "label": r["label"] or "",
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            }
        )
    return {"symbol": sym, "drawings": items}


@router.post("/drawings/{symbol}")
def save_drawing(symbol: str, payload: DrawingIn) -> dict[str, Any]:
    sym = _clean_sym(symbol)
    did = payload.id or f"drw_{uuid.uuid4().hex[:12]}"
    raw = json.dumps(payload.data)
    with get_db() as conn:
        conn.execute(
            """INSERT INTO chart_drawings (id, symbol, tool, data_json, color, label, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, datetime('now'))
               ON CONFLICT(id) DO UPDATE SET
                 tool = excluded.tool,
                 data_json = excluded.data_json,
                 color = excluded.color,
                 label = excluded.label,
                 updated_at = datetime('now')""",
            (did, sym, payload.tool, raw, payload.color, payload.label[:80]),
        )
    return {"ok": True, "id": did, "symbol": sym}


@router.delete("/drawings/{symbol}/{drawing_id}")
def delete_drawing(symbol: str, drawing_id: str) -> dict[str, Any]:
    sym = _clean_sym(symbol)
    with get_db() as conn:
        conn.execute("DELETE FROM chart_drawings WHERE symbol = ? AND id = ?", (sym, drawing_id))
    return {"ok": True}


@router.delete("/drawings/{symbol}")
def clear_symbol_drawings(symbol: str) -> dict[str, Any]:
    sym = _clean_sym(symbol)
    with get_db() as conn:
        conn.execute("DELETE FROM chart_drawings WHERE symbol = ?", (sym,))
    return {"ok": True}


# --- Price Alerts CRUD ---

@router.get("/alerts")
def list_alerts(symbol: Optional[str] = None) -> dict[str, Any]:
    with get_db() as conn:
        if symbol:
            rows = conn.execute(
                "SELECT * FROM chart_alerts WHERE symbol = ? ORDER BY active DESC, id DESC",
                (_clean_sym(symbol),),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM chart_alerts ORDER BY active DESC, id DESC LIMIT 200").fetchall()
    return {"alerts": [dict(r) for r in rows]}


@router.post("/alerts")
def create_alert(payload: AlertIn) -> dict[str, Any]:
    sym = _clean_sym(payload.symbol)
    with get_db() as conn:
        cur = conn.execute(
            """INSERT INTO chart_alerts (symbol, condition, target_price, note, notify_telegram)
               VALUES (?, ?, ?, ?, ?)""",
            (sym, payload.condition.upper(), round(payload.target_price, 2), payload.note[:200], 1 if payload.notify_telegram else 0),
        )
        aid = cur.lastrowid
        row = conn.execute("SELECT * FROM chart_alerts WHERE id = ?", (aid,)).fetchone()
    get_dhan_live_feed_hub().invalidate_alerts_cache()
    # Ensure hub watches this symbol even if no chart pane shows it? Only while WS hub runs.
    return {"ok": True, "alert": dict(row) if row else {"id": aid}}


@router.patch("/alerts/{alert_id}")
def update_alert(alert_id: int, payload: AlertPatch) -> dict[str, Any]:
    with get_db() as conn:
        cur_row = conn.execute("SELECT * FROM chart_alerts WHERE id = ?", (alert_id,)).fetchone()
        if not cur_row:
            raise HTTPException(status_code=404, detail="Alert not found")
        active = int(payload.active) if payload.active is not None else cur_row["active"]
        price = round(payload.target_price, 2) if payload.target_price is not None else cur_row["target_price"]
        note = payload.note[:200] if payload.note is not None else cur_row["note"]
        conn.execute(
            "UPDATE chart_alerts SET active = ?, target_price = ?, note = ? WHERE id = ?",
            (active, price, note, alert_id),
        )
        row = conn.execute("SELECT * FROM chart_alerts WHERE id = ?", (alert_id,)).fetchone()
    get_dhan_live_feed_hub().invalidate_alerts_cache()
    return {"ok": True, "alert": dict(row) if row else None}


@router.delete("/alerts/{alert_id}")
def delete_alert(alert_id: int) -> dict[str, Any]:
    with get_db() as conn:
        conn.execute("DELETE FROM chart_alerts WHERE id = ?", (alert_id,))
    get_dhan_live_feed_hub().invalidate_alerts_cache()
    return {"ok": True}


# --- Trade Journal CRUD ---

@router.get("/journal")
def list_journal(symbol: Optional[str] = None) -> dict[str, Any]:
    with get_db() as conn:
        if symbol:
            rows = conn.execute(
                "SELECT * FROM chart_journal WHERE symbol = ? ORDER BY id DESC LIMIT 100",
                (_clean_sym(symbol),),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM chart_journal ORDER BY id DESC LIMIT 200").fetchall()
    return {"entries": [dict(r) for r in rows]}


@router.post("/journal")
def create_journal(payload: JournalIn) -> dict[str, Any]:
    sym = _clean_sym(payload.symbol)
    with get_db() as conn:
        cur = conn.execute(
            """INSERT INTO chart_journal (symbol, side, entry_price, exit_price, qty, tag, notes, trade_date)
               VALUES (?, ?, ?, ?, ?, ?, ?, COALESCE(?, date('now')))""",
            (
                sym,
                payload.side.upper(),
                payload.entry_price,
                payload.exit_price,
                payload.qty,
                payload.tag[:60],
                payload.notes[:1000],
                payload.trade_date,
            ),
        )
        jid = cur.lastrowid
        row = conn.execute("SELECT * FROM chart_journal WHERE id = ?", (jid,)).fetchone()
    return {"ok": True, "entry": dict(row) if row else {"id": jid}}


@router.delete("/journal/{entry_id}")
def delete_journal(entry_id: int) -> dict[str, Any]:
    with get_db() as conn:
        conn.execute("DELETE FROM chart_journal WHERE id = ?", (entry_id,))
    return {"ok": True}


# --- Multi-Chart Layouts CRUD ---

@router.get("/layouts")
def list_layouts() -> dict[str, Any]:
    with get_db() as conn:
        rows = conn.execute("SELECT id, name, layout_json, updated_at FROM chart_layouts ORDER BY updated_at DESC").fetchall()
    out = []
    for r in rows:
        try:
            lj = json.loads(r["layout_json"])
        except Exception:
            lj = {}
        out.append({"id": r["id"], "name": r["name"], "layout": lj, "updated_at": r["updated_at"]})
    return {"layouts": out}


@router.post("/layouts")
def save_layout(payload: LayoutIn) -> dict[str, Any]:
    raw = json.dumps(payload.layout)
    with get_db() as conn:
        conn.execute(
            """INSERT INTO chart_layouts (name, layout_json, updated_at)
               VALUES (?, ?, datetime('now'))
               ON CONFLICT(name) DO UPDATE SET
                 layout_json = excluded.layout_json,
                 updated_at = datetime('now')""",
            (payload.name.strip(), raw),
        )
        row = conn.execute("SELECT id, name, updated_at FROM chart_layouts WHERE name = ?", (payload.name.strip(),)).fetchone()
    return {"ok": True, "layout": dict(row) if row else {"name": payload.name}}


@router.delete("/layouts/{layout_id}")
def delete_layout(layout_id: int) -> dict[str, Any]:
    with get_db() as conn:
        conn.execute("DELETE FROM chart_layouts WHERE id = ?", (layout_id,))
    return {"ok": True}
