"""Application authentication and request-boundary security.

This is a single-user application boundary, not an account/authorization
system. Local browser authentication is opt-in; public deployments always
require an explicitly configured credential. When enabled, a shared secret
establishes one signed session cookie. The secret is read only from the
process environment and is never persisted in SQLite or returned to the
frontend. Browser state changes authenticated by that cookie also require an
allowed Origin and a matching CSRF token.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import sqlite3
import sys
import threading
import time
from collections.abc import Mapping
from http.cookies import SimpleCookie
from typing import Any
from urllib.parse import urlsplit

from starlette.responses import JSONResponse

from backend.db import get_db


PUBLIC_MODES = {"public", "production", "prod"}
SESSION_COOKIE = "trading_agent_session"
CSRF_COOKIE = "trading_agent_csrf"
CSRF_HEADER = "x-csrf-token"
SESSION_TTL_SECONDS = 12 * 60 * 60
SESSION_REVOCATIONS_SETTING = "auth_session_revocations"
_REVOKED_CACHE_TTL_SECONDS = 5.0
_REVOKED_CACHE: tuple[float, frozenset[str]] | None = None
_REVOKED_CACHE_LOCK = threading.Lock()

LOGIN_MAX_FAILURES = 8
LOGIN_WINDOW_SECONDS = 300.0
LOGIN_LOCKOUT_SECONDS = 300.0
_MAX_TRACKED_IPS = 10_000


class LoginRateLimiter:
    """Thread-safe sliding-window failed-login limiter with temporary IP lockout."""

    def __init__(
        self,
        max_failures: int = LOGIN_MAX_FAILURES,
        window_seconds: float = LOGIN_WINDOW_SECONDS,
        lockout_seconds: float = LOGIN_LOCKOUT_SECONDS,
    ) -> None:
        self.max_failures = max_failures
        self.window_seconds = window_seconds
        self.lockout_seconds = lockout_seconds
        self._lock = threading.Lock()
        self._failures: dict[str, list[float]] = {}
        self._locked_until: dict[str, float] = {}

    def _prune_locked(self, now: float) -> None:
        for ip in [k for k, exp in self._locked_until.items() if exp <= now]:
            self._locked_until.pop(ip, None)
        cutoff = now - self.window_seconds
        for ip in list(self._failures.keys()):
            recent = [t for t in self._failures[ip] if t >= cutoff]
            if recent:
                self._failures[ip] = recent
            else:
                self._failures.pop(ip, None)

    def check_blocked(self, key: str) -> int:
        """Return remaining lockout seconds if blocked, else 0."""
        now = time.monotonic()
        with self._lock:
            until = self._locked_until.get(key)
            if until is not None:
                if until > now:
                    return max(1, int(until - now + 0.999))
                self._locked_until.pop(key, None)
            return 0

    def record_failure(self, key: str) -> int:
        """Record a failed attempt; return lockout seconds if now locked, else 0."""
        now = time.monotonic()
        with self._lock:
            if len(self._failures) >= _MAX_TRACKED_IPS:
                self._prune_locked(now)
            if len(self._failures) >= _MAX_TRACKED_IPS:
                oldest = next(iter(self._failures))
                self._failures.pop(oldest, None)
            cutoff = now - self.window_seconds
            hits = [t for t in self._failures.get(key, []) if t >= cutoff]
            hits.append(now)
            self._failures[key] = hits
            if len(hits) >= self.max_failures:
                self._locked_until[key] = now + self.lockout_seconds
                self._failures.pop(key, None)
                return max(1, int(self.lockout_seconds))
            return 0

    def record_success(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)
            self._locked_until.pop(key, None)

    def reset(self) -> None:
        with self._lock:
            self._failures.clear()
            self._locked_until.clear()


_LOGIN_LIMITER = LoginRateLimiter()


def login_client_key(peer_host: str | None, x_forwarded_for: str | None) -> str:
    """Extract client IP safely; only trust X-Forwarded-For from local reverse proxy."""
    peer = (peer_host or "").strip() or "unknown"
    if x_forwarded_for and peer in {"127.0.0.1", "::1", "localhost"}:
        hops = [h.strip() for h in x_forwarded_for.split(",") if h.strip()]
        for hop in reversed(hops):
            if hop not in {"127.0.0.1", "::1", "localhost"}:
                return hop[:64]
        if hops:
            return hops[-1][:64]
    return peer[:64]


def check_login_blocked(client_key: str) -> int:
    return _LOGIN_LIMITER.check_blocked(client_key)


def record_login_failure(client_key: str) -> int:
    return _LOGIN_LIMITER.record_failure(client_key)


def record_login_success(client_key: str) -> None:
    _LOGIN_LIMITER.record_success(client_key)


def reset_login_rate_limits() -> None:
    _LOGIN_LIMITER.reset()


def _env_mode() -> str:
    return (os.getenv("TRADINGAGENTS_AUTH_MODE") or os.getenv("TRADINGAGENTS_ENV")
            or os.getenv("APP_ENV") or "local").strip().lower()


def public_mode() -> bool:
    return _env_mode() in PUBLIC_MODES


def auth_required() -> bool:
    """Return whether this deployment has opted into browser authentication."""
    return public_mode() or bool(auth_secret())


def _origin(value: str, require_https: bool = False) -> str:
    parsed = urlsplit(value.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("FRONTEND_URL must be an absolute HTTP(S) URL")
    if require_https and parsed.scheme != "https":
        raise ValueError("FRONTEND_URL must use HTTPS in public or production mode")
    return f"{parsed.scheme}://{parsed.netloc}"


def frontend_url() -> str:
    """Return the configured public frontend origin.

    Local development has a localhost fallback. Public/production mode fails
    closed if an explicit URL is not configured, preventing redirects and
    notification links from being derived from an incoming Host header.
    """
    configured = (os.getenv("FRONTEND_URL") or os.getenv("TRADINGAGENTS_FRONTEND_URL") or "").strip()
    if not configured:
        if _env_mode() in PUBLIC_MODES:
            raise RuntimeError("FRONTEND_URL is required in public or production mode")
        configured = "http://localhost:3000"
    return _origin(configured, require_https=_env_mode() in PUBLIC_MODES)


def frontend_page_url() -> str:
    """Return the portfolio frontend URL used by redirects and Telegram."""
    configured = (os.getenv("FRONTEND_URL") or os.getenv("TRADINGAGENTS_FRONTEND_URL") or "").strip()
    if not configured:
        return f"{frontend_url()}/equity-portfolio-analysis"
    parsed = urlsplit(configured)
    _origin(configured, require_https=public_mode())  # validate before preserving an optional page path
    if parsed.path and parsed.path != "/":
        return configured.rstrip("/")
    return f"{frontend_url()}/equity-portfolio-analysis"


def allowed_origins() -> list[str]:
    """Return explicit CORS/CSRF origins; no wildcard or private-network regex."""
    configured = (os.getenv("FRONTEND_URL") or os.getenv("TRADINGAGENTS_FRONTEND_URL") or "").strip()
    try:
        values = [frontend_url()]
    except (RuntimeError, ValueError):
        # Keep module/app import usable for diagnostics and tests. Requests in
        # this invalid public configuration fail closed at auth/redirect use.
        values = []
    if not configured and not public_mode():
        # Preserve the documented local two-process workflow for the default
        # port, the start.sh override, and loopback aliases. Public mode never
        # receives these convenience origins.
        for host in ("localhost", "127.0.0.1", "[::1]"):
            for port in (3000, 3001):
                origin = f"http://{host}:{port}"
                if origin not in values:
                    values.append(origin)
    extra = os.getenv("CORS_ORIGINS", "")
    for item in extra.split(","):
        if item.strip():
            try:
                origin = _origin(item)
            except ValueError:
                # Ignore malformed optional entries rather than making app
                # import fail; the configured primary frontend still governs.
                continue
            if origin not in values:
                values.append(origin)
    return values


def auth_secret() -> str:
    configured = (os.getenv("TRADINGAGENTS_AUTH_PASSWORD") or os.getenv("TRADINGAGENTS_AUTH_SECRET") or "").strip()
    if configured:
        return configured
    if _env_mode() in PUBLIC_MODES:
        # Public mode deliberately has no implicit credential. Login fails
        # closed until an operator configures a username/password pair.
        return ""
    # Local mode is intentionally localhost-CORS-only and still requires an
    # operator-provided secret at the login boundary. Do not ship a known
    # source-visible fallback, even for a local installation.
    return (os.getenv("TRADINGAGENTS_LOCAL_AUTH_SECRET") or "").strip()


def cookie_secure() -> bool:
    try:
        # Local development commonly runs the backend over HTTP even when the
        # eventual public frontend URL is HTTPS. Public mode is always secure;
        # local mode remains usable with TestClient and localhost HTTP.
        return public_mode()
    except (RuntimeError, ValueError):
        return _env_mode() in PUBLIC_MODES


def _b64(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _unb64(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def make_session() -> str:
    secret = auth_secret()
    if not secret:
        raise RuntimeError("Authentication credentials are not configured")
    issued = str(int(time.time()))
    nonce = secrets.token_urlsafe(24)
    payload = f"{issued}.{nonce}".encode("ascii")
    signature = hmac.new(secret.encode(), payload, hashlib.sha256).digest()
    return f"{_b64(payload)}.{_b64(signature)}"


def _session_payload(value: str | None) -> tuple[int, str] | None:
    if not value:
        return None
    try:
        encoded_payload, _encoded_signature = value.split(".", 1)
        issued_text, nonce = _unb64(encoded_payload).decode("ascii").split(".", 1)
        issued = int(issued_text)
        return issued, nonce
    except (ValueError, TypeError, OverflowError, UnicodeDecodeError):
        return None


def _active_revocations(entries: object, now: float) -> list[dict]:
    if not isinstance(entries, list):
        return []
    active = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        try:
            if float(entry.get("expires_at", 0)) > now and isinstance(entry.get("nonce"), str):
                active.append(entry)
        except (TypeError, ValueError):
            continue
    return active


def _cached_session_revoked(nonce: str) -> bool | None:
    mono = time.monotonic()
    with _REVOKED_CACHE_LOCK:
        cached = _REVOKED_CACHE
        if cached is not None and 0.0 <= (mono - cached[0]) < _REVOKED_CACHE_TTL_SECONDS:
            return nonce in cached[1]
    return None


def _session_revoked(nonce: str) -> bool:
    global _REVOKED_CACHE
    cached_hit = _cached_session_revoked(nonce)
    if cached_hit is not None:
        return cached_hit
    mono = time.monotonic()
    now = time.time()
    try:
        with get_db() as conn:
            row = conn.execute(
                "SELECT value FROM settings WHERE key = ?", (SESSION_REVOCATIONS_SETTING,)
            ).fetchone()
            entries = json.loads(row["value"] if row else "[]")
            active = _active_revocations(entries, now)
            if active != entries:
                if active:
                    conn.execute(
                        "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                        (SESSION_REVOCATIONS_SETTING, json.dumps(active)),
                    )
                else:
                    conn.execute("DELETE FROM settings WHERE key = ?", (SESSION_REVOCATIONS_SETTING,))
            revoked_set = frozenset(entry["nonce"] for entry in active)
            with _REVOKED_CACHE_LOCK:
                _REVOKED_CACHE = (mono, revoked_set)
            return nonce in revoked_set
    except (TypeError, ValueError, json.JSONDecodeError, sqlite3.Error):
        # A malformed optional revocation record must not make every session
        # unusable; the HMAC and TTL checks remain authoritative.
        return False


def revoke_session(value: str | None) -> None:
    global _REVOKED_CACHE
    payload = _session_payload(value)
    if not payload:
        return
    issued, nonce = payload
    expires_at = issued + SESSION_TTL_SECONDS
    now = time.time()
    with get_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT value FROM settings WHERE key = ?", (SESSION_REVOCATIONS_SETTING,)
        ).fetchone()
        try:
            entries = json.loads(row["value"] if row else "[]")
        except (TypeError, ValueError, json.JSONDecodeError):
            entries = []
        active = _active_revocations(entries, now)
        if not any(entry.get("nonce") == nonce for entry in active):
            active.append({"nonce": nonce, "expires_at": expires_at})
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
            (SESSION_REVOCATIONS_SETTING, json.dumps(active)),
        )
    with _REVOKED_CACHE_LOCK:
        _REVOKED_CACHE = None


def _parse_valid_session_nonce(value: str | None) -> str | None:
    secret = auth_secret()
    if not value or not secret:
        return None
    try:
        encoded_payload, encoded_signature = value.split(".", 1)
        payload = _unb64(encoded_payload)
        expected = hmac.new(secret.encode(), payload, hashlib.sha256).digest()
        if not hmac.compare_digest(_unb64(encoded_signature), expected):
            return None
        issued_text, nonce = payload.decode("ascii").split(".", 1)
        issued = int(issued_text)
        if not nonce or not (0 <= time.time() - issued <= SESSION_TTL_SECONDS):
            return None
        return nonce
    except (ValueError, TypeError, OverflowError, UnicodeDecodeError):
        return None


def valid_session(value: str | None) -> bool:
    nonce = _parse_valid_session_nonce(value)
    if nonce is None:
        return False
    return not _session_revoked(nonce)


async def valid_session_async(value: str | None) -> bool:
    """Validate session without blocking the event loop on SQLite revocation lookups."""
    nonce = _parse_valid_session_nonce(value)
    if nonce is None:
        return False
    cached_hit = _cached_session_revoked(nonce)
    if cached_hit is not None:
        return not cached_hit
    return not await asyncio.to_thread(_session_revoked, nonce)


def secret_matches(value: str | None) -> bool:
    if value is None or not auth_secret():
        return False
    return hmac.compare_digest(value.encode(), auth_secret().encode())


def _headers(scope: Mapping[str, Any]) -> dict[str, str]:
    return {
        key.decode("latin1").lower(): value.decode("latin1")
        for key, value in scope.get("headers", [])
    }


def cookies(scope: Mapping[str, Any]) -> dict[str, str]:
    parsed = SimpleCookie()
    parsed.load(_headers(scope).get("cookie", ""))
    return {key: morsel.value for key, morsel in parsed.items()}


def authenticate_scope(scope: Mapping[str, Any]) -> tuple[bool, bool]:
    """Return ``(authenticated, uses_cookie)`` without disclosing why failed."""
    session = cookies(scope).get(SESSION_COOKIE)
    return valid_session(session), True


async def authenticate_scope_async(scope: Mapping[str, Any]) -> tuple[bool, bool]:
    """Async variant of ``authenticate_scope`` for ASGI middleware."""
    session = cookies(scope).get(SESSION_COOKIE)
    return await valid_session_async(session), True


def _is_allowed_origin(value: str | None) -> bool:
    return bool(value and value in allowed_origins())


def csrf_valid(scope: Mapping[str, Any]) -> bool:
    """Validate Origin and double-submit token for cookie-authenticated writes."""
    headers = _headers(scope)
    origin = headers.get("origin")
    token = headers.get(CSRF_HEADER)
    cookie_token = cookies(scope).get(CSRF_COOKIE)
    # Browsers send Origin for JSON state changes. The local no-Origin case is
    # retained for same-origin command-line/test clients; an explicit foreign
    # Origin is never accepted. Public deployments always require Origin.
    origin_ok = _is_allowed_origin(origin) or (origin is None and _env_mode() not in PUBLIC_MODES)
    return origin_ok and bool(token and cookie_token) and hmac.compare_digest(token or "", cookie_token or "")


def _is_public_http(scope: dict) -> bool:
    return scope.get("method") == "OPTIONS" or (
        scope.get("path") == "/api/health" and scope.get("method") == "GET"
    ) or (
        scope.get("path") == "/api/auth/login" and scope.get("method") == "POST"
    ) or (
        scope.get("path") == "/api/auth/status" and scope.get("method") == "GET"
    )


def _is_api(scope: dict) -> bool:
    return scope.get("path", "").startswith("/api/")


LOCAL_HOSTNAMES = {"localhost", "127.0.0.1", "::1"}
_AUTH_LOGGER = logging.getLogger("aquapro.auth")


def has_configured_auth_secret() -> bool:
    """Return True if any server auth credential/secret env var is non-empty."""
    return bool(
        (os.getenv("TRADINGAGENTS_AUTH_PASSWORD") or "").strip()
        or (os.getenv("TRADINGAGENTS_AUTH_SECRET") or "").strip()
        or (os.getenv("TRADINGAGENTS_LOCAL_AUTH_SECRET") or "").strip()
    )


def resolve_bind_host() -> str:
    """Determine uvicorn/server bind host from uvicorn/CLI args or HOST/UVICORN_HOST env."""
    env_host = (os.getenv("HOST") or os.getenv("UVICORN_HOST") or "").strip()
    if env_host:
        return env_host
    argv = list(sys.argv or ())
    for i, arg in enumerate(argv):
        if arg == "--host" and i + 1 < len(argv) and argv[i + 1].strip():
            return argv[i + 1].strip()
        if arg.startswith("--host="):
            val = arg.split("=", 1)[1].strip()
            if val:
                return val
    return "127.0.0.1"


def validate_startup_auth(bind_host: str | None = None) -> str:
    """Log bind host, warn on open loopback, and fail closed for non-loopback binds without auth secret."""
    host = (bind_host if bind_host is not None else resolve_bind_host()).strip().lower() or "127.0.0.1"
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    has_secret = has_configured_auth_secret()
    _AUTH_LOGGER.info("AquaPro server startup bind_host=%s auth_configured=%s", host, has_secret)

    if host not in LOCAL_HOSTNAMES and not has_secret:
        msg = (
            f"REFUSING TO START: bind host '{host}' is non-loopback and no auth secret is configured. "
            "Set TRADINGAGENTS_LOCAL_AUTH_SECRET, TRADINGAGENTS_AUTH_SECRET, or TRADINGAGENTS_AUTH_PASSWORD."
        )
        _AUTH_LOGGER.error(msg)
        raise SystemExit(1)

    if not has_secret:
        _AUTH_LOGGER.warning(
            "Auth is OPEN on loopback. Set `TRADINGAGENTS_LOCAL_AUTH_SECRET` to enable password auth."
        )
    return host


def allowed_local_hosts() -> set[str]:
    """Host names that open (no-login) mode answers to: loopback plus extras."""
    extra = os.getenv("TRADINGAGENTS_ALLOWED_HOSTS", "")
    return LOCAL_HOSTNAMES | {item.strip().lower() for item in extra.split(",") if item.strip()}


def _request_hostname(scope: dict) -> str | None:
    host = _headers(scope).get("host", "").strip()
    if not host:
        return None
    try:
        return urlsplit(f"//{host}").hostname
    except ValueError:
        return None


def _local_host_allowed(scope: dict) -> bool:
    hostname = _request_hostname(scope)
    return bool(hostname and (hostname in allowed_local_hosts() or hostname.endswith(".localhost")))


def _same_origin(scope: dict, origin: str) -> bool:
    try:
        return urlsplit(origin).netloc.lower() == _headers(scope).get("host", "").strip().lower()
    except ValueError:
        return False


async def _deny(scope, receive, send, status_code: int, message: str) -> None:
    if scope["type"] == "websocket":
        await send({"type": "websocket.close", "code": 4403, "reason": message})
    else:
        await JSONResponse({"detail": message}, status_code=status_code)(scope, receive, send)


class AuthMiddleware:
    """Authenticate all API HTTP/WebSocket traffic at one central boundary."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in {"http", "websocket"} or not _is_api(scope):
            await self.app(scope, receive, send)
            return

        # Local installations are open by default. Setting any local auth
        # secret opts into the full session, CSRF, and origin boundary; public
        # mode always requires it and remains fail-closed when misconfigured.
        if not auth_required():
            # With no login, only this machine's own pages may use the API: a
            # foreign Host header means DNS rebinding, and a foreign Origin
            # means some other website is calling in from the user's browser.
            if not _local_host_allowed(scope):
                await _deny(scope, receive, send, 400, "Invalid host header")
                return
            origin = _headers(scope).get("origin")
            if origin is not None and not (_is_allowed_origin(origin) or _same_origin(scope, origin)):
                await _deny(scope, receive, send, 403, "Origin not allowed")
                return
            await self.app(scope, receive, send)
            return

        if scope["type"] == "http" and _is_public_http(scope):
            await self.app(scope, receive, send)
            return

        authenticated, uses_cookie = await authenticate_scope_async(scope)
        if not authenticated:
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 4401, "reason": "authentication required"})
            else:
                await JSONResponse({"detail": "Authentication required"}, status_code=401)(scope, receive, send)
            return

        if scope["type"] == "websocket":
            origin = _headers(scope).get("origin")
            origin_allowed = _is_allowed_origin(origin)
            # A browser WebSocket carries the session cookie automatically, so
            # its Origin must be one of the explicitly trusted frontend
            # origins. Local non-browser tooling may omit Origin; public mode
            # rejects that case rather than accepting an unverifiable cookie.
            if (origin is not None and not origin_allowed) or (origin is None and public_mode()):
                await send({"type": "websocket.close", "code": 4403, "reason": "origin not allowed"})
                return

        if scope["type"] == "http" and scope.get("method") in {"POST", "PUT", "PATCH", "DELETE"}:
            if uses_cookie and not csrf_valid(scope):
                await JSONResponse({"detail": "CSRF validation failed"}, status_code=403)(scope, receive, send)
                return

        await self.app(scope, receive, send)
