"""Zerodha Kite Connect v3 FastAPI router — Read-Only OAuth Session & Portfolio Sync."""

from __future__ import annotations

import asyncio
from typing import Optional
from urllib.parse import quote_plus

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from backend.auth import frontend_page_url
from backend.brokers._loop import maybe_await
from backend.brokers.kite import (
    KiteApiError,
    KiteAuthError,
    disconnect_kite_session,
    exchange_kite_request_token,
    get_kite_login_url,
)
from backend.brokers.kite_config import get_kite_status, save_kite_credentials
from backend.positions import sync_positions_from_kite

router = APIRouter(prefix="/api/kite", tags=["kite"])


class KiteCredentialsRequest(BaseModel):
    api_key: Optional[str] = None
    api_secret: Optional[str] = None
    user_id: Optional[str] = None
    client_id: Optional[str] = None
    access_token: Optional[str] = None


class KiteSessionRequest(BaseModel):
    request_token: str
    api_key: Optional[str] = None
    api_secret: Optional[str] = None
    user_id: Optional[str] = None
    client_id: Optional[str] = None


def _handle_kite_error(exc: Exception) -> HTTPException:
    if isinstance(exc, KiteAuthError):
        return HTTPException(status_code=401, detail=str(exc))
    if isinstance(exc, KiteApiError):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=502, detail=str(exc))


@router.get("/status")
async def status(verify: Optional[bool] = None):
    return await asyncio.to_thread(get_kite_status, verify=verify)


@router.post("/credentials")
async def save_credentials(req: KiteCredentialsRequest):
    save_kite_credentials(
        api_key=req.api_key,
        api_secret=req.api_secret,
        user_id=req.user_id if req.user_id is not None else req.client_id,
        access_token=req.access_token,
    )
    return {"status": "saved", "kite": get_kite_status(verify=False)}


@router.get("/login-url")
async def login_url(redirect_params: Optional[str] = None):
    try:
        return get_kite_login_url(redirect_params=redirect_params)
    except Exception as exc:
        raise _handle_kite_error(exc)


@router.post("/session")
async def create_session(req: KiteSessionRequest):
    try:
        res = await maybe_await(
            exchange_kite_request_token(
                request_token_or_url=req.request_token,
                api_key=req.api_key,
                api_secret=req.api_secret,
                expected_user_id=req.user_id if req.user_id is not None else req.client_id,
            )
        )
        try:
            sync_res = await asyncio.to_thread(sync_positions_from_kite)
            res["synced_count"] = sync_res.get("synced_count", 0)
        except Exception:
            pass
        try:
            from backend.auto_sell import execute_pending_kite_on_login

            as_res = await asyncio.to_thread(execute_pending_kite_on_login)
            if as_res:
                res["auto_sell"] = as_res
        except Exception:
            pass
        return res
    except Exception as exc:
        raise _handle_kite_error(exc)


@router.delete("/session")
async def clear_session():
    return await maybe_await(disconnect_kite_session())


@router.get("/callback")
async def oauth_callback(
    request_token: Optional[str] = None,
    status: Optional[str] = None,
    action: Optional[str] = None,
    message: Optional[str] = None,
):
    """Handle Zerodha Kite Connect v3 OAuth browser redirect and return to Portfolio."""
    target = frontend_page_url()
    sep = "&" if "?" in target else "?"
    if status and status.lower() != "success":
        err = message or f"Kite login {status}"
        return RedirectResponse(url=f"{target}{sep}kite_error={quote_plus(err)}", status_code=302)
    if not request_token:
        return RedirectResponse(
            url=f"{target}{sep}kite_error={quote_plus(message or 'Missing Kite request_token in redirect')}",
            status_code=302,
        )
    try:
        await maybe_await(exchange_kite_request_token(request_token))
        synced_suffix = ""
        try:
            sync_res = await asyncio.to_thread(sync_positions_from_kite)
            synced_suffix = f"&kite_synced={int(sync_res.get('synced_count') or 0)}"
        except Exception:
            pass
        return RedirectResponse(url=f"{target}{sep}kite=connected{synced_suffix}", status_code=302)
    except Exception as exc:
        return RedirectResponse(url=f"{target}{sep}kite_error={quote_plus(str(exc))}", status_code=302)


@router.post("/execute-pending")
async def execute_pending(request: Request):
    """Explicitly replay pending Kite auto-sell orders after OAuth login completion."""
    from backend.auth import auth_required, csrf_valid
    from backend.auto_sell import execute_pending_kite_on_login

    if auth_required() and not csrf_valid(request.scope):
        raise HTTPException(status_code=403, detail="CSRF validation failed")
    try:
        res = await asyncio.to_thread(execute_pending_kite_on_login)
        return {"status": "ok", "auto_sell": res}
    except Exception as exc:
        raise _handle_kite_error(exc)


@router.post("/positions/sync")
async def sync_positions():
    """Explicit, read-only holdings sync from Zerodha Kite Connect v3."""
    try:
        return await asyncio.to_thread(sync_positions_from_kite)
    except Exception as exc:
        raise _handle_kite_error(exc)
