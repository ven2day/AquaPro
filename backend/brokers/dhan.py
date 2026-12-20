"""DhanHQ v2 REST Client — Candles, Quotes, Read-Only Portfolio, and the 5 New Data APIs.

Implements:
- Historical Daily (/charts/historical) & Intraday (/charts/intraday) Candles with window chunking
- Market Feed Quotes (/marketfeed/ltp, /ohlc, /quote)
- Company Info API (/data/companyinfo)
- Technical Indicator API (/data/technical — 24 indicators)
- Market Movers API (/data/marketmovers)
- News Headlines API (/data/newsheadline — 19 categories + sentiment)
- Read-only Holdings & Positions (/holdings, /positions)

Enforces per-process token-bucket pacing & concurrency limits from DhanConfig.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
import logging
import time
from typing import Any, Iterable, Optional
import uuid

import httpx
import pandas as pd

from backend.brokers._base import AsyncRateLimiter, BaseBroker, _RetrySignal, assert_live_enabled
from backend.brokers._loop import AsyncClientHolder, maybe_await
from backend.brokers.dhan_config import (
    DhanConfig,
    is_dhan_configured,
    is_dhan_token_known_invalid,
    load_dhan_config,
    mark_dhan_token_invalid,
)
from backend.brokers.dhan_instruments import DhanInstrument, resolve_instrument

ALL_24_DHAN_INDICATORS: list[str] = [
    "SMA_5", "SMA_10", "SMA_20", "SMA_50", "SMA_100", "SMA_200",
    "EMA_5", "EMA_10", "EMA_20", "EMA_50", "EMA_100", "EMA_200",
    "RSI_14", "MACD_HIST", "STOCH", "STOCHRSI_14",
    "ATR_14", "ADX_14", "UO", "ROC", "WILLR",
    "PIVOT_CLASSIC", "PIVOT_FIBONACCI", "PIVOT_CAMARILLA",
]

DHAN_NEWS_CATEGORIES: list[str] = [
    "ALL", "MARKETS", "COMPANIES", "ECONOMY", "IPO", "EARNINGS",
    "BANKING", "IT", "AUTO", "PHARMA", "ENERGY", "METALS",
    "COMMODITIES", "GLOBAL", "FII_DII", "RBI", "REGULATORY",
    "DIVIDENDS", "CORPORATE_ACTIONS",
]


class DhanApiError(RuntimeError):
    """Raised when a DhanHQ v2 Data/Portfolio API request fails."""


_logger = logging.getLogger("aquapro.brokers.dhan")


DHAN_PUBLISHED_MAX_CONCURRENT = 5
_LIMITER = AsyncRateLimiter(max_concurrent_cap=DHAN_PUBLISHED_MAX_CONCURRENT)
metrics: dict[str, int] = _LIMITER.metrics


def get_dhan_metrics() -> dict[str, int]:
    return dict(metrics)


_HTTP_HOLDER = AsyncClientHolder(max_connections=50, max_keepalive=20, timeout=15.0)


def get_dhan_http_client() -> httpx.AsyncClient:
    """Return lazily created module-level shared httpx.AsyncClient for DhanHQ."""
    return DhanClient.get_http_client()


async def close_dhan_http_client() -> None:
    """Close shared Dhan httpx.AsyncClient instance(s) on shutdown."""
    await DhanClient.aclose_http_client()


def _period_to_days(period: str) -> int:
    p = (period or "6mo").strip().lower()
    mapping = {
        "1d": 2, "5d": 7, "1mo": 32, "3mo": 95,
        "6mo": 186, "1y": 366, "2y": 732, "5y": 1825, "max": 1830,
    }
    return mapping.get(p, 186)


def _interval_to_dhan_minutes(interval: str) -> Optional[int]:
    i = (interval or "1d").strip().lower()
    mapping = {"1m": 1, "5m": 5, "15m": 15, "25m": 25, "60m": 60, "1h": 60}
    return mapping.get(i)


class DhanClient(BaseBroker):
    """Async HTTP client for DhanHQ v2 REST & Data APIs backed by BaseBroker pooling & limiter."""

    _http_holder = _HTTP_HOLDER
    _rate_limiter = _LIMITER
    api_error_cls = DhanApiError

    def __init__(self, cfg: Optional[DhanConfig] = None) -> None:
        self.cfg = cfg or load_dhan_config()

    def _headers(self) -> dict[str, str]:
        return {
            "access-token": self.cfg.access_token,
            "client-id": self.cfg.client_id,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    async def _require_auth(self) -> None:
        if not self.cfg.access_token and self.cfg.client_id and self.cfg.pin and self.cfg.totp_secret and self.cfg.auth_mode in {"totp_pin", "auto"}:
            try:
                from backend.brokers.dhan_auth import try_auto_refresh_totp

                if await asyncio.to_thread(try_auto_refresh_totp, allow_missing=True):
                    self.cfg = load_dhan_config()
            except Exception:
                pass
        if not (self.cfg.client_id and self.cfg.access_token):
            raise DhanApiError(
                "DhanHQ v2 credentials are not configured (ATLASPRO_DHAN_CLIENT_ID + ATLASPRO_DHAN_ACCESS_TOKEN)."
            )

    @staticmethod
    def _is_auth_error(status_code: int, data: dict[str, Any], msg: str) -> bool:
        if status_code == 401:
            return True
        if status_code == 400:
            low = (msg or "").lower()
            err_code = str(data.get("errorCode") or "").upper()
            raw_data = data.get("data")
            data_str = str(raw_data).lower() if raw_data is not None else ""
            if (
                err_code in {"DH-906", "DH-901", "808"}
                or "invalid token" in low
                or "token invalid" in low
                or "token expired" in low
                or "authentication failed" in low
                or "invalid token" in data_str
                or "token invalid" in data_str
                or "authentication failed" in data_str
            ):
                return True
        return False

    async def request(
        self,
        method: str,
        endpoint: str,
        payload: Optional[dict[str, Any]] = None,
        *,
        retry_transient: bool = True,
    ) -> dict[str, Any]:
        await self._require_auth()
        return await self._request_once(
            method,
            endpoint,
            payload,
            allow_refresh=True,
            retry_transient=retry_transient,
        )

    @staticmethod
    def _parse_order_timestamp(order: dict[str, Any]) -> Optional[datetime]:
        from tradingagents.utils.market_calendar import IST

        for key in ("createTime", "updateTime", "exchangeTime", "createdAt", "orderDateTime"):
            raw = order.get(key)
            if not raw:
                continue
            text = str(raw).strip()
            for fmt in ("%Y-%m-%d %H:%M:%S", "%d/%m/%Y %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
                try:
                    dt = datetime.strptime(text[:19], fmt)
                    return IST.localize(dt) if hasattr(IST, "localize") else dt.replace(tzinfo=IST)
                except Exception:
                    continue
        return None

    async def _find_recent_order_by_correlation(
        self,
        correlation_id: str,
        window_seconds: float = 60.0,
    ) -> Optional[dict[str, Any]]:
        """Check GET /orders for an order matching correlationId from the last window_seconds."""
        from tradingagents.utils.market_calendar import IST

        orders_raw = await self._request_once("GET", "/orders", allow_refresh=False, retry_transient=False)
        rows = orders_raw.get("data", []) if isinstance(orders_raw, dict) else orders_raw
        if not isinstance(rows, list):
            return None
        now_ist = datetime.now(IST)
        for o in rows:
            if not isinstance(o, dict):
                continue
            if str(o.get("correlationId") or "").strip() != correlation_id:
                continue
            ts = self._parse_order_timestamp(o)
            if ts is not None and abs((now_ist - ts).total_seconds()) > window_seconds:
                continue
            return o
        return None

    async def _request_once(
        self,
        method: str,
        endpoint: str,
        payload: Optional[dict[str, Any]] = None,
        allow_refresh: bool = True,
        retry_transient: bool = True,
    ) -> dict[str, Any]:
        url = f"{self.cfg.api_base_url}{endpoint}"
        body = dict(payload) if payload is not None else None
        if body is not None:
            body.setdefault("dhanClientId", self.cfg.client_id)

        timeout = httpx.Timeout(timeout=self.cfg.timeout_seconds, connect=self.cfg.connect_timeout_seconds)
        attempts = self.cfg.max_attempts if retry_transient else 1

        async def _handle_resp(resp: httpx.Response, parsed: Any) -> dict[str, Any]:
            if 200 <= resp.status_code < 300:
                return parsed if isinstance(parsed, dict) else {"data": parsed}
            data = parsed if isinstance(parsed, dict) else {"data": parsed}
            msg = data.get("errorMessage") or data.get("message") or str(data)
            if self._is_auth_error(resp.status_code, data, msg):
                mark_dhan_token_invalid(
                    self.cfg.access_token,
                    f"Dhan API error {resp.status_code} ({endpoint}): {msg}",
                    client_id=self.cfg.client_id,
                )
                if allow_refresh:
                    from backend.brokers.dhan_auth import try_auto_refresh_totp

                    if await asyncio.to_thread(try_auto_refresh_totp, failed_token=self.cfg.access_token):
                        self.cfg = load_dhan_config()
                        if method.upper() == "POST" and endpoint == "/orders" and body and body.get("correlationId"):
                            corr_id = str(body["correlationId"]).strip()
                            existing = await self._find_recent_order_by_correlation(corr_id)
                            if existing is not None:
                                _logger.info(
                                    "Dhan verify-before-retry found existing orderId=%s for correlationId=%s; skipping duplicate POST",
                                    existing.get("orderId"),
                                    corr_id,
                                )
                                return existing
                        return await self._request_once(
                            method,
                            endpoint,
                            payload,
                            allow_refresh=False,
                            retry_transient=retry_transient,
                        )
                raise DhanApiError(f"Dhan API error {resp.status_code} ({endpoint}): {msg}")
            if resp.status_code in self.retry_statuses:
                raise _RetrySignal()
            raise DhanApiError(f"Dhan API error {resp.status_code} ({endpoint}): {msg}")

        return await self._request_with_retry(
            endpoint=endpoint,
            client_factory=get_dhan_http_client,
            invoker=lambda client: client.request(
                method=method.upper(),
                url=url,
                json=body,
                headers=self._headers(),
                timeout=timeout,
            ),
            response_handler=_handle_resp,
            max_rps=self.cfg.max_requests_per_second,
            max_concurrent=self.cfg.max_concurrent_requests,
            attempts=attempts,
            error_prefix="Dhan",
        )

    def _resolve(self, symbol_or_id: str, exchange_segment: Optional[str] = None) -> DhanInstrument:
        inst = resolve_instrument(symbol_or_id, exchange_segment=exchange_segment)
        if not inst:
            raise DhanApiError(f"Could not resolve symbol '{symbol_or_id}' in Dhan instrument master.")
        return inst

    # --- Historical & Intraday Candles ---

    async def fetch_historical_daily(
        self,
        symbol: str,
        from_date: str,
        to_date: str,
        oi: bool = False,
        exchange_segment: Optional[str] = None,
    ) -> dict[str, Any]:
        inst = self._resolve(symbol, exchange_segment=exchange_segment)
        return await maybe_await(
            self.request(
                "POST",
                "/charts/historical",
                {
                    "securityId": inst.security_id,
                    "exchangeSegment": inst.exchange_segment,
                    "instrument": inst.instrument,
                    "expiryCode": 0,
                    "oi": oi,
                    "fromDate": from_date,
                    "toDate": to_date,
                },
            )
        )

    async def fetch_intraday_candles(
        self,
        symbol: str,
        from_date: str,
        to_date: str,
        interval: int = 15,
        oi: bool = False,
        exchange_segment: Optional[str] = None,
    ) -> dict[str, Any]:
        inst = self._resolve(symbol, exchange_segment=exchange_segment)
        return await maybe_await(
            self.request(
                "POST",
                "/charts/intraday",
                {
                    "securityId": inst.security_id,
                    "exchangeSegment": inst.exchange_segment,
                    "instrument": inst.instrument,
                    "interval": str(interval),
                    "oi": oi,
                    "fromDate": from_date,
                    "toDate": to_date,
                },
            )
        )

    async def fetch_ohlcv_dataframe(
        self,
        symbol: str,
        period: str = "6mo",
        interval: str = "1d",
        exchange_segment: Optional[str] = None,
    ) -> pd.DataFrame:
        """Fetch OHLCV candles from DhanHQ v2 formatted identically to yfinance DataFrames."""
        from tradingagents.utils.market_calendar import IST

        days = _period_to_days(period)
        end_d = datetime.now(IST).date()
        start_d = end_d - timedelta(days=days)
        intraday_mins = _interval_to_dhan_minutes(interval)

        frames: list[pd.DataFrame] = []
        deadline = time.monotonic() + self.cfg.candle_request_deadline_seconds

        if intraday_mins is None:
            # Daily candles in chunks stepping backward from end_d so newest bars are never truncated
            win = self.cfg.daily_window_days
            cur_end = end_d
            windows_used = 0
            while cur_end >= start_d and windows_used < self.cfg.candle_max_windows_per_request:
                if time.monotonic() > deadline:
                    break
                cur_start = max(start_d, cur_end - timedelta(days=win - 1))
                raw = await self.fetch_historical_daily(
                    symbol,
                    from_date=cur_start.isoformat(),
                    to_date=(cur_end + timedelta(days=1)).isoformat(),
                    exchange_segment=exchange_segment,
                )
                df = self._raw_candles_to_df(raw)
                if not df.empty:
                    frames.append(df)
                cur_end = cur_start - timedelta(days=1)
                windows_used += 1
        else:
            # Intraday candles stepping backward from end_d so the newest sessions are always included
            max_hist = min(days, self.cfg.intraday_history_days)
            min_start = end_d - timedelta(days=max_hist)
            win = self.cfg.intraday_window_days
            cur_end = end_d
            windows_used = 0
            while cur_end >= min_start and windows_used < self.cfg.candle_max_windows_per_request:
                if time.monotonic() > deadline:
                    break
                cur_start = max(min_start, cur_end - timedelta(days=win - 1))
                raw = await self.fetch_intraday_candles(
                    symbol,
                    from_date=f"{cur_start.isoformat()} 09:00:00",
                    to_date=f"{cur_end.isoformat()} 15:30:00",
                    interval=intraday_mins,
                    exchange_segment=exchange_segment,
                )
                df = self._raw_candles_to_df(raw)
                if not df.empty:
                    frames.append(df)
                cur_end = cur_start - timedelta(days=1)
                windows_used += 1

        if not frames:
            return pd.DataFrame()
        merged = pd.concat(frames).sort_index()
        out = merged[~merged.index.duplicated(keep="last")]
        if not out.empty:
            now_ist = datetime.now(IST)
            latest_ts = pd.Timestamp(out.index[-1])
            if intraday_mins is None:
                close_naive = datetime.combine(latest_ts.date(), datetime.min.time()).replace(hour=15, minute=30)
                bar_end = IST.localize(close_naive) if hasattr(IST, "localize") else close_naive.replace(tzinfo=IST)
            else:
                ts_ist = latest_ts.tz_localize(IST) if latest_ts.tzinfo is None else latest_ts.tz_convert(IST)
                bar_end = ts_ist.to_pydatetime() + timedelta(minutes=intraday_mins)
            out.attrs["is_forming"] = bool(bar_end > now_ist)
        else:
            out.attrs["is_forming"] = False
        return out

    @staticmethod
    def _raw_candles_to_df(raw: dict[str, Any]) -> pd.DataFrame:
        ts_list = raw.get("timestamp") or []
        if not ts_list:
            return pd.DataFrame()
        idx = pd.to_datetime(ts_list, unit="s", utc=True).tz_convert("Asia/Kolkata")
        df = pd.DataFrame(
            {
                "Open": raw.get("open", []),
                "High": raw.get("high", []),
                "Low": raw.get("low", []),
                "Close": raw.get("close", []),
                "Volume": raw.get("volume", [0] * len(ts_list)),
            },
            index=idx,
        )
        for col in ("Open", "High", "Low", "Close", "Volume"):
            df[col] = pd.to_numeric(df[col], errors="coerce")
        return df.dropna(subset=["Close"])

    # --- Market Quotes ---

    async def get_ltp(self, symbols: Iterable[str], exchange_segment: Optional[str] = None) -> dict[str, Any]:
        sec_map: dict[str, list[int]] = {}
        for sym in symbols:
            inst = self._resolve(sym, exchange_segment=exchange_segment)
            sec_map.setdefault(inst.exchange_segment, []).append(int(inst.security_id))
        return await maybe_await(self.request("POST", "/marketfeed/ltp", sec_map))

    async def get_quote(self, symbols: Iterable[str], exchange_segment: Optional[str] = None) -> dict[str, Any]:
        sec_map: dict[str, list[int]] = {}
        for sym in symbols:
            inst = self._resolve(sym, exchange_segment=exchange_segment)
            sec_map.setdefault(inst.exchange_segment, []).append(int(inst.security_id))
        return await maybe_await(self.request("POST", "/marketfeed/quote", sec_map))

    # --- 1. Company Info API ---

    async def get_company_info(
        self,
        symbol: str,
        metrics: Optional[list[str]] = None,
        exchange_segment: Optional[str] = None,
    ) -> dict[str, Any]:
        inst = self._resolve(symbol, exchange_segment=exchange_segment)
        return await maybe_await(
            self.request(
                "POST",
                "/data/companyinfo",
                {
                    "securityId": inst.security_id,
                    "exchangeSegment": inst.exchange_segment,
                    "instrument": "EQUITY",
                    "metrics": metrics or ["CO", "RATIOS", "SHP"],
                },
            )
        )

    # --- 2. Technical Indicator API (24 Indicators) ---

    async def get_technical_indicators(
        self,
        symbol: str,
        timeframe: str = "D",
        indicators: Optional[list[str]] = None,
        exchange_segment: Optional[str] = None,
    ) -> dict[str, Any]:
        inst = self._resolve(symbol, exchange_segment=exchange_segment)
        tf = str(timeframe).upper()
        if tf not in {"1", "5", "15", "D"}:
            tf = "D"
        return await maybe_await(
            self.request(
                "POST",
                "/data/technical",
                {
                    "securityId": inst.security_id,
                    "exchangeSegment": inst.exchange_segment,
                    "instrument": inst.instrument if inst.instrument in {"EQUITY", "INDEX"} else "EQUITY",
                    "timeframe": tf,
                    "indicators": indicators or ALL_24_DHAN_INDICATORS,
                },
            )
        )

    # --- 3. Market Movers API ---

    async def get_market_movers(
        self,
        exchange_segment: str = "NSE_EQ",
        instrument: str | list[str] = "EQUITY",
        category: str = "PRICE_GAINERS",
        expiry: Optional[str] = None,
        universe: Optional[str] = "NIFTY_50",
        limit: Optional[int] = 20,
    ) -> dict[str, Any]:
        inst_list = [instrument] if isinstance(instrument, str) else list(instrument)
        payload: dict[str, Any] = {
            "exchangeSegment": exchange_segment,
            "instrument": inst_list,
            "category": category,
        }
        if expiry:
            payload["expiry"] = expiry
        if universe and exchange_segment in ("NSE_EQ", "BSE_EQ"):
            payload["universe"] = universe
        if limit is not None:
            payload["limit"] = max(1, min(100, int(limit)))
        return await maybe_await(self.request("POST", "/data/marketmovers", payload))

    # --- 4. News Headlines API (19 Categories + Sentiment) ---

    async def get_news_headlines(
        self,
        categories: Optional[list[str]] = None,
        limit: int = 20,
        universe: Optional[str] = None,
        stock_symbols: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "categories": categories or ["ALL"],
            "limit": max(1, min(50, int(limit))),
        }
        if universe in ("PORTFOLIO", "WATCHLIST"):
            payload["universe"] = universe
        if stock_symbols:
            sec_ids: list[str] = []
            for s in stock_symbols:
                inst = resolve_instrument(s)
                sec_ids.append(inst.security_id if inst else str(s))
            payload["stockList"] = sec_ids
        return await maybe_await(self.request("POST", "/data/newsheadline", payload))

    # --- Portfolio, Orders & eDIS ---

    async def get_holdings(self) -> list[dict[str, Any]]:
        raw = await maybe_await(self.request("GET", "/holdings"))
        rows = raw.get("data", raw) if isinstance(raw, dict) else raw
        return rows if isinstance(rows, list) else []

    async def get_positions(self) -> list[dict[str, Any]]:
        raw = await maybe_await(self.request("GET", "/positions"))
        rows = raw.get("data", raw) if isinstance(raw, dict) else raw
        return rows if isinstance(rows, list) else []

    async def get_orders(self) -> list[dict[str, Any]]:
        raw = await maybe_await(self.request("GET", "/orders"))
        rows = raw.get("data", raw) if isinstance(raw, dict) else raw
        return rows if isinstance(rows, list) else []

    async def get_order_by_id(self, order_id: str) -> dict[str, Any]:
        oid = str(order_id or "").strip()
        if not oid:
            raise DhanApiError("order_id is required.")
        return await maybe_await(self.request("GET", f"/orders/{oid}"))

    async def place_order(
        self,
        *,
        symbol: Optional[str] = None,
        security_id: Optional[str] = None,
        exchange_segment: Optional[str] = None,
        transaction_type: str,
        quantity: int,
        price: float = 0.0,
        order_type: str = "LIMIT",
        product_type: str = "CNC",
        validity: str = "DAY",
        trigger_price: float = 0.0,
        disclosed_quantity: int = 0,
        after_market_order: bool = False,
        amo_time: str = "OPEN",
        correlation_id: Optional[str] = None,
    ) -> dict[str, Any]:
        assert_live_enabled("DhanClient.place_order")
        tx = str(transaction_type or "").strip().upper()
        if tx not in {"BUY", "SELL"}:
            raise ValueError("transaction_type is required and must be BUY or SELL")
        qty = int(quantity)
        if qty <= 0:
            raise DhanApiError("Order quantity must be greater than zero.")
        seg = (exchange_segment or "NSE_EQ").strip().upper()
        sec_id = str(security_id or "").strip()
        tick = 0.05
        if not sec_id:
            if not symbol:
                raise DhanApiError("Either symbol or security_id is required to place an order.")
            inst = self._resolve(symbol, exchange_segment=seg)
            sec_id = inst.security_id
            seg = inst.exchange_segment
            tick = inst.tick_size

        otype = order_type.strip().upper()
        prod = product_type.strip().upper()
        val = validity.strip().upper()
        from backend.brokers.dhan_instruments import round_to_tick

        clean_price = round_to_tick(float(price), tick) if otype in {"LIMIT", "STOP_LOSS"} else 0.0
        clean_trigger = round_to_tick(float(trigger_price), tick) if otype in {"STOP_LOSS", "STOP_LOSS_MARKET"} else 0.0
        if otype == "LIMIT" and clean_price <= 0:
            raise DhanApiError("Limit price must be greater than zero for LIMIT orders.")

        eff_corr_id = (str(correlation_id).strip() if correlation_id else "") or str(uuid.uuid4())
        payload: dict[str, Any] = {
            "dhanClientId": self.cfg.client_id,
            "transactionType": tx,
            "exchangeSegment": seg,
            "productType": prod,
            "orderType": otype,
            "validity": val,
            "securityId": sec_id,
            "quantity": qty,
            "disclosedQuantity": max(0, int(disclosed_quantity)),
            "price": clean_price,
            "triggerPrice": clean_trigger,
            "afterMarketOrder": bool(after_market_order),
            "correlationId": eff_corr_id[:36],
        }
        if after_market_order:
            payload["amoTime"] = (amo_time or "OPEN").strip().upper()

        _logger.info(
            "Dhan place_order correlation_id=%s symbol=%s security_id=%s side=%s qty=%d price=%.2f",
            payload["correlationId"],
            symbol or sec_id,
            sec_id,
            tx,
            qty,
            clean_price,
        )
        # Do not auto-retry POST /orders on network timeouts to avoid duplicate live orders.
        return await maybe_await(self.request("POST", "/orders", payload, retry_transient=False))

    async def cancel_order(self, order_id: str) -> dict[str, Any]:
        oid = str(order_id or "").strip()
        if not oid:
            raise DhanApiError("order_id is required to cancel.")
        return await maybe_await(self.request("DELETE", f"/orders/{oid}", retry_transient=False))

    async def get_edis_status(self, isin: str = "ALL") -> dict[str, Any]:
        clean_isin = (isin or "ALL").strip().upper()
        return await maybe_await(self.request("GET", f"/edis/inquire/{clean_isin}"))

    async def generate_edis_tpin(self) -> dict[str, Any]:
        return await maybe_await(self.request("GET", "/edis/tpin"))

    async def generate_edis_form(
        self,
        isin: str,
        qty: int,
        exchange: str = "NSE",
        segment: str = "EQ",
        bulk: bool = False,
    ) -> dict[str, Any]:
        payload = {
            "isin": isin.strip().upper(),
            "qty": max(1, int(qty)),
            "exchange": exchange.strip().upper(),
            "segment": segment.strip().upper(),
            "bulk": bool(bulk),
        }
        return await maybe_await(self.request("POST", "/edis/form", payload, retry_transient=False))


def get_dhan_client() -> DhanClient:
    return DhanClient(load_dhan_config())


def dhan_ready() -> bool:
    if not is_dhan_configured():
        return False
    invalid, _ = is_dhan_token_known_invalid()
    return not invalid
