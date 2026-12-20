"""DhanHQ v2 FastAPI router — Auth, 5 Data APIs, Instrument Search, Portfolio Sync, CAS Live Feed."""

from __future__ import annotations

import asyncio
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.auto_sell import (
    AutoSellValidationError,
    cancel_auto_sell_order,
    check_holdings_edis,
    create_auto_sell_rule,
    delete_auto_sell_rule,
    execute_auto_sell,
    generate_edis_tpin_and_form,
    get_auto_sell_overview,
    save_auto_sell_config,
    update_auto_sell_rule,
)
from backend.brokers._base import LiveTradingDisabledError
from backend.brokers._loop import maybe_await
from backend.brokers.kite import KiteApiError, KiteAuthError
from backend.brokers.dhan import DhanApiError, get_dhan_client
from backend.brokers.dhan_auth import (
    DhanAuthError,
    consume_consent_token,
    generate_consent_url,
    generate_token_with_totp,
    renew_access_token,
)
from backend.brokers.dhan_config import get_dhan_status, save_dhan_credentials
from backend.brokers.dhan_feeds import get_cas_manager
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
    symbols: list[str] = []
    universe: Optional[str] = None


class AutoSellConfigRequest(BaseModel):
    enabled: Optional[bool] = None
    dry_run: Optional[bool] = None
    execution_time_ist: Optional[str] = None
    amo_time_ist: Optional[str] = None
    telegram_alerts: Optional[bool] = None


class AutoSellRuleCreateRequest(BaseModel):
    broker: str = "DHAN"
    symbol: str
    exchange_segment: Optional[str] = "NSE_EQ"
    qty_mode: str = "PERCENT"
    qty_value: float = 100.0
    limit_price: float
    order_timing: str = "MARKET_OPEN_DAY"
    priority: int = 100
    enabled: bool = True
    notes: Optional[str] = None


class AutoSellRuleUpdateRequest(BaseModel):
    broker: Optional[str] = None
    symbol: Optional[str] = None
    exchange_segment: Optional[str] = None
    qty_mode: Optional[str] = None
    qty_value: Optional[float] = None
    limit_price: Optional[float] = None
    order_timing: Optional[str] = None
    priority: Optional[int] = None
    enabled: Optional[bool] = None
    notes: Optional[str] = None


class AutoSellExecuteRequest(BaseModel):
    dry_run: Optional[bool] = None
    timing_filter: Optional[str] = None
    broker_filter: Optional[str] = None
    rule_ids: Optional[list[int]] = None


class AutoSellEdisFormRequest(BaseModel):
    symbol: str


def _handle_dhan_error(exc: Exception) -> HTTPException:
    if isinstance(exc, LiveTradingDisabledError):
        return HTTPException(status_code=500, detail=str(exc))
    if isinstance(exc, (DhanAuthError, KiteAuthError)):
        return HTTPException(status_code=401, detail=str(exc))
    if isinstance(exc, (DhanApiError, KiteApiError, AutoSellValidationError)):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=502, detail=str(exc))


@router.get("/status")
async def status(verify: Optional[bool] = None):
    return await asyncio.to_thread(get_dhan_status, verify=verify)


@router.post("/credentials")
async def save_credentials(req: DhanCredentialsRequest):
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
async def auth_totp(req: DhanTotpAuthRequest):
    try:
        return await asyncio.to_thread(generate_token_with_totp, totp_code=req.totp_code, pin=req.pin, client_id=req.client_id)
    except Exception as exc:
        raise _handle_dhan_error(exc)


@router.post("/auth/consent/start")
async def auth_consent_start(req: DhanConsentStartRequest):
    try:
        return await asyncio.to_thread(generate_consent_url, client_id=req.client_id, api_key=req.api_key, api_secret=req.api_secret)
    except Exception as exc:
        raise _handle_dhan_error(exc)


@router.post("/auth/consent/consume")
async def auth_consent_consume(req: DhanConsentConsumeRequest):
    try:
        return await asyncio.to_thread(
            consume_consent_token,
            token_id=req.token_id,
            client_id=req.client_id,
            api_key=req.api_key,
            api_secret=req.api_secret,
        )
    except Exception as exc:
        raise _handle_dhan_error(exc)


@router.post("/auth/renew")
async def auth_renew():
    try:
        return await asyncio.to_thread(renew_access_token)
    except Exception as exc:
        raise _handle_dhan_error(exc)


@router.get("/company-info/{symbol}")
async def company_info(symbol: str, exchange_segment: Optional[str] = None):
    try:
        return await maybe_await(get_dhan_client().get_company_info(symbol, exchange_segment=exchange_segment))
    except Exception as exc:
        raise _handle_dhan_error(exc)


@router.get("/technicals/{symbol}")
async def technicals(symbol: str, timeframe: str = "D", exchange_segment: Optional[str] = None):
    try:
        return await maybe_await(
            get_dhan_client().get_technical_indicators(symbol, timeframe=timeframe, exchange_segment=exchange_segment)
        )
    except Exception as exc:
        raise _handle_dhan_error(exc)


@router.post("/market-movers")
async def market_movers(req: DhanMoversRequest):
    try:
        return await maybe_await(
            get_dhan_client().get_market_movers(
                exchange_segment=req.exchange_segment,
                instrument=req.instrument,
                category=req.category,
                expiry=req.expiry,
                universe=req.universe,
                limit=req.limit,
            )
        )
    except Exception as exc:
        raise _handle_dhan_error(exc)


@router.post("/news")
async def news(req: DhanNewsRequest):
    try:
        return await maybe_await(
            get_dhan_client().get_news_headlines(
                categories=req.categories,
                limit=req.limit,
                universe=req.universe,
                stock_symbols=req.stock_symbols,
            )
        )
    except Exception as exc:
        raise _handle_dhan_error(exc)


@router.post("/positions/sync")
async def sync_positions():
    try:
        return await asyncio.to_thread(sync_positions_from_dhan)
    except Exception as exc:
        raise _handle_dhan_error(exc)


@router.get("/cas/status")
async def cas_status():
    return get_cas_manager().status()


@router.post("/cas/start")
async def cas_start(req: CASStartRequest):
    try:
        symbols = [s.strip() for s in (req.symbols or []) if s and s.strip()]
        if not symbols and req.universe:
            from backend.scanner import UNIVERSES
            from backend.universe_store import get_symbol_provenance, resolve_universe_tickers

            prov = get_symbol_provenance(base_universes=UNIVERSES)
            all_syms = resolve_universe_tickers(req.universe, base_universes=UNIVERSES, default_key="nifty100_plus_csv")
            # Put user's custom CSV symbols first so they are never truncated by live_max_subscriptions
            csv_first = [s for s in all_syms if s.upper() in prov["custom_symbol_to_lists"]]
            rest = [s for s in all_syms if s.upper() not in prov["custom_symbol_to_lists"]]
            symbols = csv_first + rest
        return get_cas_manager().start(symbols)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/cas/stop")
async def cas_stop():
    return get_cas_manager().stop()


# --- Automated Daily Sell Orders ---

@router.get("/auto-sell/overview")
async def auto_sell_overview(live: bool = True):
    try:
        return await asyncio.to_thread(get_auto_sell_overview, live=live)
    except Exception as exc:
        raise _handle_dhan_error(exc)


@router.post("/auto-sell/config")
async def auto_sell_config(req: AutoSellConfigRequest):
    try:
        return {"config": save_auto_sell_config(req.model_dump(exclude_none=True))}
    except Exception as exc:
        raise _handle_dhan_error(exc)


@router.post("/auto-sell/rules")
async def auto_sell_create_rule(req: AutoSellRuleCreateRequest):
    try:
        return {"rule": create_auto_sell_rule(req.model_dump())}
    except Exception as exc:
        raise _handle_dhan_error(exc)


@router.put("/auto-sell/rules/{rule_id}")
async def auto_sell_update_rule(rule_id: int, req: AutoSellRuleUpdateRequest):
    try:
        return {"rule": update_auto_sell_rule(rule_id, req.model_dump(exclude_unset=True))}
    except Exception as exc:
        raise _handle_dhan_error(exc)


@router.delete("/auto-sell/rules/{rule_id}")
async def auto_sell_delete_rule(rule_id: int):
    deleted = delete_auto_sell_rule(rule_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Auto-sell rule #{rule_id} not found.")
    return {"deleted": True, "id": rule_id}


@router.post("/auto-sell/execute")
async def auto_sell_execute(req: AutoSellExecuteRequest):
    try:
        return await asyncio.to_thread(
            execute_auto_sell,
            dry_run=req.dry_run,
            timing_filter=req.timing_filter,
            broker_filter=req.broker_filter,
            rule_ids=req.rule_ids,
            trigger="manual",
        )
    except Exception as exc:
        raise _handle_dhan_error(exc)


@router.post("/auto-sell/orders/{order_id}/cancel")
async def auto_sell_cancel_order(order_id: str, broker: str = "DHAN", variety: str = "regular"):
    try:
        return await asyncio.to_thread(cancel_auto_sell_order, order_id=order_id, broker=broker, variety=variety)
    except Exception as exc:
        raise _handle_dhan_error(exc)


@router.get("/auto-sell/edis/check")
async def auto_sell_edis_check(symbol: Optional[str] = None):
    try:
        return await asyncio.to_thread(check_holdings_edis, symbol=symbol)
    except Exception as exc:
        raise _handle_dhan_error(exc)


@router.post("/auto-sell/edis/form")
async def auto_sell_edis_form(req: AutoSellEdisFormRequest):
    try:
        return await asyncio.to_thread(generate_edis_tpin_and_form, req.symbol)
    except Exception as exc:
        raise _handle_dhan_error(exc)
