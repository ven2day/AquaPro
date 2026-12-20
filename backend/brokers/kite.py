"""Zerodha Kite Connect v3 Client — Auth Session, Holdings, Orders & GTT Triggers."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import datetime, timezone
from typing import Any, Iterable, Optional
from urllib.parse import parse_qs, urlsplit, urlencode
import uuid

import httpx

from backend.brokers._base import AsyncRateLimiter, BaseBroker, _RetrySignal, assert_live_enabled
from backend.brokers._loop import AsyncClientHolder, maybe_await
from backend.brokers.dhan_instruments import round_to_tick
from backend.brokers.kite_config import (
    KiteConfig,
    clear_kite_session,
    current_ist_date,
    get_kite_status,
    load_kite_config,
    mark_kite_token_invalid,
    mark_kite_token_valid,
    save_kite_credentials,
)


_KITE_HTTP_HOLDER = AsyncClientHolder(max_connections=50, max_keepalive=20, timeout=15.0)
_KITE_LIMITER = AsyncRateLimiter(max_concurrent_cap=5)


def get_kite_http_client() -> httpx.AsyncClient:
    """Return lazily created module-level shared httpx.AsyncClient for Kite Connect."""
    return KiteClient.get_http_client()


async def close_kite_http_client() -> None:
    """Close shared Kite httpx.AsyncClient instance(s) on shutdown."""
    await KiteClient.aclose_http_client()


class KiteApiError(RuntimeError):
    """Raised when a Kite Connect v3 API request fails."""


class KiteAuthError(RuntimeError):
    """Raised when Kite Connect authentication or session exchange fails."""


_logger = logging.getLogger("aquapro.brokers.kite")


def extract_request_token(raw_input: str) -> str:
    """Accept either a bare Kite request_token or a full redirect URL containing ?request_token=..."""
    text = (raw_input or "").strip()
    if not text:
        return ""
    if "request_token=" in text:
        try:
            parsed = urlsplit(text if "://" in text else f"https://dummy.local/?{text.lstrip('?')}")
            qs = parse_qs(parsed.query)
            vals = qs.get("request_token") or []
            if vals:
                return vals[0].strip()
        except Exception:
            pass
    return text


def get_kite_login_url(redirect_params: Optional[str] = None) -> dict[str, str]:
    """Return the Zerodha Kite Connect v3 OAuth login URL."""
    cfg = load_kite_config()
    if not cfg.api_key:
        raise KiteAuthError("Kite API key is not configured (set KITE_API_KEY in .env or save credentials).")
    url = f"{cfg.login_base_url}?v=3&api_key={cfg.api_key}"
    if redirect_params:
        url = f"{url}&redirect_params={redirect_params}"
    return {"login_url": url}


async def exchange_kite_request_token(
    request_token_or_url: str,
    api_key: Optional[str] = None,
    api_secret: Optional[str] = None,
    expected_user_id: Optional[str] = None,
) -> dict[str, Any]:
    """Exchange a one-time Kite request_token for a daily access_token via POST /session/token."""
    cfg = load_kite_config()
    key = (api_key or cfg.api_key).strip()
    secret = (api_secret or cfg.api_secret).strip()
    req_tok = extract_request_token(request_token_or_url)
    target_uid = (expected_user_id or cfg.user_id).strip().upper()

    if not (key and secret):
        raise KiteAuthError("Kite API Key and API Secret are required (set KITE_API_KEY and KITE_API_SECRET in .env).")
    if not req_tok:
        raise KiteAuthError("A Kite request_token is required.")

    checksum = hashlib.sha256(f"{key}{req_tok}{secret}".encode("utf-8")).hexdigest()
    url = f"{cfg.api_base_url}/session/token"
    try:
        client = get_kite_http_client()
        resp = await client.post(
            url,
            headers={"X-Kite-Version": "3"},
            data={
                "api_key": key,
                "request_token": req_tok,
                "checksum": checksum,
            },
            timeout=cfg.timeout_seconds,
        )
        payload = resp.json()
    except Exception as exc:
        raise KiteAuthError(f"Kite session exchange failed: {exc}") from exc

    data = payload.get("data") if isinstance(payload, dict) else None
    access_token = (data or {}).get("access_token") if isinstance(data, dict) else None
    if resp.status_code != 200 or not access_token:
        msg = (payload.get("message") if isinstance(payload, dict) else None) or str(payload)
        raise KiteAuthError(f"Kite session rejected: {msg}")

    returned_uid = str((data or {}).get("user_id") or "").strip().upper()
    if target_uid and returned_uid and returned_uid != target_uid:
        raise KiteAuthError(
            f"Logged-in Zerodha account ({returned_uid}) does not match configured ZERODHA_CLIENT_ID ({target_uid})."
        )

    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    save_kite_credentials(
        user_id=returned_uid or target_uid or None,
        user_name=str((data or {}).get("user_name") or (data or {}).get("user_shortname") or "").strip() or None,
        access_token=access_token,
        token_date=current_ist_date(),
        token_updated_at=now_iso,
    )
    mark_kite_token_valid(access_token, api_key=key, profile=data)
    return {
        "status": "authenticated",
        "kite": get_kite_status(verify=False),
    }


class KiteClient(BaseBroker):
    """Async HTTP client for Zerodha Kite Connect v3 backed by BaseBroker pooling, rate limiter & retry."""

    _http_holder = _KITE_HTTP_HOLDER
    _rate_limiter = _KITE_LIMITER
    api_error_cls = KiteApiError
    DEFAULT_MAX_RPS = 8.0
    DEFAULT_MAX_CONCURRENT = 5
    DEFAULT_MAX_ATTEMPTS = 3

    def __init__(self, cfg: Optional[KiteConfig] = None) -> None:
        self.cfg = cfg or load_kite_config()

    def _headers(self) -> dict[str, str]:
        return {
            "X-Kite-Version": "3",
            "Authorization": f"token {self.cfg.api_key}:{self.cfg.access_token}",
            "Accept": "application/json",
        }

    def _require_auth(self) -> None:
        if not (self.cfg.api_key and self.cfg.access_token):
            raise KiteAuthError("Zerodha Kite session is not active. Complete Kite login in Portfolio.")

    def _parse_response(self, resp: httpx.Response, endpoint: str, payload: Any = None) -> Any:
        if payload is None:
            payload = self.parse_json_response(resp)

        if 200 <= resp.status_code < 300 and isinstance(payload, dict) and payload.get("status") != "error":
            return payload.get("data")

        msg = (payload.get("message") if isinstance(payload, dict) else None) or str(payload)
        err_type = str((payload.get("error_type") if isinstance(payload, dict) else "") or "")
        if resp.status_code in (401, 403) or err_type == "TokenException":
            mark_kite_token_invalid(
                self.cfg.access_token,
                f"Kite session expired ({resp.status_code}): {msg}",
                api_key=self.cfg.api_key,
            )
            raise KiteAuthError(f"Kite session expired or invalid: {msg}")
        raise KiteApiError(f"Kite API error {resp.status_code} ({endpoint}): {msg}")

    async def _request(
        self,
        method: str,
        endpoint: str,
        *,
        form_data: Optional[dict[str, Any]] = None,
        timeout: Optional[float] = None,
        retry_transient: bool = True,
    ) -> Any:
        self._require_auth()
        url = f"{self.cfg.api_base_url}{endpoint}"
        eff_timeout = timeout if timeout is not None else self.cfg.timeout_seconds
        m_low = method.lower()

        def _invoke(client: httpx.AsyncClient):
            fn = getattr(client, m_low)
            if form_data is not None:
                return fn(url, headers=self._headers(), data=form_data, timeout=eff_timeout)
            return fn(url, headers=self._headers(), timeout=eff_timeout)

        def _handle(resp: httpx.Response, parsed: Any) -> Any:
            if retry_transient and resp.status_code in self.retry_statuses:
                raise _RetrySignal()
            return self._parse_response(resp, endpoint, payload=parsed)

        return await self._request_with_retry(
            endpoint=endpoint,
            client_factory=get_kite_http_client,
            invoker=_invoke,
            response_handler=_handle,
            max_rps=self.DEFAULT_MAX_RPS,
            max_concurrent=self.DEFAULT_MAX_CONCURRENT,
            attempts=self.DEFAULT_MAX_ATTEMPTS if retry_transient else 1,
            error_prefix="Kite",
        )

    async def _request_get(self, endpoint: str, timeout: Optional[float] = None) -> Any:
        return await self._request("GET", endpoint, timeout=timeout, retry_transient=True)

    async def _request_post(
        self,
        endpoint: str,
        form_data: dict[str, Any],
        timeout: Optional[float] = None,
        retry_transient: bool = False,
    ) -> Any:
        return await self._request("POST", endpoint, form_data=form_data, timeout=timeout, retry_transient=retry_transient)

    async def _request_delete(self, endpoint: str, timeout: Optional[float] = None) -> Any:
        return await self._request("DELETE", endpoint, timeout=timeout, retry_transient=True)

    async def get_profile(self, timeout: Optional[float] = None) -> dict[str, Any]:
        data = await maybe_await(self._request_get("/user/profile", timeout=timeout))
        return data if isinstance(data, dict) else {}

    async def get_holdings(self) -> list[dict[str, Any]]:
        data = await maybe_await(self._request_get("/portfolio/holdings"))
        return data if isinstance(data, list) else []

    async def get_positions(self) -> dict[str, Any]:
        data = await maybe_await(self._request_get("/portfolio/positions"))
        return data if isinstance(data, dict) else {}

    async def get_ltp(self, instruments: Iterable[str]) -> dict[str, Any]:
        items = [str(x).strip() for x in instruments if str(x).strip()]
        if not items:
            return {}
        qs = urlencode([("i", sym) for sym in items])
        data = await maybe_await(self._request_get(f"/quote/ltp?{qs}"))
        return data if isinstance(data, dict) else {}

    async def get_orders(self) -> list[dict[str, Any]]:
        data = await maybe_await(self._request_get("/orders"))
        return data if isinstance(data, list) else []

    @staticmethod
    def _validate_exchange(exchange: Optional[str]) -> str:
        exch = str(exchange or "").strip().upper()
        if exch not in {"NSE", "BSE"}:
            raise ValueError(f"Unsupported exchange: {exchange}")
        return exch

    async def place_order(
        self,
        *,
        tradingsymbol: str,
        exchange: str = "NSE",
        transaction_type: str,
        quantity: int,
        price: float = 0.0,
        order_type: str = "LIMIT",
        product: str = "CNC",
        validity: str = "DAY",
        variety: str = "regular",
        trigger_price: float = 0.0,
        disclosed_quantity: int = 0,
        tag: Optional[str] = None,
    ) -> dict[str, Any]:
        assert_live_enabled("KiteClient.place_order")
        tx = str(transaction_type or "").strip().upper()
        if tx not in {"BUY", "SELL"}:
            raise ValueError("transaction_type is required and must be BUY or SELL")
        qty = int(quantity)
        if qty <= 0:
            raise KiteApiError("Order quantity must be greater than zero.")
        sym = tradingsymbol.strip().upper()
        exch = self._validate_exchange(exchange)
        otype = order_type.strip().upper()
        clean_price = round_to_tick(float(price), 0.05) if otype in {"LIMIT", "SL"} else 0.0
        if otype == "LIMIT" and clean_price <= 0:
            raise KiteApiError("Limit price must be greater than zero for LIMIT orders.")

        form: dict[str, Any] = {
            "tradingsymbol": sym,
            "exchange": exch,
            "transaction_type": tx,
            "order_type": otype,
            "quantity": qty,
            "product": product.strip().upper(),
            "validity": validity.strip().upper(),
            "disclosed_quantity": max(0, int(disclosed_quantity)),
        }
        if clean_price > 0:
            form["price"] = clean_price
        if trigger_price and trigger_price > 0:
            form["trigger_price"] = round_to_tick(float(trigger_price), 0.05)
        raw_tag = (str(tag).strip() if tag else "") or uuid.uuid4().hex
        clean_tag = re.sub(r"[^A-Za-z0-9_]", "", raw_tag)[:20]
        if not clean_tag:
            clean_tag = uuid.uuid4().hex[:20]
        form["tag"] = clean_tag

        _logger.info(
            "Kite place_order correlation_id=%s tradingsymbol=%s exchange=%s side=%s qty=%d price=%.2f",
            clean_tag,
            sym,
            exch,
            tx,
            qty,
            clean_price,
        )
        var = (variety or "regular").strip().lower()
        data = await maybe_await(self._request_post(f"/orders/{var}", form))
        return data if isinstance(data, dict) else {"order_id": str(data or "")}

    async def cancel_order(self, order_id: str, variety: str = "regular") -> dict[str, Any]:
        oid = str(order_id or "").strip()
        if not oid:
            raise KiteApiError("order_id is required to cancel.")
        var = (variety or "regular").strip().lower()
        data = await maybe_await(self._request_delete(f"/orders/{var}/{oid}"))
        return data if isinstance(data, dict) else {"order_id": oid}

    async def get_gtt_triggers(self) -> list[dict[str, Any]]:
        data = await maybe_await(self._request_get("/gtt/triggers"))
        return data if isinstance(data, list) else []

    async def place_gtt_single_sell(
        self,
        *,
        tradingsymbol: str,
        exchange: str = "NSE",
        quantity: int,
        limit_price: float,
        last_price: float,
        trigger_price: Optional[float] = None,
        product: str = "CNC",
    ) -> dict[str, Any]:
        assert_live_enabled("KiteClient.place_gtt")
        qty = int(quantity)
        if qty <= 0:
            raise KiteApiError("GTT quantity must be greater than zero.")
        sym = tradingsymbol.strip().upper()
        exch = self._validate_exchange(exchange)
        clean_limit = round_to_tick(float(limit_price), 0.05)
        clean_trig = round_to_tick(float(trigger_price if trigger_price else limit_price), 0.05)
        ltp = round(float(last_price or clean_limit), 2)
        if clean_limit <= 0 or clean_trig <= 0:
            raise KiteApiError("GTT trigger/limit price must be greater than zero.")

        condition = {
            "exchange": exch,
            "tradingsymbol": sym,
            "trigger_values": [clean_trig],
            "last_price": ltp,
        }
        orders = [
            {
                "exchange": exch,
                "tradingsymbol": sym,
                "transaction_type": "SELL",
                "quantity": qty,
                "order_type": "LIMIT",
                "product": product.strip().upper(),
                "price": clean_limit,
            }
        ]
        data = await maybe_await(
            self._request_post(
                "/gtt/triggers",
                {
                    "type": "single",
                    "condition": json.dumps(condition),
                    "orders": json.dumps(orders),
                },
            )
        )
        return data if isinstance(data, dict) else {"trigger_id": data}

    async def cancel_gtt(self, trigger_id: str | int) -> dict[str, Any]:
        tid = str(trigger_id or "").strip()
        if not tid:
            raise KiteApiError("trigger_id is required to cancel GTT.")
        data = await maybe_await(self._request_delete(f"/gtt/triggers/{tid}"))
        return data if isinstance(data, dict) else {"trigger_id": tid}


def get_kite_client() -> KiteClient:
    return KiteClient(load_kite_config())


async def verify_kite_token_cached() -> bool:
    """Verify current Kite token via GET /user/profile."""
    cfg = load_kite_config()
    if not (cfg.api_key and cfg.access_token):
        return False
    try:
        prof = await KiteClient(cfg).get_profile(timeout=4.0)
        mark_kite_token_valid(cfg.access_token, api_key=cfg.api_key, profile=prof)
        return True
    except KiteAuthError as exc:
        mark_kite_token_invalid(cfg.access_token, str(exc), api_key=cfg.api_key)
        return False
    except Exception:
        return False


async def disconnect_kite_session() -> dict[str, Any]:
    """Invalidate active Kite session token if present and clear local session state."""
    cfg = load_kite_config()
    if cfg.api_key and cfg.access_token:
        try:
            await get_kite_http_client().delete(
                f"{cfg.api_base_url}/session/token",
                params={"api_key": cfg.api_key, "access_token": cfg.access_token},
                headers={"X-Kite-Version": "3"},
                timeout=4.0,
            )
        except Exception:
            pass
    clear_kite_session()
    return {"status": "disconnected", "kite": get_kite_status(verify=False)}
