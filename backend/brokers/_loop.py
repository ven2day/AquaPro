"""Shared loop-aware async/sync bridge for AquaPro broker clients."""

from __future__ import annotations

import asyncio
import importlib.util
import inspect
import threading
from typing import Any, Optional

import httpx

_BG_LOCK = threading.Lock()
_BG_LOOP: Optional[asyncio.AbstractEventLoop] = None
_BG_THREAD: Optional[threading.Thread] = None

HAS_H2 = importlib.util.find_spec("h2") is not None


async def maybe_await(val: Any) -> Any:
    """Await `val` if awaitable, otherwise pass through (supports sync mocks)."""
    if inspect.isawaitable(val):
        return await val
    return val


def get_bg_loop() -> asyncio.AbstractEventLoop:
    """Return the singleton background daemon asyncio loop for sync worker callers."""
    global _BG_LOOP, _BG_THREAD
    if _BG_LOOP is not None and not _BG_LOOP.is_closed():
        return _BG_LOOP
    with _BG_LOCK:
        if _BG_LOOP is None or _BG_LOOP.is_closed():
            loop = asyncio.new_event_loop()
            ready = threading.Event()

            def _runner() -> None:
                asyncio.set_event_loop(loop)
                ready.set()
                loop.run_forever()

            t = threading.Thread(target=_runner, name="broker-async-loop", daemon=True)
            t.start()
            ready.wait(timeout=5.0)
            _BG_LOOP = loop
            _BG_THREAD = t
        return _BG_LOOP


def run_sync(val: Any) -> Any:
    """Execute a coroutine/awaitable on the background broker loop from sync code."""
    if not inspect.isawaitable(val):
        return val
    loop = get_bg_loop()
    return asyncio.run_coroutine_threadsafe(val, loop).result()  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error


class AsyncClientHolder:
    """Lazy per-loop holder for a shared httpx.AsyncClient with HTTP/2 + pooling."""

    def __init__(self, *, max_connections: int = 50, max_keepalive: int = 20, timeout: float = 15.0) -> None:
        self._lock = threading.Lock()
        self._max_connections = max_connections
        self._max_keepalive = max_keepalive
        self._timeout = timeout
        self._clients: dict[asyncio.AbstractEventLoop, httpx.AsyncClient] = {}

    def get(self) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        with self._lock:
            stale = [lp for lp in self._clients if lp.is_closed()]
            for lp in stale:
                self._clients.pop(lp, None)
            client = self._clients.get(loop)
            if client is None or client.is_closed:
                client = httpx.AsyncClient(
                    limits=httpx.Limits(
                        max_connections=self._max_connections,
                        max_keepalive_connections=self._max_keepalive,
                    ),
                    http2=HAS_H2,
                    timeout=self._timeout,
                )
                self._clients[loop] = client
            return client

    def set_for_testing(self, client: Optional[httpx.AsyncClient]) -> None:
        """Replace or clear the current loop's AsyncClient (test helper)."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = get_bg_loop()
        with self._lock:
            if client is None:
                self._clients.pop(loop, None)
            else:
                self._clients[loop] = client

    async def aclose_all(self) -> None:
        with self._lock:
            items = list(self._clients.items())
            self._clients.clear()
        cur_loop: Optional[asyncio.AbstractEventLoop] = None
        try:
            cur_loop = asyncio.get_running_loop()
        except RuntimeError:
            cur_loop = None

        for lp, client in items:
            if client.is_closed or lp.is_closed():
                continue
            try:
                if lp is cur_loop:
                    await client.aclose()
                elif lp.is_running():
                    asyncio.run_coroutine_threadsafe(client.aclose(), lp).result(timeout=5.0)
            except Exception:
                pass
