"""High-speed multi-tier computed cache (L1 RAM + optional Redis L2 + SQLite L3).

Provides sub-millisecond reads for hot trading endpoints (`recommend`, `daily_verdict`,
`regime`, `scanner`, `market-status`) while automatically supporting Redis if running
(`AQUAPRO_REDIS_URL` / `REDIS_URL` / `localhost:6379`) or zero-config RAM+SQLite on Windows.
"""

from __future__ import annotations

from collections import OrderedDict
import hashlib
import json
import os
import threading
import time
from typing import Any, Optional

_L1_LOCK = threading.Lock()
_L1_STORE: OrderedDict[tuple[str, str], tuple[float, Any]] = OrderedDict()
_MAX_L1 = 256


def _l1_set_locked(cache_key: tuple[str, str], exp: float, val: Any, now_wall: float) -> None:
    if cache_key in _L1_STORE:
        _L1_STORE[cache_key] = (exp, val)
        _L1_STORE.move_to_end(cache_key)
        return
    if len(_L1_STORE) >= _MAX_L1:
        expired = [k for k, v in _L1_STORE.items() if v[0] <= now_wall]
        for k in expired:
            _L1_STORE.pop(k, None)
        while len(_L1_STORE) >= _MAX_L1:
            _L1_STORE.popitem(last=False)
    _L1_STORE[cache_key] = (exp, val)

_REDIS_CHECKED = False
_REDIS_CLIENT: Any = None
_REDIS_LOCK = threading.Lock()


def _db_scope() -> str:
    try:
        from backend.db import get_db_path

        p = os.path.abspath(get_db_path())
    except Exception:
        p = "default"
    return hashlib.sha1(p.encode("utf-8")).hexdigest()[:10]


def _get_redis() -> Any:
    """Return a connected Redis client if configured/reachable, else None (never blocks)."""
    global _REDIS_CHECKED, _REDIS_CLIENT
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return None
    if _REDIS_CHECKED:
        return _REDIS_CLIENT
    with _REDIS_LOCK:
        if _REDIS_CHECKED:
            return _REDIS_CLIENT
        _REDIS_CHECKED = True
        url = (os.getenv("AQUAPRO_REDIS_URL") or os.getenv("REDIS_URL") or "").strip()
        try:
            import redis  # type: ignore

            client = (
                redis.Redis.from_url(
                    url,
                    socket_connect_timeout=0.05,
                    socket_timeout=0.1,
                    decode_responses=True,
                )
                if url
                else redis.Redis(
                    host="127.0.0.1",
                    port=6379,
                    db=0,
                    socket_connect_timeout=0.05,
                    socket_timeout=0.1,
                    decode_responses=True,
                )
            )
            client.ping()
            _REDIS_CLIENT = client
        except Exception:
            _REDIS_CLIENT = None
        return _REDIS_CLIENT


def fast_get(key: str) -> Optional[Any]:
    """Read cached value from L1 RAM (<0.1ms) -> Redis L2 -> SQLite L3 (<3ms)."""
    scope = _db_scope()
    now_wall = time.time()

    with _L1_LOCK:
        hit = _L1_STORE.get((scope, key))
        if hit and hit[0] > now_wall:
            _L1_STORE.move_to_end((scope, key))
            return hit[1]
        elif hit:
            _L1_STORE.pop((scope, key), None)

    r = _get_redis()
    if r is not None:
        try:
            raw = r.get(f"aquapro:{scope}:{key}")
            if raw:
                val = json.loads(raw)
                with _L1_LOCK:
                    _l1_set_locked((scope, key), now_wall + 60.0, val, now_wall)
                return val
        except Exception:
            pass

    try:
        from backend.db import ensure_db, get_db

        ensure_db()
        with get_db() as conn:
            row = conn.execute(
                "SELECT value_json, expires_at FROM fast_kv_cache WHERE cache_key = ?",
                (key,),
            ).fetchone()
        if row and float(row["expires_at"]) > now_wall:
            val = json.loads(row["value_json"])
            with _L1_LOCK:
                _l1_set_locked((scope, key), float(row["expires_at"]), val, now_wall)
            return val
    except Exception:
        pass
    return None


def fast_set(key: str, value: Any, ttl_seconds: int = 300) -> None:
    """Write JSON-safe computed payload to L1 RAM, optional Redis, and SQLite L3."""
    ttl = max(5, int(ttl_seconds))
    now_wall = time.time()
    exp = now_wall + ttl
    scope = _db_scope()

    payload_json = json.dumps(value, allow_nan=False, default=str)
    clean_val = json.loads(payload_json)

    with _L1_LOCK:
        _l1_set_locked((scope, key), exp, clean_val, now_wall)

    r = _get_redis()
    if r is not None:
        try:
            r.setex(f"aquapro:{scope}:{key}", ttl, payload_json)
        except Exception:
            pass

    try:
        from backend.db import ensure_db, get_db

        ensure_db()
        with get_db() as conn:
            conn.execute(
                """INSERT INTO fast_kv_cache (cache_key, value_json, expires_at, updated_at)
                   VALUES (?, ?, ?, datetime('now'))
                   ON CONFLICT(cache_key) DO UPDATE SET
                       value_json = excluded.value_json,
                       expires_at = excluded.expires_at,
                       updated_at = datetime('now')""",
                (key, payload_json, exp),
            )
    except Exception:
        pass


def fast_invalidate(prefix: str = "") -> None:
    """Invalidate matching keys across L1, Redis, and SQLite."""
    scope = _db_scope()
    with _L1_LOCK:
        if not prefix:
            for k in [k for k in _L1_STORE if k[0] == scope]:
                _L1_STORE.pop(k, None)
        else:
            for k in [k for k in _L1_STORE if k[0] == scope and k[1].startswith(prefix)]:
                _L1_STORE.pop(k, None)

    r = _get_redis()
    if r is not None:
        try:
            pattern = f"aquapro:{scope}:{prefix}*"
            keys = list(r.scan_iter(match=pattern, count=100))
            if keys:
                r.delete(*keys)
        except Exception:
            pass

    try:
        from backend.db import ensure_db, get_db

        ensure_db()
        with get_db() as conn:
            if not prefix:
                conn.execute("DELETE FROM fast_kv_cache")
            else:
                conn.execute("DELETE FROM fast_kv_cache WHERE cache_key LIKE ?", (f"{prefix}%",))
    except Exception:
        pass


def fast_backend_info() -> dict[str, Any]:
    r = _get_redis()
    return {
        "l1_entries": len(_L1_STORE),
        "redis_connected": bool(r is not None),
        "engine": "redis+ram+sqlite" if r is not None else "ram+sqlite",
    }
