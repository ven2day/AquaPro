"""Telegram notification settings and test routes."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.notifications.telegram import (
    TelegramConfigError,
    TelegramSendError,
    clear_telegram_settings,
    get_telegram_status,
    save_telegram_settings,
    send_message,
)
from backend.notifications.telegram_bot import (
    get_telegram_bot_runtime_status,
    maybe_send_daily_405pm_report,
    poll_telegram_once,
)

router = APIRouter(prefix="/api/telegram", tags=["telegram"])


class TelegramSettings(BaseModel):
    bot_token: str
    chat_id: str
    enabled: bool = True
    commands_enabled: bool = True


class TelegramTestMessage(BaseModel):
    text: str | None = None


def _error(exc: Exception) -> HTTPException:
    if isinstance(exc, TelegramConfigError):
        return HTTPException(status_code=400, detail=str(exc))
    if isinstance(exc, TelegramSendError):
        return HTTPException(status_code=502, detail="Telegram send failed")
    return HTTPException(status_code=500, detail="Telegram operation failed")


@router.get("/status")
def status():
    st = get_telegram_status()
    st["bot_runtime"] = get_telegram_bot_runtime_status()
    return st


@router.put("/settings")
def settings(data: TelegramSettings):
    try:
        st = save_telegram_settings(
            data.bot_token,
            data.chat_id,
            enabled=data.enabled,
            commands_enabled=data.commands_enabled,
        )
        st["bot_runtime"] = get_telegram_bot_runtime_status()
        return st
    except Exception as exc:
        raise _error(exc)


@router.delete("/settings")
def delete_settings():
    return clear_telegram_settings()


@router.post("/test")
def test_message(data: TelegramTestMessage | None = None):
    try:
        result = send_message(data.text if data and data.text else "Trading Agent Telegram notifications are connected.")
        return {"status": "sent", "message_id": result.get("result", {}).get("message_id")}
    except Exception as exc:
        raise _error(exc)


@router.post("/commands/poll")
def poll_commands():
    """Poll Telegram updates once and dispatch any authorized user commands."""
    return poll_telegram_once(long_poll_seconds=0)


@router.post("/daily-report")
def send_daily_report_now():
    """Manually send the 4:05 PM IST cash-equity race & portfolio digest via Telegram."""
    try:
        return maybe_send_daily_405pm_report(force=True)
    except Exception as exc:
        raise _error(exc)
