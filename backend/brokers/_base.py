"""Shared BaseBroker infrastructure — pooled AsyncClient, async token-bucket rate limiter, retry, and error parsing."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
import os
import time
from typing import Any, AsyncIterator, Awaitable, Callable, ClassVar, Optional

import httpx

from backend.brokers._loop import AsyncClientHolder


class LiveTradingDisabledError(RuntimeError):
    """Raised when a live broker order is attempted while AQUAPRO_LIVE_ENABLED is false."""


def is_live_enabled() -> bool:
    """Return True only when AQUAPRO_LIVE_ENABLED is explicitly enabled."""
    return os.getenv("AQUAPRO_LIVE_ENABLED", "false").strip().lower() in ("1", "true", "yes", "on")


def assert_live_enabled(context: str) -> None:
    """Global kill switch halting real broker order placement unless opted in."""
    if not is_live_enabled():
        raise LiveTradingDisabledError(
            f"AQUAPRO_LIVE_ENABLED is false; refusing live order in {context}"
        )


@dataclass
class _LoopLimiterState:
    sem_limit: int
    sem: asyncio.Semaphore
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    next_slot: float = 0.0


class AsyncRateLimiter:
    """Async Semaphore + token-bucket pacing limiter shared by broker clients."""

    def __init__(self, max_concurrent_cap: int = 5) -> None:
        self._max_concurrent_cap = max(1, int(max_concurrent_cap))
        self._states: dict[asyncio.AbstractEventLoop, _LoopLimiterState] = {}
        self.metrics: dict[str, int] = {"rate_limit_waits": 0}

    def _get_state(self, max_concurrent: int) -> _LoopLimiterState:
        loop = asyncio.get_running_loop()
        for dead in [lp for lp in self._states if lp.is_closed()]:
            self._states.pop(dead, None)
        capped = max(1, min(int(max_concurrent), self._max_concurrent_cap))
        state = self._states.get(loop)
        if state is None or state.sem_limit != capped:
            state = _LoopLimiterState(sem_limit=capped, sem=asyncio.Semaphore(capped))
            self._states[loop] = state
        return state

    @asynccontextmanager
    async def slot(self, max_rps: float, max_concurrent: int) -> AsyncIterator[None]:
        state = self._get_state(max_concurrent)
        interval = 1.0 / max(0.5, float(max_rps))
        async with state.lock:
            now = time.monotonic()
            if state.next_slot <= now:
                state.next_slot = now + interval
                wait_s = 0.0
            else:
                wait_s = state.next_slot - now
                state.next_slot += interval
        if wait_s > 0:
            self.metrics["rate_limit_waits"] += 1
            await asyncio.sleep(wait_s)
        await state.sem.acquire()
        try:
            yield
        finally:
            state.sem.release()


class _RetrySignal(Exception):
    """Internal control exception used to request the next retry attempt."""


class BaseBroker:
    """Common async broker foundation providing HTTP pooling, rate limiting, retries, and response parsing."""

    _http_holder: ClassVar[AsyncClientHolder] = AsyncClientHolder(
        max_connections=50, max_keepalive=20, timeout=15.0
    )
    _rate_limiter: ClassVar[AsyncRateLimiter] = AsyncRateLimiter(max_concurrent_cap=5)
    retry_statuses: ClassVar[tuple[int, ...]] = (429, 500, 502, 503, 504)
    api_error_cls: ClassVar[type[Exception]] = RuntimeError

    @classmethod
    def get_http_client(cls) -> httpx.AsyncClient:
        """Return lazily created module/class shared httpx.AsyncClient."""
        return cls._http_holder.get()

    @classmethod
    async def aclose_http_client(cls) -> None:
        """Close all per-loop AsyncClient instances held by this broker."""
        await cls._http_holder.aclose_all()

    @staticmethod
    def parse_json_response(resp: httpx.Response) -> Any:
        """Decode JSON safely, falling back cleanly to raw text on non-JSON bodies."""
        try:
            return resp.json()
        except Exception:
            text = getattr(resp, "text", "")
            return {"raw": text, "message": text}

    async def _request_with_retry(
        self,
        *,
        endpoint: str,
        client_factory: Callable[[], httpx.AsyncClient],
        invoker: Callable[[httpx.AsyncClient], Awaitable[httpx.Response]],
        response_handler: Callable[[httpx.Response, Any], Awaitable[Any] | Any],
        max_rps: float,
        max_concurrent: int,
        attempts: int = 3,
        transport_backoff: float = 0.4,
        status_backoff: float = 0.5,
        error_prefix: str = "Broker",
    ) -> Any:
        """Execute an async HTTP call inside the broker rate limiter with exponential backoff."""
        total_attempts = max(1, int(attempts))
        last_err: Optional[Exception] = None
        for attempt in range(total_attempts):
            try:
                async with type(self)._rate_limiter.slot(max_rps, max_concurrent):
                    client = client_factory()
                    resp = await invoker(client)
            except Exception as exc:
                last_err = exc
                if attempt + 1 < total_attempts:
                    await asyncio.sleep(transport_backoff * (2 ** attempt))
                    continue
                raise self.api_error_cls(f"{error_prefix} request failed ({endpoint}): {exc}") from exc

            parsed = self.parse_json_response(resp)
            try:
                res = response_handler(resp, parsed)
                if asyncio.iscoroutine(res):
                    res = await res
                return res
            except _RetrySignal:
                if attempt + 1 < total_attempts:
                    await asyncio.sleep(status_backoff * (2 ** attempt))
                    continue
                msg = parsed.get("errorMessage") or parsed.get("message") if isinstance(parsed, dict) else str(parsed)
                raise self.api_error_cls(f"{error_prefix} API error {resp.status_code} ({endpoint}): {msg}")

        raise self.api_error_cls(f"{error_prefix} request exhausted retries ({endpoint}): {last_err}")
