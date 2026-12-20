"""Admin diagnostics & cache maintenance endpoints (protected by AuthMiddleware)."""

from __future__ import annotations

from fastapi import APIRouter

from backend.market_cache import list_unavailable, reset_all_unavailable

router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.get("/unavailable-list")
def admin_unavailable_list():
    """Return active 6h unavailable cooldowns, persisted keys, and 5m transient backoffs."""
    return list_unavailable()


@router.post("/reset-unavailable")
def admin_reset_unavailable():
    """Clear all unavailable symbol cooldowns across memory and fast_store (`unavail:*`)."""
    stats = reset_all_unavailable()
    return {"status": "ok", **stats}
