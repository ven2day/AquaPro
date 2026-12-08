"""DhanHQ v2 FastAPI router — Auth, 5 Data APIs, Instrument Search, Portfolio Sync, CAS Live Feed."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.brokers.dhan import DHAN_NEWS_CATEGORIES, DhanApiError, get_dhan_client
from backend.brokers.dhan_auth import (
    DhanAuthError,
    consume_consent_token,
    fetch_dhan_profile,
    generate_consent_url,
    generate_token_with_totp,
    renew_access_token,
)
from backend.brokers.dhan_config import get_dhan_status, save_dhan_credentials
from backend.brokers.dhan_feeds import get_cas_manager
from backend.brokers.dhan_instruments import search_instruments
from backend.positions import sync_positions_from_dhan

router = APIRouter(prefix="/api/dhan", tags=["dhan"])


class DhanCredentialsRequest(BaseModel):
    client_id: Optional[str] = None
    access_token: Optional[str] = None
    auth_mode: Optional[str] = None
    api_key: Optional[str] = None
    api_secret: Optional[str] = None
    pin: Optional[str] = None
    totp_secret: Optional[str] = None


class DhanTotpAuthRequest(BaseModel):
    totp_code: Optional[str] = None
    pin: Optional[str] = None
    client_id: Optional[str] = None


class DhanConsentStartRequest(BaseModel):
    client_id: Optional[str] = None
    api_key: Optional[str] = None
    api_secret: Optional[str] = None


class DhanConsentConsumeRequest(BaseModel):
    token_id: str
    client_id: Optional[str] = None
    api_key: Optional[str] = None
    api_secret: Optional[str] = None


class DhanMoversRequest(BaseModel):
    exchange_segment: str = "NSE_EQ"
    instrument: str | list[str] = "EQUITY"
    category: str = "PRICE_GAINERS"
    expiry: Optional[str] = None
    universe: Optional[str] = "NIFTY_50"
    limit: int = 20


class DhanNewsRequest(BaseModel):
    categories: Optional[list[str]] = None
    limit: int = 20
    universe: Optional[str] = None
    stock_symbols: Optional[list[str]] = None


class CASStartRequest(BaseModel):
    symbols: list[str]


def _handle_dhan_error(exc: Exception) -> HTTPException:
    if isinstance(exc, DhanAuthError):
        return HTTPException(status_code=401, detail=str(exc))
    if isinstance(exc, DhanApiError):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=502, detail=str(exc))


@router.get("/status")
def status():
    return get_dhan_status()


@router.post("/credentials")
def save_credentials(req: DhanCredentialsRequest):
    save_dhan_credentials(
        client_id=req.client_id,
        access_token=req.access_token,
        auth_mode=req.auth_mode,
        api_key=req.api_key,
        api_secret=req.api_secret,
        pin=req.pin,
        totp_secret=req.totp_secret,
    )
    return {"status": "saved", "dhan": get_dhan_status()}


@router.post("/auth/totp")
def auth_totp(req: DhanTotpAuthRequest):
    try:
        return generate_token_with_totp(totp_code=req.totp_code, pin=req.pin, client_id=req.client_id)
    except Exception as exc:
        raise _handle_dhan_error(exc)


@router.post("/auth/consent/start")
def auth_consent_start(req: DhanConsentStartRequest):
    try:
        return generate_consent_url(client_id=req.client_id, api_key=req.api_key, api_secret=req.api_secret)
    except Exception as exc:
        raise _handle_dhan_error(exc)


@router.post("/auth/consent/consume")
def auth_consent_consume(req: DhanConsentConsumeRequest):
    try:
        return consume_consent_token(
            token_id=req.token_id,
            client_id=req.client_id,
            api_key=req.api_key,
            api_secret=req.api_secret,
        )
    except Exception as exc:
        raise _handle_dhan_error(exc)


@router.post("/auth/renew")
def auth_renew():
    try:
        return renew_access_token()
    except Exception as exc:
        raise _handle_dhan_error(exc)


@router.get("/profile")
def profile():
    try:
        return fetch_dhan_profile()
    except Exception as exc:
        raise _handle_dhan_error(exc)


@router.get("/company-info/{symbol}")
def company_info(symbol: str, exchange_segment: Optional[str] = None):
    try:
        return get_dhan_client().get_company_info(symbol, exchange_segment=exchange_segment)
    except Exception as exc:
        raise _handle_dhan_error(exc)


@router.get("/technicals/{symbol}")
def technicals(symbol: str, timeframe: str = "D", exchange_segment: Optional[str] = None):
    try:
        return get_dhan_client().get_technical_indicators(symbol, timeframe=timeframe, exchange_segment=exchange_segment)
    except Exception as exc:
        raise _handle_dhan_error(exc)


@router.post("/market-movers")
def market_movers(req: DhanMoversRequest):
    try:
        return get_dhan_client().get_market_movers(
            exchange_segment=req.exchange_segment,
            instrument=req.instrument,
            category=req.category,
            expiry=req.expiry,
            universe=req.universe,
            limit=req.limit,
        )
    except Exception as exc:
        raise _handle_dhan_error(exc)


@router.get("/news/categories")
def news_categories():
    return {"categories": DHAN_NEWS_CATEGORIES}


@router.post("/news")
def news(req: DhanNewsRequest):
    try:
        return get_dhan_client().get_news_headlines(
            categories=req.categories,
            limit=req.limit,
            universe=req.universe,
            stock_symbols=req.stock_symbols,
        )
    except Exception as exc:
        raise _handle_dhan_error(exc)


@router.get("/instruments/search")
def instruments_search(q: str, exchange_segment: str = "NSE_EQ", limit: int = 20):
    return {"results": search_instruments(q, exchange_segment=exchange_segment, limit=limit)}


@router.post("/positions/sync")
def sync_positions():
    try:
        return sync_positions_from_dhan()
    except Exception as exc:
        raise _handle_dhan_error(exc)


@router.get("/cas/status")
def cas_status():
    return get_cas_manager().status()


@router.post("/cas/start")
def cas_start(req: CASStartRequest):
    try:
        return get_cas_manager().start(req.symbols)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/cas/stop")
def cas_stop():
    return get_cas_manager().stop()
