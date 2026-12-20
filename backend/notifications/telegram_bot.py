"""Interactive Two-Way Telegram Command Center for AquaPro Cash Equities.

Polls Telegram Bot API (`getUpdates`) with strict single-chat authorization so only
the configured owner `chat_id` can query portfolio/strategy telemetry or toggle the
emergency Auto-Sell kill switch (`/kill`, `/resume`).
"""

from __future__ import annotations

import html
import json
import logging
import os
import threading
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any, Optional

from backend.db import ensure_db, get_db_path, get_setting, set_setting
from backend.notifications.telegram import (
    SUPPORTED_TELEGRAM_COMMANDS,
    TELEGRAM_BOT_TOKEN,
    TELEGRAM_CHAT_ID,
    TELEGRAM_COMMANDS_ENABLED,
    TELEGRAM_ENABLED,
    send_html_message,
)
from tradingagents.utils.market_calendar import IST, is_market_open, is_trading_day

logger = logging.getLogger("aquapro.telegram_bot")

_LAST_UPDATE_KEY = "telegram_last_update_id"

_POLL_LOCK = threading.Lock()
_LOOP_LOCK = threading.Lock()
_STOP_EVENT = threading.Event()
_WAKE_EVENT = threading.Event()
_WORKER_THREAD: Optional[threading.Thread] = None
_HYDRATED_DB: Optional[str] = None

_RUNTIME_STATUS: dict[str, Any] = {
    "running": False,
    "last_poll_at": None,
    "last_command": None,
    "last_command_at_ist": None,
    "commands_handled": 0,
    "last_error": None,
}


def _reset_runtime_if_db_changed() -> None:
    global _HYDRATED_DB
    try:
        cur = os.path.abspath(get_db_path())
    except Exception:
        return
    if _HYDRATED_DB != cur:
        _RUNTIME_STATUS.update(
            {
                "last_poll_at": None,
                "last_command": None,
                "last_command_at_ist": None,
                "commands_handled": 0,
                "last_error": None,
            }
        )
        _HYDRATED_DB = cur


def _fmt_inr(val: Any) -> str:
    try:
        n = float(val or 0.0)
        return f"{'-' if n < 0 else ''}₹{abs(n):,.0f}"
    except (TypeError, ValueError):
        return "₹0"


def _fmt_signed_pct(val: Any) -> str:
    try:
        n = float(val or 0.0)
        return f"{'+' if n >= 0 else ''}{n:.2f}%"
    except (TypeError, ValueError):
        return "0.00%"


def _build_help_text() -> str:
    lines = ["<b>AquaPro Cash-Equity Bot Commands</b>", ""]
    for item in SUPPORTED_TELEGRAM_COMMANDS:
        lines.append(
            f"• <code>{html.escape(item['command'])}</code> — {html.escape(item['description'])}"
        )
    return "\n".join(lines)


def _build_status_text() -> str:
    from backend.auto_sell import get_auto_sell_config, list_auto_sell_rules
    from backend.brokers.dhan_config import get_dhan_status
    from backend.brokers.kite_config import get_kite_status
    from backend.forward_tester import get_forward_test_config

    now_ist = datetime.now(timezone.utc).astimezone(IST)
    mkt_state = "OPEN" if is_market_open() else ("CLOSED (Trading Day)" if is_trading_day(now_ist.date()) else "CLOSED (Holiday/Weekend)")

    dhan = get_dhan_status(verify=False)
    kite = get_kite_status(verify=False)
    as_cfg = get_auto_sell_config()
    enabled_rules = list_auto_sell_rules(enabled_only=True)
    ft_cfg = get_forward_test_config()

    dhan_txt = "Connected" if dhan.get("token_active") else ("TOTP Auto Ready" if dhan.get("can_auto_refresh") else "Inactive")
    kite_txt = "Connected" if kite.get("token_active") else ("OAuth Needed" if kite.get("configured") else "Not Configured")
    sell_state = "ON" if as_cfg.get("enabled") else "PAUSED"
    sell_mode = "DRY-RUN" if as_cfg.get("dry_run") else "LIVE ORDERS"

    return "\n".join(
        [
            f"<b>AquaPro System Status</b> · {now_ist.strftime('%H:%M IST')}",
            "",
            f"<b>NSE Market:</b> {html.escape(mkt_state)}",
            f"<b>DhanHQ v2:</b> {html.escape(dhan_txt)}",
            f"<b>Zerodha Kite:</b> {html.escape(kite_txt)}",
            f"<b>Auto-Sell:</b> {sell_state} ({sell_mode}, {len(enabled_rules)} active rules)",
            f"<b>Forward Tester:</b> {'ON' if ft_cfg.get('enabled') else 'PAUSED'} ({len(ft_cfg.get('strategies') or [])} strategies)",
        ]
    )


def _build_positions_text() -> str:
    from backend.positions import get_positions_view

    view = get_positions_view()
    summary = view.get("summary") or {}
    positions = view.get("positions") or []

    if not positions:
        return "<b>Portfolio Holdings</b>\n\nNo equity holdings synced yet."

    lines = [
        "<b>Cash-Equity Portfolio Summary</b>",
        "",
        f"<b>Holdings:</b> {int(summary.get('total_positions') or 0)} "
        f"(Dhan {int(summary.get('dhan_count') or 0)} · Kite {int(summary.get('kite_count') or 0)} · Manual {int(summary.get('manual_count') or 0)})",
        f"<b>Current Value:</b> {_fmt_inr(summary.get('total_current'))} (Invested {_fmt_inr(summary.get('total_invested'))})",
        f"<b>Overall P&amp;L:</b> {_fmt_inr(summary.get('total_pnl'))} ({_fmt_signed_pct(summary.get('total_pnl_pct'))})",
        f"<b>Day P&amp;L:</b> {_fmt_inr(summary.get('total_day_pnl'))} ({_fmt_signed_pct(summary.get('day_pnl_pct'))})",
    ]

    ranked = sorted(positions, key=lambda p: float(p.get("pnl_pct") or 0.0), reverse=True)
    lines.extend(["", "<b>Top Gainers</b>"])
    for p in ranked[:3]:
        lines.append(
            f"• <b>{html.escape(str(p.get('tradingsymbol') or '-'))}</b>: "
            f"{_fmt_signed_pct(p.get('pnl_pct'))} ({_fmt_inr(p.get('pnl'))})"
        )
    losers = [p for p in reversed(ranked) if float(p.get("pnl_pct") or 0.0) < 0][:3]
    if losers:
        lines.extend(["", "<b>Top Drawdowns</b>"])
        for p in losers:
            lines.append(
                f"• <b>{html.escape(str(p.get('tradingsymbol') or '-'))}</b>: "
                f"{_fmt_signed_pct(p.get('pnl_pct'))} ({_fmt_inr(p.get('pnl'))})"
            )
    return "\n".join(lines)


def _build_leaderboard_text() -> str:
    from backend.forward_tester import get_forward_test_status

    st = get_forward_test_status(limit=20)
    scorecard = st.get("scorecard") or {}
    bench = st.get("benchmark") or {}
    overall = st.get("overall") or {}

    rows = sorted(
        scorecard.values(),
        key=lambda r: (
            1 if r.get("qualified_for_live") else 0,
            float(r.get("normalized_return_pct") or 0.0),
            float(r.get("net_pnl_inr") or 0.0),
        ),
        reverse=True,
    )

    bench_str = (
        f"{_fmt_signed_pct(bench.get('benchmark_return_pct'))} ({html.escape(str(bench.get('symbol') or 'NIFTY 50'))})"
        if bench.get("benchmark_return_pct") is not None
        else "Warming up"
    )
    beating = int(overall.get("beating_nifty_count") or 0)
    tot_strats = int(overall.get("total_strategies_count") or len(rows))
    lines = [
        f"<b>18+ Strategy Race vs NIFTY 50</b> ({beating}/{tot_strats} beating Nifty)",
        f"<b>Benchmark:</b> {bench_str} · Wallet: {_fmt_inr(bench.get('sleeve_capital_inr') or 25000)} each",
        f"<b>Ledger:</b> {int(overall.get('open_trades') or 0)} open · {int(overall.get('closed_trades') or 0)} closed · Realized {_fmt_inr(overall.get('realized_pnl_inr'))}",
        "",
    ]

    for idx, row in enumerate(rows[:15], start=1):
        closed = int(row.get("closed_trades") or 0)
        gate = "LIVE ELIGIBLE" if row.get("qualified_for_live") else f"GATE {closed}/30"
        tag = "INTRA" if row.get("style") == "intraday" else ("CUSTOM" if row.get("is_custom") else "SWING")
        ret_str = _fmt_signed_pct(row.get("normalized_return_pct"))
        alpha_val = row.get("alpha_vs_nifty_pct")
        alpha_str = f" · α {_fmt_signed_pct(alpha_val)}" if alpha_val is not None else ""
        wallet_val = _fmt_inr(row.get("wallet_value_inr") or 25000)
        lines.append(
            f"{idx}. <b>{html.escape(str(row.get('label') or row.get('strategy')))}</b> [{tag} · {gate}]\n"
            f"   {wallet_val} ({ret_str}{alpha_str}) · Win {float(row.get('win_rate') or 0):.0f}% · PF {float(row.get('profit_factor') or 0):.2f} · DD {float(row.get('max_drawdown_pct') or 0):.1f}%"
        )
    return "\n".join(lines)[:4000]


def _handle_kill(enable_auto_sell: bool) -> str:
    from backend.auto_sell import list_auto_sell_rules, save_auto_sell_config
    from backend.forward_tester import engage_kill_switch

    cfg = save_auto_sell_config({"enabled": enable_auto_sell})
    engage_kill_switch(not enable_auto_sell)
    active_rules = len(list_auto_sell_rules(enabled_only=True))
    now_ist = datetime.now(timezone.utc).astimezone(IST).strftime("%Y-%m-%d %H:%M:%S IST")
    if enable_auto_sell:
        mode = "DRY-RUN" if cfg.get("dry_run") else "LIVE ORDERS"
        return (
            f"<b>Kill Switch Cleared — Bots Resumed</b>\n\n"
            f"Auto-Sell scheduler is now <b>ON</b> ({mode}) with {active_rules} enabled rules.\n"
            f"Forward Live Lock 3 remains safely locked until unlocked in Lab.\n"
            f"Time: {now_ist}"
        )
    return (
        f"<b>EMERGENCY KILL TRIGGERED — All Bots Halted</b>\n\n"
        f"• Auto-Sell scheduler: <b>PAUSED</b> ({active_rules} rules held safely)\n"
        f"• Live Auto-Buy Master Lock: <b>ENGAGED</b>\n"
        f"Send <code>/resume</code> when ready to re-enable.\n"
        f"Time: {now_ist}"
    )


def dispatch_telegram_command(
    raw_text: str,
    sender_chat_id: str | int,
    *,
    authorized_chat_id: Optional[str] = None,
) -> Optional[str]:
    """Validate authorization and return HTML response for supported bot commands."""
    ensure_db()
    expected_chat = (
        authorized_chat_id
        if authorized_chat_id is not None
        else (get_setting(TELEGRAM_CHAT_ID) or "")
    ).strip()
    sender_str = str(sender_chat_id or "").strip()
    if not expected_chat or sender_str != expected_chat:
        logger.warning("Ignored unauthorized Telegram command from chat_id=%s", sender_str)
        return None

    text = (raw_text or "").strip()
    if not text.startswith("/"):
        return None

    cmd_token = text.split()[0].lower()
    # Handle /command@BotUsername format cleanly
    cmd = cmd_token.split("@", 1)[0]

    if cmd in ("/help", "/start"):
        reply = _build_help_text()
    elif cmd == "/status":
        reply = _build_status_text()
    elif cmd == "/positions":
        reply = _build_positions_text()
    elif cmd == "/leaderboard":
        reply = _build_leaderboard_text()
    elif cmd == "/report":
        reply = f"{_build_positions_text()}\n\n{_build_leaderboard_text()}"
    elif cmd == "/kill":
        reply = _handle_kill(False)
    elif cmd == "/resume":
        reply = _handle_kill(True)
    else:
        reply = f"Unknown command <code>{html.escape(cmd)}</code>.\n\n{_build_help_text()}"

    _RUNTIME_STATUS["last_command"] = cmd
    _RUNTIME_STATUS["last_command_at_ist"] = datetime.now(timezone.utc).astimezone(IST).strftime("%Y-%m-%d %H:%M:%S IST")
    _RUNTIME_STATUS["commands_handled"] = int(_RUNTIME_STATUS.get("commands_handled") or 0) + 1
    return reply


def _fetch_updates(token: str, offset: Optional[int], timeout_seconds: int = 0) -> list[dict[str, Any]]:
    qs = f"timeout={max(0, int(timeout_seconds))}&allowed_updates=%5B%22message%22%5D"
    if offset is not None and offset > 0:
        qs = f"offset={int(offset)}&{qs}"
    url = f"https://api.telegram.org/bot{token}/getUpdates?{qs}"
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=max(10, timeout_seconds + 5)) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    if not isinstance(payload, dict) or not payload.get("ok"):
        return []
    res = payload.get("result")
    return res if isinstance(res, list) else []


def poll_telegram_once(*, long_poll_seconds: int = 0) -> dict[str, Any]:
    """Fetch new Telegram updates once, execute authorized commands, and advance offset."""
    ensure_db()
    _reset_runtime_if_db_changed()

    if get_setting(TELEGRAM_ENABLED) == "false" or get_setting(TELEGRAM_COMMANDS_ENABLED) == "false":
        return {"status": "disabled", "processed": 0, "replies_sent": 0}

    token = (get_setting(TELEGRAM_BOT_TOKEN) or "").strip()
    chat_id = (get_setting(TELEGRAM_CHAT_ID) or "").strip()
    if not token or not chat_id:
        return {"status": "unconfigured", "processed": 0, "replies_sent": 0}

    with _POLL_LOCK:
        raw_offset = get_setting(_LAST_UPDATE_KEY)
        offset = (int(raw_offset) + 1) if (raw_offset and raw_offset.lstrip("-").isdigit()) else None

        try:
            updates = _fetch_updates(token, offset, timeout_seconds=long_poll_seconds)
            _RUNTIME_STATUS["last_poll_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            _RUNTIME_STATUS["last_error"] = None
        except urllib.error.HTTPError as exc:
            msg = f"Telegram HTTP {exc.code}"
            _RUNTIME_STATUS["last_error"] = msg
            return {"status": "error", "error": msg, "processed": 0, "replies_sent": 0}
        except Exception as exc:
            _RUNTIME_STATUS["last_error"] = str(exc)[:180]
            return {"status": "error", "error": _RUNTIME_STATUS["last_error"], "processed": 0, "replies_sent": 0}

        processed = 0
        replies_sent = 0
        max_uid: Optional[int] = None
        for upd in updates:
            if not isinstance(upd, dict):
                continue
            uid = upd.get("update_id")
            if isinstance(uid, int):
                max_uid = uid if max_uid is None else max(max_uid, uid)
            msg = upd.get("message")  # type: ignore[assignment]  # TODO: fix pre-existing mypy error
            if not isinstance(msg, dict):
                continue
            msg_text = str(msg.get("text") or "")
            msg_chat = (msg.get("chat") or {}).get("id")
            if not msg_text or msg_chat is None:
                continue
            processed += 1
            reply = dispatch_telegram_command(msg_text, msg_chat, authorized_chat_id=chat_id)
            if reply:
                try:
                    send_html_message(reply)
                    replies_sent += 1
                except Exception as exc:
                    _RUNTIME_STATUS["last_error"] = f"Reply failed: {exc}"[:180]

        if max_uid is not None:
            set_setting(_LAST_UPDATE_KEY, str(max_uid))

        return {"status": "ok", "processed": processed, "replies_sent": replies_sent}


_DAILY_REPORT_DATE_KEY = "telegram_last_daily_report_date"
_WATCHDOG_COOLDOWN_SECONDS = 900.0
_LAST_WATCHDOG_ALERT_AT = 0.0


def build_daily_race_report_text() -> str:
    """Build combined 4:05 PM IST daily portfolio + 18-strategy NIFTY race digest."""
    return f"{_build_positions_text()}\n\n{_build_leaderboard_text()}"[:4096]


def maybe_send_daily_405pm_report(*, now_ist: Optional[datetime] = None, force: bool = False) -> dict[str, Any]:
    """Send 4:05 PM IST closing race report once per NSE trading day cleanly."""
    from datetime import time as dtime

    ensure_db()
    dt = now_ist or datetime.now(timezone.utc).astimezone(IST)
    today_str = dt.date().isoformat()
    if not force:
        if get_setting(TELEGRAM_ENABLED) == "false":
            return {"status": "disabled"}
        if not (get_setting(TELEGRAM_BOT_TOKEN) and get_setting(TELEGRAM_CHAT_ID)):
            return {"status": "unconfigured"}
        if not is_trading_day(dt.date()):
            return {"status": "holiday"}
        if dt.time() < dtime(16, 5, 0):
            return {"status": "before_405pm"}
        if get_setting(_DAILY_REPORT_DATE_KEY) == today_str:
            return {"status": "already_sent_today", "date": today_str}

    text = build_daily_race_report_text()
    send_html_message(text)
    set_setting(_DAILY_REPORT_DATE_KEY, today_str)
    _RUNTIME_STATUS["last_daily_report_date"] = today_str
    return {"status": "sent", "date": today_str}


def check_background_workers_watchdog() -> list[str]:
    """Inspect expected worker threads and send a Telegram alarm if an active bot died."""
    global _LAST_WATCHDOG_ALERT_AT
    import time

    dead: list[str] = []
    try:
        from backend.auto_sell import _WORKER_THREAD as as_th, get_auto_sell_config

        if get_auto_sell_config().get("enabled") and (as_th is None or not as_th.is_alive()):
            dead.append("Auto-Sell Scheduler")
    except Exception:
        pass
    try:
        from backend.auto_scanner import _WORKER_THREAD as sc_th, get_auto_scan_config

        if get_auto_scan_config().get("enabled") and (sc_th is None or not sc_th.is_alive()):
            dead.append("Auto-Scanner Loop")
    except Exception:
        pass
    try:
        from backend.forward_tester import get_forward_test_config, is_forward_loop_alive

        if get_forward_test_config().get("enabled") and not is_forward_loop_alive():
            dead.append("Forward Strategy Race Loop")
    except Exception:
        pass

    if dead and (time.monotonic() - _LAST_WATCHDOG_ALERT_AT) >= _WATCHDOG_COOLDOWN_SECONDS:
        try:
            if get_setting(TELEGRAM_ENABLED) != "false" and get_setting(TELEGRAM_BOT_TOKEN) and get_setting(TELEGRAM_CHAT_ID):
                send_html_message(
                    "<b>AquaPro Watchdog Alarm — Worker Stopped</b>\n\n"
                    f"Stopped workers detected: <b>{html.escape(', '.join(dead))}</b>\n"
                    "Check backend service logs immediately."
                )
                _LAST_WATCHDOG_ALERT_AT = time.monotonic()
        except Exception:
            pass
    return dead


def get_telegram_bot_runtime_status() -> dict[str, Any]:
    _reset_runtime_if_db_changed()
    return dict(_RUNTIME_STATUS)


def _bot_loop() -> None:
    _RUNTIME_STATUS["running"] = True
    logger.info("Telegram interactive command loop started")
    try:
        while not _STOP_EVENT.is_set():
            res = poll_telegram_once(long_poll_seconds=15)
            try:
                maybe_send_daily_405pm_report()
                check_background_workers_watchdog()
            except Exception as exc:
                logger.debug("Daily report / watchdog check error: %s", exc)
            wait_sec = 20.0 if res.get("status") in ("disabled", "unconfigured", "error") else 1.5
            _WAKE_EVENT.wait(timeout=wait_sec)
            _WAKE_EVENT.clear()
    finally:
        _RUNTIME_STATUS["running"] = False
        logger.info("Telegram interactive command loop stopped")


def start_telegram_bot_loop() -> None:
    global _WORKER_THREAD
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return
    with _LOOP_LOCK:
        if _WORKER_THREAD is not None and _WORKER_THREAD.is_alive():
            return
        _STOP_EVENT.clear()
        _WAKE_EVENT.clear()
        _WORKER_THREAD = threading.Thread(target=_bot_loop, name="telegram-bot-loop", daemon=True)
        _WORKER_THREAD.start()


def stop_telegram_bot_loop() -> None:
    global _WORKER_THREAD
    _STOP_EVENT.set()
    _WAKE_EVENT.set()
    with _LOOP_LOCK:
        th = _WORKER_THREAD
        _WORKER_THREAD = None
    if th is not None and th.is_alive():
        th.join(timeout=3.0)
