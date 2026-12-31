"""FastAPI application for the Indian Market Trading Agent."""

import asyncio
import logging
import os
import re
import sys
import time
import uuid

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv
if not os.getenv("PYTEST_CURRENT_TEST"):
    load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"), override=True)

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse, ORJSONResponse
from contextlib import asynccontextmanager
from backend.db import ensure_db, get_db
from backend.auth import AuthMiddleware, allowed_origins
from backend.routers import admin as admin_router, market_data, analysis, watchlist, strategies, performance, recommender, settings as settings_router, news as news_router, simulation as simulation_router, insights as insights_router, fii_dii as fii_dii_router, calendar as calendar_router, concentration as concentration_router, daily_verdict as daily_verdict_router, decision as decision_router, cview as cview_router, etfs as etfs_router, footprint as footprint_router, quant_playbook as quant_playbook_router, quant_desk as quant_desk_router, signal_performance as signal_performance_router, regime as regime_router, shadow_trades as shadow_trades_router, memory as memory_router, auth as auth_router, equity_portfolio as equity_portfolio_router, positions as positions_router, telegram as telegram_router, aquapro as aquapro_router, dhan as dhan_router, kite as kite_router, auto_scanner as auto_scanner_router, orderblocks as orderblocks_router, universes as universes_router, predictor as predictor_router
from backend.auto_scanner import start_auto_scanner_loop, stop_auto_scanner_loop
from backend.auto_sell import start_auto_sell_loop, stop_auto_sell_loop
from backend.market_cache import start_live_cache_refresher, stop_live_cache_refresher
from backend.settings_manager import load_api_keys_into_env, apply_llm_config_to_default
from tradingagents.utils.ticker import InvalidTickerError


async def _run_staggered_warmup(spacing_seconds: float = 6.0) -> None:
    """Staggered, idempotent startup cache warmer spaced off boot & live-refresh ticks."""
    from backend.cyclical import _OPPORTUNITIES_CACHE, _SECTOR_ROTATION_CACHE, warm_cyclical_caches
    from backend.daily_verdict import _mem_get_verdict, compute_daily_verdict
    from backend.decision_desk import _mem_get as _mem_get_decision, build_decision_board
    from backend.fast_store import fast_get
    from backend import nse_delivery
    from backend.recommender import recommend
    from backend.routers.orderblocks import get_orderblock_terminal
    from backend.scanner import UNIVERSES
    from backend.sector_radar import _RADAR_CACHE, warm_sector_radar_cache
    from backend.sr_scanner import _mem_get_sr_scan, scan_universe_support_resistance
    from backend.symbol_backtest import _UNIVERSE_AUDIT_CACHE, warm_universe_audit_cache
    from backend.universe_store import canonicalize_universe_slug

    await asyncio.sleep(min(2.0, max(0.0, spacing_seconds)))
    unified_slug = canonicalize_universe_slug("unified", base_universes=UNIVERSES, default_key="nifty100")

    # Fast/interactive dashboard endpoints run first; slow full-universe 5Y audit runs last
    tasks = [
        (lambda: False, lambda: __import__("backend.quant_playbook", fromlist=["get_playbook_consensus_snapshot"]).get_playbook_consensus_snapshot()),
        (lambda: bool(_OPPORTUNITIES_CACHE and _SECTOR_ROTATION_CACHE), warm_cyclical_caches),
        (
            lambda: bool(_mem_get_sr_scan(f"sr_scan:v2:{unified_slug}:2y") or fast_get(f"sr_scan:v2:{unified_slug}:2y")),
            lambda: scan_universe_support_resistance(universe="unified", period="2y", force_refresh=False),
        ),
        (
            lambda: nse_delivery._LAST_SYNC_MONO > 0 and (time.monotonic() - nse_delivery._LAST_SYNC_MONO) < 14400.0,
            lambda: nse_delivery.ensure_delivery_cache_warm(min_dates=10),
        ),
        (lambda: bool(_RADAR_CACHE), warm_sector_radar_cache),
        (
            lambda: fast_get(f"recommend:{unified_slug}:2:1d:1") is not None,
            lambda: recommend(universe="unified", min_signals=2, interval="1d", include_forming=True),
        ),
        (
            lambda: bool(_mem_get_verdict("daily_verdict:unified") or fast_get("daily_verdict:unified")),
            lambda: compute_daily_verdict(universe="unified"),
        ),
        (
            lambda: _mem_get_decision("decision_board:v1:unified:50000") is not None,
            lambda: build_decision_board(universe="unified", budget=50000.0, force_refresh=False),
        ),
        (
            lambda: fast_get(f"ob_terminal_base:{unified_slug}:1d:1") is not None,
            lambda: get_orderblock_terminal(
                universe="unified",
                interval="1d",
                sort="SETUP_SCORE",
                side="ALL",
                sector="ALL",
                min_agree=0,
                min_quality=0,
                top_n=20,
                force_refresh=False,
                use_tredye=True,
            ),
        ),
        (
            lambda: fast_get(f"ob_terminal_base:{unified_slug}:15m:1") is not None,
            lambda: get_orderblock_terminal(
                universe="unified",
                interval="15m",
                sort="SETUP_SCORE",
                side="ALL",
                sector="ALL",
                min_agree=0,
                min_quality=0,
                top_n=20,
                force_refresh=False,
                use_tredye=True,
            ),
        ),
        (lambda: bool(_UNIVERSE_AUDIT_CACHE), warm_universe_audit_cache),
    ]

    for idx, (is_warm, fn) in enumerate(tasks):
        if idx > 0 and spacing_seconds > 0:
            await asyncio.sleep(spacing_seconds)
        try:
            if is_warm():
                continue
            await asyncio.to_thread(fn)
        except asyncio.CancelledError:
            raise
        except Exception:
            pass


_logger = logging.getLogger("aquapro.api")


def check_nse_holiday_calendar(today: object = None) -> None:
    """Validate NSE_HOLIDAYS coverage at startup: warn <90d, refuse boot <14d."""
    from datetime import date, datetime
    from tradingagents.utils.market_calendar import IST, NSE_HOLIDAYS

    ref_day = today if isinstance(today, date) else datetime.now(IST).date()
    if not NSE_HOLIDAYS:
        raise RuntimeError("NSE_HOLIDAYS is empty; refusing to start without a market calendar.")
    max_holiday = max(NSE_HOLIDAYS)
    days_remaining = (max_holiday - ref_day).days
    if days_remaining < 14:
        msg = (
            f"NSE_HOLIDAYS last date ({max_holiday}) is only {days_remaining}d ahead "
            "(minimum 14d required). Extend tradingagents/utils/market_calendar.py before booting."
        )
        _logger.error(msg)
        raise RuntimeError(msg)
    if days_remaining < 90:
        _logger.warning(
            "NSE_HOLIDAYS coverage ends on %s (%d days remaining < 90d threshold); update calendar soon.",
            max_holiday,
            days_remaining,
        )


@asynccontextmanager
async def lifespan(app: FastAPI):
    from backend.auth import validate_startup_auth

    validate_startup_auth()
    check_nse_holiday_calendar()
    ensure_db()
    from aquapro.risk_state import rollover_risk_states

    rollover_risk_states()
    from aquapro.trading_floor import FloorAccount

    FloorAccount.ensure_defaults()
    # Load API keys from DB (UI takes priority over .env)
    load_api_keys_into_env()
    # Apply saved LLM config to DEFAULT_CONFIG
    apply_llm_config_to_default()
    # Auto-authenticate DhanHQ v2 if totp_pin credentials are configured
    from backend.brokers.dhan_auth import ensure_dhan_token_on_startup
    try:
        await asyncio.wait_for(asyncio.to_thread(ensure_dhan_token_on_startup), timeout=8.0)
    except Exception as exc:
        _logger.warning("Startup Dhan token check skipped/timed out: %s", exc)
    from backend.forward_tester import start_forward_tester_loop, stop_forward_tester_loop
    from backend.notifications.telegram_bot import start_telegram_bot_loop, stop_telegram_bot_loop

    start_live_cache_refresher()
    start_auto_scanner_loop()
    start_auto_sell_loop()
    start_forward_tester_loop()
    start_telegram_bot_loop()
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        try:
            from backend.footprint import get_footprint_recorder

            get_footprint_recorder().start()
        except Exception as exc:
            _logger.warning("Footprint recorder startup skipped: %s", exc)
    warmup_task: asyncio.Task | None = None
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        warmup_task = asyncio.create_task(_run_staggered_warmup(spacing_seconds=2.0))
    try:
        yield
    finally:
        if warmup_task is not None and not warmup_task.done():
            warmup_task.cancel()
            try:
                await warmup_task
            except asyncio.CancelledError:
                pass
        stop_telegram_bot_loop()
        stop_forward_tester_loop()
        stop_auto_sell_loop()
        stop_auto_scanner_loop()
        stop_live_cache_refresher()
        try:
            from backend.footprint import get_footprint_recorder

            get_footprint_recorder().stop()
        except Exception:
            pass
        try:
            from backend.brokers.dhan_live_feed import get_dhan_live_feed_hub

            get_dhan_live_feed_hub().stop()
        except Exception:
            pass
        try:
            from backend.brokers.dhan import close_dhan_http_client
            from backend.brokers.kite import close_kite_http_client

            await close_dhan_http_client()
            await close_kite_http_client()
        except Exception:
            pass


app = FastAPI(
    title="AquaPro Trading Suite",
    description="Unified Multi-Agent AI Trading, 20+ Technicals, 8-Layer Protection & Trading Floor for NSE/BSE",
    version="1.0.0",
    default_response_class=ORJSONResponse,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins(),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-CSRF-Token"],
)

# This middleware covers every /api HTTP route and every /api WebSocket route.
# WebSocket failures are sent as a close frame before endpoint code can accept
# the connection, so analysis/backtest/scanner streams cannot bypass auth.
app.add_middleware(AuthMiddleware)
app.add_middleware(GZipMiddleware, minimum_size=1024)

_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"SAMEORIGIN"),
    (b"referrer-policy", b"strict-origin-when-cross-origin"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
)


class ObservabilityAndSecurityHeadersMiddleware:
    """Attach X-Request-ID, X-Process-Time-Ms, and OWASP security headers to HTTP responses."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        req_id = None
        for k, v in scope.get("headers") or ():
            if k.lower() == b"x-request-id":
                candidate = v.decode("latin1").strip()
                if _SAFE_REQUEST_ID_RE.match(candidate):
                    req_id = candidate
                break
        if not req_id:
            req_id = uuid.uuid4().hex[:12]

        start = time.perf_counter()

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                elapsed_ms = (time.perf_counter() - start) * 1000.0
                headers = list(message.get("headers") or [])
                existing_keys = {k.lower() for k, _ in headers}
                if b"x-request-id" not in existing_keys:
                    headers.append((b"x-request-id", req_id.encode("ascii")))
                headers.append((b"x-process-time-ms", f"{elapsed_ms:.2f}".encode("ascii")))
                for hk, hv in _SECURITY_HEADERS:
                    if hk not in existing_keys:
                        headers.append((hk, hv))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)


app.add_middleware(ObservabilityAndSecurityHeadersMiddleware)


@app.exception_handler(InvalidTickerError)
async def invalid_ticker(request: Request, exc: InvalidTickerError):
    # normalize_ticker is the single gate for user-supplied symbols; a bad one
    # is the caller's mistake, not a server error.
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(Exception)
async def unhandled_exception(request: Request, exc: Exception):
    req_id = request.headers.get("x-request-id", "-")
    _logger.exception("Unhandled API error path=%s request_id=%s", request.url.path, req_id)
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


app.include_router(auth_router.router)
app.include_router(admin_router.router)
app.include_router(market_data.router)
app.include_router(analysis.router)
app.include_router(watchlist.router)
app.include_router(strategies.router)
app.include_router(performance.router)
app.include_router(recommender.router)
app.include_router(settings_router.router)
app.include_router(news_router.router)
app.include_router(simulation_router.router)
app.include_router(insights_router.router)
app.include_router(fii_dii_router.router)
app.include_router(calendar_router.router)
app.include_router(concentration_router.router)
app.include_router(daily_verdict_router.router)
app.include_router(decision_router.router)
app.include_router(cview_router.router)
app.include_router(etfs_router.router)
app.include_router(footprint_router.router)
app.include_router(quant_playbook_router.router)
app.include_router(quant_desk_router.router)
app.include_router(signal_performance_router.router)
app.include_router(signal_performance_router.legacy_redirect_router)
app.include_router(regime_router.router)
app.include_router(shadow_trades_router.router)
app.include_router(memory_router.router)
app.include_router(equity_portfolio_router.router)
app.include_router(positions_router.router)
app.include_router(telegram_router.router)
app.include_router(aquapro_router.router)
app.include_router(dhan_router.router)
app.include_router(kite_router.router)
app.include_router(auto_scanner_router.router)
app.include_router(auto_scanner_router.legacy_redirect_router)
app.include_router(orderblocks_router.router)
app.include_router(universes_router.router)
app.include_router(predictor_router.router)


def _collect_deep_health() -> dict:
    from backend.market_cache import cache_stats
    from backend.brokers.dhan import dhan_ready

    db_status: dict = {"ok": False}
    try:
        with get_db() as conn:
            conn.execute("SELECT 1").fetchone()
            mode_row = conn.execute("PRAGMA journal_mode").fetchone()
            db_status = {"ok": True, "journal_mode": mode_row[0] if mode_row else "unknown"}
    except Exception:
        db_status = {"ok": False}

    return {
        "status": "ok" if db_status["ok"] else "degraded",
        "service": "aquapro",
        "database": db_status,
        "cache": cache_stats(),
        "dhan_configured": bool(dhan_ready()),
    }


@app.get("/api/health")
async def health(deep: bool = False):
    payload: dict = {"status": "ok", "service": "aquapro"}
    if not deep:
        return payload

    try:
        return await asyncio.wait_for(asyncio.to_thread(_collect_deep_health), timeout=5.0)
    except asyncio.TimeoutError:
        return {"status": "degraded", "service": "aquapro", "database": {"ok": False}, "error": "deep health check timed out"}


@app.get("/api/config")
def get_config():
    from tradingagents.default_config import DEFAULT_CONFIG
    safe_keys = [
        "llm_provider", "deep_think_llm", "quick_think_llm",
        "market", "default_exchange", "trading_style",
        "max_debate_rounds", "max_risk_discuss_rounds",
        "dry_run", "order_execution_enabled",
        "max_position_value", "max_loss_per_trade", "max_daily_loss",
        "max_open_positions",
    ]
    return {k: DEFAULT_CONFIG.get(k) for k in safe_keys}
