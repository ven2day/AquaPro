"""Shared thread-safe TTL cache & batched OHLCV fetcher for AquaPro.

Eliminates redundant Yahoo Finance network calls across the Scanner,
Recommender, Daily Verdict, Technical Analyzer, and Trading Floor.
"""

from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, time as dtime, timezone
import json
import logging
import math
import os
import threading
import time
from typing import Any, Dict, Iterable, Optional

import numpy as np
import orjson
import pandas as pd
import yfinance as yf

# Fail closed: backend must not run with an always-open calendar fallback.
from tradingagents.utils.market_calendar import (
    IST,
    is_market_open as is_nse_open,
    is_trading_day,
    previous_trading_day,
)


MAX_CACHE_ENTRIES = 3072
MAX_BACKFILL_DAYS = 30
_logger = logging.getLogger("aquapro.market_cache")
_CACHE_LOCK = threading.Lock()
_HYDRATE_LOCK = threading.Lock()
_KEY_LOCKS_LOCK = threading.Lock()
_KEY_LOCKS: Dict[tuple, threading.Lock] = {}
_HISTORY_CACHE: OrderedDict[tuple, tuple[float, pd.DataFrame]] = OrderedDict()
_HISTORY_META: Dict[tuple, Dict[str, Any]] = {}
_LAST_BULK_REFRESH: Dict[str, Dict[str, Any]] = {}
_GLOBAL_LAST_REFRESH: Optional[Dict[str, Any]] = None
_HYDRATED_DB_PATH: Optional[str] = None
_UNAVAILABLE_COOLDOWN: Dict[str, float] = {}
_TRANSIENT_BACKOFF: Dict[str, float] = {}
_PREFETCH_INFLIGHT_LOCK = threading.Lock()
_PREFETCH_INFLIGHT: Dict[tuple, tuple[threading.Event, Optional[dict[str, pd.DataFrame]]]] = {}
_STATS = {"hits": 0, "misses": 0, "evictions": 0}
_BULK_SETTINGS_KEY = "market_bulk_refresh_report"

_LIVE_LOCK = threading.Lock()
_LIVE_STOP = threading.Event()
_LIVE_WAKE = threading.Event()
_LIVE_THREAD: Optional[threading.Thread] = None
_ACTIVE_UI_TARGETS: Dict[tuple[str, str, str], float] = {}
_ACTIVE_WATCH_TTL_SECONDS = 14400.0


def wake_live_cache_refresher() -> None:
    """Signal the background live-cache worker to run a cycle immediately."""
    _LIVE_WAKE.set()


def record_active_watch(
    universe: str,
    interval: str = "1d",
    period: Optional[str] = None,
    wake_if_needed: bool = True,
) -> None:
    """Remember recently viewed UI (universe, period, interval) targets so background live refresh keeps them warm."""
    u = (universe or "nifty100").strip() or "nifty100"
    iv = (interval or "1d").strip().lower()
    eff_iv = "1h" if iv in ("2h", "4h") else iv
    eff_period = (period or ("6mo" if eff_iv == "1h" else "1y")).strip() or "1y"
    key = (u, eff_period, eff_iv)
    now = time.monotonic()
    with _CACHE_LOCK:
        is_new = key not in _ACTIVE_UI_TARGETS
        _ACTIVE_UI_TARGETS[key] = now
        # Prune stale UI targets and cap to 4 most recent
        expired = [k for k, ts in _ACTIVE_UI_TARGETS.items() if (now - ts) > _ACTIVE_WATCH_TTL_SECONDS]
        for k in expired:
            _ACTIVE_UI_TARGETS.pop(k, None)
        if len(_ACTIVE_UI_TARGETS) > 4:
            oldest = sorted(_ACTIVE_UI_TARGETS.items(), key=lambda kv: kv[1])[:-4]
            for k, _ in oldest:
                _ACTIVE_UI_TARGETS.pop(k, None)
    if wake_if_needed and is_new:
        _LIVE_WAKE.set()


def get_active_watch_targets() -> list[tuple[str, str, str]]:
    """Return active non-expired UI (universe, period, interval) watch targets ordered newest-first."""
    now = time.monotonic()
    with _CACHE_LOCK:
        active = [
            (k, ts)
            for k, ts in _ACTIVE_UI_TARGETS.items()
            if (now - ts) <= _ACTIVE_WATCH_TTL_SECONDS
        ]
    active.sort(key=lambda kv: kv[1], reverse=True)
    return [k for k, _ in active]


_OHLCV_REDIS_TTL_SECONDS = 86400 * 7
_SQL_CHUNK_SIZE = 400


def _redis_ohlcv_key(scope: str, key: tuple) -> str:
    symbol, period, interval = key
    return f"aquapro:ohlcv:{scope}:{symbol}|{period}|{interval}"


def _redis_get_ohlcv_batch(keys: list[tuple]) -> dict[tuple, bytes]:
    """Read raw OHLCV JSON bytes from Redis/Valkey L2 in one MGET call."""
    if not keys or os.environ.get("PYTEST_CURRENT_TEST"):
        return {}
    try:
        from backend.fast_store import fast_db_scope, get_redis_client

        r = get_redis_client()
        if r is None:
            return {}
        scope = fast_db_scope()
        out: dict[tuple, bytes] = {}
        for i in range(0, len(keys), _SQL_CHUNK_SIZE):
            chunk_keys = keys[i : i + _SQL_CHUNK_SIZE]
            rkeys = [_redis_ohlcv_key(scope, k) for k in chunk_keys]
            raws = r.mget(rkeys)
            for k, raw in zip(chunk_keys, raws):
                if raw:
                    out[k] = raw
        return out
    except Exception:
        return {}


def _redis_set_ohlcv_batch(encoded_items: list[tuple[tuple, str]]) -> None:
    """Pipeline OHLCV JSON payloads to Redis/Valkey L2 with 7-day TTL."""
    if not encoded_items or os.environ.get("PYTEST_CURRENT_TEST"):
        return
    try:
        from backend.fast_store import fast_db_scope, get_redis_client

        r = get_redis_client()
        if r is None:
            return
        scope = fast_db_scope()
        for i in range(0, len(encoded_items), _SQL_CHUNK_SIZE):
            chunk = encoded_items[i : i + _SQL_CHUNK_SIZE]
            pipe = r.pipeline(transaction=False)
            for k, payload in chunk:
                pipe.setex(_redis_ohlcv_key(scope, k), _OHLCV_REDIS_TTL_SECONDS, payload)
            pipe.execute()
    except Exception:
        pass


def _df_to_json(df: pd.DataFrame) -> str:
    n = len(df)
    if n == 0:
        return "[]"
    ts = [i.isoformat() if hasattr(i, "isoformat") else str(i) for i in df.index]

    def _col_float_or_none(col: str) -> list:
        if col not in df.columns:
            return [None] * n
        s = df[col].astype(float)
        return s.astype(object).where(s.notna(), None).tolist()

    o = _col_float_or_none("Open")
    h = _col_float_or_none("High")
    l = _col_float_or_none("Low")
    c = _col_float_or_none("Close")
    v = df["Volume"].fillna(0.0).astype(float).tolist() if "Volume" in df.columns else [0.0] * n
    return orjson.dumps(list(map(list, zip(ts, o, h, l, c, v))), option=orjson.OPT_SERIALIZE_NUMPY).decode("utf-8")


def _json_to_df(raw: str | bytes) -> pd.DataFrame:
    rows = orjson.loads(raw)
    if not rows:
        return pd.DataFrame()
    idx = pd.to_datetime([r[0] for r in rows], errors="coerce")
    df = pd.DataFrame(
        {
            "Open": [r[1] for r in rows],
            "High": [r[2] for r in rows],
            "Low": [r[3] for r in rows],
            "Close": [r[4] for r in rows],
            "Volume": [r[5] for r in rows],
        },
        index=idx,
    )
    df = df[~df.index.isna()]
    for col in ("Open", "High", "Low", "Close", "Volume"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    return df.dropna(subset=["Close"])


def _persist_batch_to_db(items: list[tuple[tuple, pd.DataFrame, Dict[str, Any]]]) -> None:
    """Persist multiple cached OHLCV frames in a single SQLite transaction + Redis L2 pipeline."""
    if not items:
        return
    try:
        from backend.db import ensure_db, get_db

        ensure_db()
        rows = []
        redis_items: list[tuple[tuple, str]] = []
        for key, df, meta in items:
            symbol, period, interval = key
            payload_json = _df_to_json(df)
            redis_items.append((key, payload_json))
            rows.append(
                (
                    f"{symbol}|{period}|{interval}",
                    symbol,
                    period,
                    interval,
                    meta.get("source") or "yfinance",
                    meta.get("fetched_at"),
                    meta.get("fetched_at_ist"),
                    meta.get("latest_bar"),
                    int(meta.get("bars") or len(df)),
                    payload_json,
                )
            )
        _redis_set_ohlcv_batch(redis_items)
        with get_db() as conn:
            if not conn.in_transaction:
                conn.execute("BEGIN IMMEDIATE")
            conn.executemany(
                """INSERT INTO market_ohlcv_cache
                   (cache_key, symbol, period, interval, source, fetched_at, fetched_at_ist, latest_bar, bars, ohlcv_json, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
                   ON CONFLICT(cache_key) DO UPDATE SET
                       source = excluded.source,
                       fetched_at = excluded.fetched_at,
                       fetched_at_ist = excluded.fetched_at_ist,
                       latest_bar = excluded.latest_bar,
                       bars = excluded.bars,
                       ohlcv_json = excluded.ohlcv_json,
                       updated_at = datetime('now')""",
                rows,
            )
            conn.commit()
    except Exception:
        pass


def _persist_entry_to_db(key: tuple, df: pd.DataFrame, meta: Dict[str, Any]) -> None:
    _persist_batch_to_db([(key, df, meta)])


def _persist_bulk_reports() -> None:
    try:
        from backend.db import set_setting

        set_setting(
            _BULK_SETTINGS_KEY,
            json.dumps({"by_universe": _LAST_BULK_REFRESH, "global": _GLOBAL_LAST_REFRESH}),
        )
    except Exception:
        pass


def _sanitize_ohlcv_df(df: pd.DataFrame) -> pd.DataFrame:
    """Drop rows with NaN/Inf OHLC prices and fill missing volume cleanly."""
    if df is None or df.empty:
        return pd.DataFrame()
    if df.attrs.get("aquapro_sanitized") and all(c in df.columns for c in ("Open", "High", "Low", "Close", "Volume")):
        return df
    out = df.copy()
    for col in ("Open", "High", "Low", "Close"):
        if col not in out.columns:
            return pd.DataFrame()
        out[col] = pd.to_numeric(out[col], errors="coerce")
    if "Volume" in out.columns:
        out["Volume"] = pd.to_numeric(out["Volume"], errors="coerce").fillna(0.0)
    else:
        out["Volume"] = 0.0
    out = out.replace([float("inf"), float("-inf")], float("nan"))
    out = out.dropna(subset=["Open", "High", "Low", "Close"])
    if not out.empty:
        out.attrs["aquapro_sanitized"] = True
    if "is_forming" in df.attrs:
        out.attrs["is_forming"] = bool(df.attrs["is_forming"])
    return out


def _is_unavailable_cooled(symbol: str, now_mono: Optional[float] = None) -> bool:
    """Check L1 memory, transient backoff, and L2/L3 fast_store for recent cooldowns."""
    now = now_mono if now_mono is not None else time.monotonic()
    if _TRANSIENT_BACKOFF.get(symbol, 0.0) > now:
        return True
    if _UNAVAILABLE_COOLDOWN.get(symbol, 0.0) > now:
        return True
    try:
        from backend.fast_store import fast_get

        if fast_get(f"unavail:{symbol}"):
            _UNAVAILABLE_COOLDOWN[symbol] = now + 21600.0
            return True
    except Exception:
        pass
    return False


def _mark_unavailable(symbol: str, ttl_sec: float = 21600.0) -> None:
    """Record confirmed unavailable/delisted cooldown in L1 + persistent fast_store."""
    _UNAVAILABLE_COOLDOWN[symbol] = time.monotonic() + ttl_sec
    try:
        from backend.fast_store import fast_set

        fast_set(f"unavail:{symbol}", True, ttl_seconds=int(ttl_sec))
    except Exception:
        pass


def _mark_transient_backoff(symbol: str, ttl_sec: float = 300.0) -> None:
    """Record short in-memory backoff for transient errors (429/5xx/timeouts); not persisted."""
    _TRANSIENT_BACKOFF[symbol] = time.monotonic() + float(ttl_sec)


def _clear_unavailable(symbol: str) -> None:
    _UNAVAILABLE_COOLDOWN.pop(symbol, None)
    _TRANSIENT_BACKOFF.pop(symbol, None)
    try:
        from backend.fast_store import fast_invalidate

        fast_invalidate(f"unavail:{symbol}")
    except Exception:
        pass


def list_unavailable() -> dict[str, Any]:
    """Inspect active persistent unavailable cooldowns and transient in-memory backoffs."""
    now_mono = time.monotonic()
    now_wall = time.time()
    permanent = {
        sym: round(exp - now_mono, 1)
        for sym, exp in _UNAVAILABLE_COOLDOWN.items()
        if exp > now_mono
    }
    transient = {
        sym: round(exp - now_mono, 1)
        for sym, exp in _TRANSIENT_BACKOFF.items()
        if exp > now_mono
    }
    persisted: list[str] = []
    try:
        from backend.db import ensure_db, get_db

        ensure_db()
        with get_db() as conn:
            rows = conn.execute(
                "SELECT cache_key, expires_at FROM fast_kv_cache WHERE cache_key LIKE 'unavail:%' AND (expires_at IS NULL OR expires_at > ?)",
                (now_wall,),
            ).fetchall()
            for r in rows:
                k = str(r["cache_key"])
                persisted.append(k[len("unavail:"):] if k.startswith("unavail:") else k)
    except Exception:
        pass
    all_symbols = sorted(set(permanent.keys()) | set(persisted))
    return {
        "unavailable_symbols": all_symbols,
        "unavailable_ttl_seconds": permanent,
        "persisted_unavail_symbols": persisted,
        "transient_backoff_ttl_seconds": transient,
    }


def reset_all_unavailable() -> dict[str, int]:
    """Clear all unavailable cooldowns across RAM and fast_store (`unavail:*`)."""
    cleared_perm = len(_UNAVAILABLE_COOLDOWN)
    cleared_transient = len(_TRANSIENT_BACKOFF)
    _UNAVAILABLE_COOLDOWN.clear()
    _TRANSIENT_BACKOFF.clear()
    cleared_persisted = 0
    try:
        from backend.db import ensure_db, get_db
        from backend.fast_store import fast_invalidate

        ensure_db()
        with get_db() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM fast_kv_cache WHERE cache_key LIKE 'unavail:%'"
            ).fetchone()
            cleared_persisted = int(row["cnt"] if row else 0)
        fast_invalidate("unavail:")
    except Exception:
        pass
    return {
        "cleared_cooldowns": cleared_perm,
        "cleared_transient_backoffs": cleared_transient,
        "cleared_persisted_keys": cleared_persisted,
    }


def _normalize_daily_index(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize index to tz-naive midnight timestamps sorted & deduplicated."""
    if df is None or df.empty:
        return pd.DataFrame()
    out = df.copy()
    idx = pd.to_datetime(out.index, errors="coerce")
    if getattr(idx, "tz", None) is not None:
        idx = idx.tz_convert(IST).tz_localize(None)
    out.index = idx.normalize()
    out = out[~out.index.isna()]
    out = out[~out.index.duplicated(keep="last")].sort_index()
    if df.attrs.get("aquapro_sanitized"):
        out.attrs["aquapro_sanitized"] = True
    if "is_forming" in df.attrs:
        out.attrs["is_forming"] = bool(df.attrs["is_forming"])
    return out


def _merge_ohlcv_tail(
    base_df: pd.DataFrame,
    delta_df: pd.DataFrame,
    normalizer: Any,
    max_rows: Optional[int],
) -> Optional[pd.DataFrame]:
    """Vectorized tail merge with >25% corporate-action divergence detection."""
    base = normalizer(_sanitize_ohlcv_df(base_df))
    delta = normalizer(_sanitize_ohlcv_df(delta_df))
    if base.empty or delta.empty:
        return base if not base.empty else delta

    cols = ["Open", "High", "Low", "Close", "Volume"]
    base_sub = base[cols].copy()
    delta_sub = delta[cols]

    overlap = base_sub.index.intersection(delta_sub.index)
    if len(overlap) > 0:
        b_close = base_sub.loc[overlap, "Close"].to_numpy(dtype=float)
        d_close = delta_sub.loc[overlap, "Close"].to_numpy(dtype=float)
        valid = b_close > 0
        if np.any(valid) and bool(np.any(np.abs(d_close[valid] - b_close[valid]) / b_close[valid] > 0.25)):
            return None
        base_sub.update(delta_sub)

    extra = delta_sub.loc[~delta_sub.index.isin(base_sub.index)]
    combined = base_sub if extra.empty else pd.concat([base_sub, extra])
    if getattr(combined.index, "freq", None) is not None:
        combined.index.freq = None
    if not combined.index.is_monotonic_increasing:
        combined = combined.sort_index()
    if max_rows is not None and len(combined) > max_rows:
        combined = combined.iloc[-max_rows:]
    if not combined.empty:
        combined.attrs["aquapro_sanitized"] = True
    return _sanitize_ohlcv_df(combined)


def _merge_incremental_tail(
    base_df: pd.DataFrame,
    delta_df: pd.DataFrame,
    max_rows: Optional[int] = 320,
) -> Optional[pd.DataFrame]:
    """Patch recent tail bars onto an existing base OHLCV DataFrame.

    Returns None when overlapping dates diverge by > 25% (corporate split/bonus),
    signaling the caller to perform a full-period re-download.
    """
    return _merge_ohlcv_tail(base_df, delta_df, _normalize_daily_index, max_rows=max_rows)


def _parse_dhan_quote_date(raw_time: Any) -> pd.Timestamp:
    """Parse Dhan last_trade_time or ISO string into daily midnight Timestamp."""
    return pd.Timestamp(_parse_dhan_quote_datetime_ist(raw_time).date())


def _overlay_dhan_live_quotes_common(
    frames: dict[str, pd.DataFrame],
    *,
    normalizer: Any,
    patch_frame: Any,
) -> dict[str, pd.DataFrame]:
    """Shared resolve/batch-quote/parse flow for daily and intraday Dhan quote overlays."""
    if not frames:
        return {}
    try:
        from backend.brokers._loop import run_sync
        from backend.brokers.dhan import dhan_ready, get_dhan_client

        if not dhan_ready():
            return {}
        client = get_dhan_client()
    except Exception:
        return {}

    resolved: dict[str, tuple[str, str]] = {}
    for sym in list(frames.keys()):
        if not sym:
            continue
        try:
            inst = client._resolve(sym)
            resolved[sym] = (str(inst.exchange_segment), str(inst.security_id))
        except Exception:
            continue
    if not resolved:
        return {}

    updated: dict[str, pd.DataFrame] = {}
    syms_list = list(resolved.keys())
    for idx_start in range(0, len(syms_list), 400):
        batch_syms = syms_list[idx_start : idx_start + 400]
        try:
            resp = run_sync(client.get_quote(batch_syms))
        except Exception:
            continue
        if not isinstance(resp, dict):
            continue
        data = resp.get("data") if isinstance(resp.get("data"), dict) else resp
        if not isinstance(data, dict):
            continue

        for sym in batch_syms:
            seg, sec_id = resolved[sym]
            seg_map = data.get(seg)
            if not isinstance(seg_map, dict):
                continue
            q = seg_map.get(sec_id)
            if q is None and sec_id.isdigit():
                q = seg_map.get(int(sec_id))  # type: ignore[arg-type]
            if not isinstance(q, dict):
                continue

            ohlc_raw = q.get("ohlc")
            ohlc: dict[str, Any] = ohlc_raw if isinstance(ohlc_raw, dict) else {}
            try:
                q_dict: dict[str, Any] = q
                ltp = float(q_dict.get("last_price") or ohlc.get("close") or 0.0)
            except Exception:
                ltp = 0.0
            if ltp <= 0:
                continue

            base_df = normalizer(_sanitize_ohlcv_df(frames[sym]))
            if base_df.empty:
                continue

            try:
                prev_close = float(base_df["Close"].iloc[-1])
                if prev_close > 0 and abs(ltp - prev_close) / prev_close > 0.25:
                    continue
                patched = patch_frame(base_df, q, ohlc, ltp)
                if patched is not None and not patched.empty:
                    updated[sym] = patched
            except Exception:
                continue

    return updated


def _patch_daily_quote(
    base_df: pd.DataFrame,
    q: dict[str, Any],
    ohlc: dict[str, Any],
    ltp: float,
) -> Optional[pd.DataFrame]:
    open_p = float(ohlc.get("open") or ltp)
    high_p = max(float(ohlc.get("high") or ltp), ltp)
    low_p = min(float(ohlc.get("low") or ltp), ltp)
    try:
        quote_ts = _parse_dhan_quote_date(q.get("last_trade_time"))
    except ValueError as exc:
        _logger.warning("Skipping daily quote overlay due to unparseable timestamp %r: %s", q.get("last_trade_time"), exc)
        return None
    if base_df is not None and not base_df.empty:
        base_last = pd.Timestamp(base_df.index[-1]).date()
        q_day = quote_ts.date()
        prev_day = previous_trading_day(q_day)
        if base_last not in {prev_day, q_day}:
            raise ValueError(
                f"Daily history gap before live overlay: base ends {base_last}, expected {prev_day} or {q_day}"
            )
    vol_raw = q.get("volume")
    if vol_raw is not None:
        vol = float(vol_raw)
    elif not base_df.empty and pd.Timestamp(base_df.index[-1]).date() == quote_ts.date():
        vol = float(base_df["Volume"].iloc[-1])
    else:
        vol = 0.0
    patch = pd.DataFrame(
        [{"Open": open_p, "High": high_p, "Low": low_p, "Close": ltp, "Volume": vol}],
        index=pd.DatetimeIndex([quote_ts]),
    )
    merged = _merge_incremental_tail(base_df, patch, max_rows=None)
    if merged is not None and not merged.empty:
        now_ist = datetime.now(IST)
        merged.attrs["is_forming"] = bool(
            is_trading_day(now_ist.date())
            and quote_ts.date() == now_ist.date()
            and now_ist.time() < dtime(15, 30)
        )
    return merged


def overlay_dhan_live_quotes(frames: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """Batch-patch latest session candle via DhanHQ /marketfeed/quote (<=400 syms/call).

    Works during market hours and post-close (includes IDX_I indices such as ^NSEI/^NSEBANK).
    Returns dict of symbols successfully updated with Dhan quote bars.
    """
    return _overlay_dhan_live_quotes_common(
        frames,
        normalizer=_normalize_daily_index,
        patch_frame=_patch_daily_quote,
    )


def _normalize_intraday_index(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize intraday OHLCV index to IST-localized DatetimeIndex sorted & deduplicated."""
    if df is None or df.empty:
        return pd.DataFrame()
    out = df.copy()
    idx = pd.to_datetime(out.index, errors="coerce")
    valid = ~idx.isna()
    out = out.loc[valid].copy()
    idx = idx[valid]
    if getattr(idx, "tz", None) is None:
        idx = idx.tz_localize(IST)
    else:
        idx = idx.tz_convert(IST)
    out.index = idx
    out = out[~out.index.duplicated(keep="last")].sort_index()
    if df.attrs.get("aquapro_sanitized"):
        out.attrs["aquapro_sanitized"] = True
    if "is_forming" in df.attrs:
        out.attrs["is_forming"] = bool(df.attrs["is_forming"])
    return out


def _merge_intraday_incremental_tail(
    base_df: pd.DataFrame,
    delta_df: pd.DataFrame,
    max_rows: Optional[int] = 1000,
) -> Optional[pd.DataFrame]:
    """Patch recent 1h intraday bars onto an existing base OHLCV frame in IST."""
    return _merge_ohlcv_tail(base_df, delta_df, _normalize_intraday_index, max_rows=max_rows)


def _localize_ist(naive: datetime) -> datetime:
    if naive.tzinfo is not None:
        return naive.astimezone(IST)
    if hasattr(IST, "localize"):
        return IST.localize(naive)  # pytz-safe (+05:30 instead of LMT+05:53)
    return naive.replace(tzinfo=IST)


def _parse_dhan_quote_datetime_ist(raw_time: Any) -> datetime:
    """Parse Dhan last_trade_time into an IST datetime; raise ValueError if unparseable."""
    if raw_time:
        text = str(raw_time).strip()
        for fmt in ("%d/%m/%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%d/%m/%Y", "%Y-%m-%d"):
            try:
                naive = datetime.strptime(text[:19], fmt)
                return _localize_ist(naive)
            except Exception:
                continue
    raise ValueError(f"unparseable Dhan quote timestamp: {raw_time!r}")


def _nse_1h_bucket_ts(dt_ist: datetime) -> pd.Timestamp:
    """Map an IST datetime into NSE's 1h candle timestamp (09:15..15:15)."""
    local = dt_ist.astimezone(IST)
    mins = local.hour * 60 + local.minute
    # NSE 1h candles start at :15 each hour from 09:15 through 15:15
    if mins < 9 * 60 + 15:
        h, m = 9, 15
    elif mins >= 15 * 60 + 15:
        h, m = 15, 15
    else:
        slot = max(0, (mins - (9 * 60 + 15)) // 60)
        total_mins = (9 * 60 + 15) + slot * 60
        h, m = divmod(total_mins, 60)
    return pd.Timestamp(_localize_ist(datetime.combine(local.date(), dtime(h, m))))


def _patch_intraday_quote(
    base_df: pd.DataFrame,
    q: dict[str, Any],
    ohlc: dict[str, Any],
    ltp: float,
) -> Optional[pd.DataFrame]:
    last_idx = base_df.index[-1]
    try:
        q_dt = _parse_dhan_quote_datetime_ist(q.get("last_trade_time"))
    except ValueError as exc:
        _logger.warning("Skipping intraday quote overlay due to unparseable timestamp %r: %s", q.get("last_trade_time"), exc)
        return None
    bucket_ts = _nse_1h_bucket_ts(q_dt)
    if bucket_ts < last_idx:
        # Quote is from an older session than cached bars
        return None
    if bucket_ts == last_idx:
        patched_df = base_df.copy()
        patched_df.loc[last_idx, "Close"] = ltp
        patched_df.loc[last_idx, "High"] = max(float(patched_df.loc[last_idx, "High"]), ltp)
        patched_df.loc[last_idx, "Low"] = min(float(patched_df.loc[last_idx, "Low"]), ltp)
        patched_df.attrs["is_forming"] = bool(is_bar_forming(patched_df.index[-1], "1h"))
        return patched_df

    gap_sec = (bucket_ts - last_idx).total_seconds()
    # Only synthesize the forming bar if adjacent (<= 90m) or session open 09:15;
    # larger intraday gaps fall back to fast 5d/1h delta merge first.
    if (last_idx.date() == bucket_ts.date() and gap_sec <= 5400) or (
        bucket_ts.hour == 9 and bucket_ts.minute == 15
    ):
        open_p = float(ohlc.get("open") or ltp) if (bucket_ts.hour == 9 and bucket_ts.minute == 15) else ltp
        patch_row = pd.DataFrame(
            [{"Open": open_p, "High": max(open_p, ltp), "Low": min(open_p, ltp), "Close": ltp, "Volume": 0.0}],
            index=pd.DatetimeIndex([bucket_ts]),
        )
        cols = ["Open", "High", "Low", "Close", "Volume"]
        combined = pd.concat([base_df[cols], patch_row[cols]])
        combined = combined[~combined.index.duplicated(keep="last")].sort_index()
        if len(combined) > 1000:
            combined = combined.iloc[-1000:]
        out = _sanitize_ohlcv_df(combined)
        if not out.empty:
            out.attrs["is_forming"] = bool(is_bar_forming(out.index[-1], "1h"))
        return out
    return None


def overlay_dhan_live_quotes_intraday(frames: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """Patch live DhanHQ /marketfeed/quote LTP onto cached 1h intraday frames without re-pulling 6mo history."""
    return _overlay_dhan_live_quotes_common(
        frames,
        normalizer=_normalize_intraday_index,
        patch_frame=_patch_intraday_quote,
    )


def _ensure_hydrated() -> None:
    """Hydrate lightweight cache metadata (<10ms) from SQLite; decode frames lazily."""
    global _HYDRATED_DB_PATH, _GLOBAL_LAST_REFRESH
    try:
        from backend.db import ensure_db, get_db, get_db_path, get_setting

        cur_path = os.path.abspath(get_db_path())
    except Exception:
        return

    if _HYDRATED_DB_PATH == cur_path:
        return

    with _HYDRATE_LOCK:
        if _HYDRATED_DB_PATH == cur_path:
            return
        try:
            ensure_db()
            with get_db() as conn:
                rows = conn.execute(
                    """SELECT symbol, period, interval, source, fetched_at, fetched_at_ist, latest_bar, bars
                       FROM market_ohlcv_cache
                       ORDER BY updated_at DESC
                       LIMIT ?""",
                    (MAX_CACHE_ENTRIES,),
                ).fetchall()
            raw_bulk = get_setting(_BULK_SETTINGS_KEY)
        except Exception:
            _HYDRATED_DB_PATH = cur_path
            return

        now_utc = datetime.now(timezone.utc)
        now_mono = time.monotonic()

        with _CACHE_LOCK:
            _HISTORY_CACHE.clear()
            _HISTORY_META.clear()
            _LAST_BULK_REFRESH.clear()
            _GLOBAL_LAST_REFRESH = None

            if raw_bulk:
                try:
                    parsed = json.loads(raw_bulk)
                    if isinstance(parsed.get("by_universe"), dict):
                        _LAST_BULK_REFRESH.update(parsed["by_universe"])
                    if isinstance(parsed.get("global"), dict):
                        _GLOBAL_LAST_REFRESH = parsed["global"]
                except Exception:
                    pass

            for r in reversed(rows):
                fetched_iso = r["fetched_at"]
                age = 0.0
                if fetched_iso:
                    try:
                        dt = datetime.fromisoformat(str(fetched_iso))
                        if dt.tzinfo is None:
                            dt = dt.replace(tzinfo=timezone.utc)
                        age = max(0.0, (now_utc - dt).total_seconds())
                    except Exception:
                        age = 0.0
                mono_ts = now_mono - age
                key = (r["symbol"], r["period"], r["interval"])
                latest_bar = r["latest_bar"]
                _HISTORY_META[key] = {
                    "source": r["source"],
                    "fetched_at": fetched_iso,
                    "fetched_at_ist": r["fetched_at_ist"],
                    "latest_bar": latest_bar,
                    "bars": int(r["bars"] or 0),
                    "mono_ts": mono_ts,
                    "is_stale_bar": is_bar_stale(latest_bar, interval=str(r["interval"] or "1d")),
                    "interval": str(r["interval"] or "1d"),
                }

        _HYDRATED_DB_PATH = cur_path


def _load_df_from_db(key: tuple) -> Optional[pd.DataFrame]:
    """Lazily decode a single symbol's cached OHLCV frame via batch L2/SQLite loader."""
    return _load_batch_from_db([key]).get(key)


def _load_batch_from_db(keys: list[tuple]) -> dict[tuple, pd.DataFrame]:
    """Decode a batch of cached OHLCV frames from Redis L2 + chunked SQLite queries."""
    if not keys:
        return {}
    out: dict[tuple, pd.DataFrame] = {}

    redis_hits = _redis_get_ohlcv_batch(keys)
    for k, raw in redis_hits.items():
        try:
            df = _sanitize_ohlcv_df(_json_to_df(raw))
            if not df.empty:
                out[k] = df
        except Exception:
            continue

    missing_keys = [k for k in keys if k not in out]
    if not missing_keys:
        return out

    try:
        from backend.db import get_db

        cache_keys = [f"{s}|{p}|{i}" for (s, p, i) in missing_keys]
        to_backfill: list[tuple[tuple, str]] = []
        with get_db() as conn:
            for start in range(0, len(cache_keys), _SQL_CHUNK_SIZE):
                chunk_ck = cache_keys[start : start + _SQL_CHUNK_SIZE]
                placeholders = ",".join("?" for _ in chunk_ck)
                rows = conn.execute(
                    f"SELECT symbol, period, interval, ohlcv_json FROM market_ohlcv_cache WHERE cache_key IN ({placeholders})",
                    chunk_ck,
                ).fetchall()
                for r in rows:
                    try:
                        raw_json = r["ohlcv_json"]
                        if not raw_json:
                            continue
                        df = _sanitize_ohlcv_df(_json_to_df(raw_json))
                        if not df.empty:
                            k = (r["symbol"], r["period"], r["interval"])
                            out[k] = df
                            to_backfill.append((k, str(raw_json)))
                    except Exception:
                        continue
        if to_backfill:
            _redis_set_ohlcv_batch(to_backfill)
    except Exception:
        pass
    return out


def _extract_latest_bar(df: pd.DataFrame) -> Optional[str]:
    if df is None or df.empty:
        return None
    try:
        idx_val = df.index[-1]
        if hasattr(idx_val, "tzinfo") and getattr(idx_val, "tzinfo", None) is not None and hasattr(idx_val, "astimezone"):
            idx_val = idx_val.astimezone(IST)
        if hasattr(idx_val, "strftime"):
            # Include time if non-midnight (intraday), else YYYY-MM-DD
            if getattr(idx_val, "hour", 0) or getattr(idx_val, "minute", 0):
                return idx_val.strftime("%Y-%m-%d %H:%M")
            return idx_val.strftime("%Y-%m-%d")
        return str(idx_val)[:19]
    except Exception:
        return None


_INTERVAL_SECONDS: Dict[str, int] = {
    "1m": 60,
    "3m": 180,
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
    "2h": 7200,
    "4h": 14400,
}


def expected_latest_trading_day(now_ist: Optional[Any] = None) -> date:
    """Most recent trading day expected to have completed or active candle data."""
    if now_ist is None:
        cur_ist = datetime.now(IST)
    elif isinstance(now_ist, datetime):
        cur_ist = IST.localize(now_ist) if now_ist.tzinfo is None else now_ist.astimezone(IST)
    else:
        ts = pd.Timestamp(now_ist)
        cur_ist = (ts.tz_localize(IST) if ts.tzinfo is None else ts.tz_convert(IST)).to_pydatetime()
    today_d = cur_ist.date()
    if is_trading_day(today_d):
        if cur_ist.time() >= dtime(15, 35):
            return today_d
        return previous_trading_day(today_d)
    return previous_trading_day(today_d)


def expected_previous_trading_day(now_ist: Optional[datetime] = None) -> date:
    """Return D-1 (previous completed trading session) required before fast quote overlay."""
    cur = now_ist if now_ist is not None else datetime.now(IST)
    cur_d = cur.date()
    if is_trading_day(cur_d):
        return previous_trading_day(cur_d)
    latest_d = previous_trading_day(cur_d)
    return previous_trading_day(latest_d)


def _coerce_ist_ts(val: Any) -> Optional[pd.Timestamp]:
    if val is None:
        return None
    if isinstance(val, str) and not val.strip():
        return None
    try:
        if isinstance(val, date) and not isinstance(val, datetime):
            ts = pd.Timestamp(datetime.combine(val, dtime(0, 0)))
        else:
            ts = pd.Timestamp(val)
        if pd.isna(ts):
            return None
        if ts.tzinfo is None:
            return ts.tz_localize(IST)
        return ts.tz_convert(IST)
    except Exception:
        return None


def is_bar_stale(
    latest_bar_ts: Any,
    interval: str = "1d",
    now_ist: Optional[Any] = None,
    *,
    nse_open: Optional[bool] = None,
    exp_day: Optional[date] = None,
) -> bool:
    """Measure bar staleness by bar age (intraday during session) or latest closed bar / session."""
    bar_ts = _coerce_ist_ts(latest_bar_ts)
    if bar_ts is None:
        return True

    if now_ist is None:
        now_ts = pd.Timestamp(datetime.now(IST))
        market_open = is_nse_open() if nse_open is None else bool(nse_open)
        target_day = exp_day if exp_day is not None else expected_latest_trading_day()
    else:
        now_ts = _coerce_ist_ts(now_ist)
        if now_ts is None:
            now_ts = pd.Timestamp(datetime.now(IST))
        market_open = is_nse_open(now_ts.to_pydatetime()) if nse_open is None else bool(nse_open)
        target_day = exp_day if exp_day is not None else expected_latest_trading_day(now_ts.to_pydatetime())

    eff_interval = str(interval or "1d").strip().lower()
    interval_sec = _INTERVAL_SECONDS.get(eff_interval)

    if interval_sec is not None:
        if market_open:
            return (now_ts - bar_ts).total_seconds() > 2 * interval_sec
        if bar_ts.date() < target_day:
            return True
        session_day = bar_ts.date()
        session_close = pd.Timestamp(_localize_ist(datetime.combine(session_day, dtime(15, 30))))
        if session_close > now_ts:
            return True
        return (session_close - bar_ts).total_seconds() > 2 * interval_sec

    return bar_ts.date() < target_day


def is_bar_date_stale(latest_bar: Optional[str], *, exp_day: Optional[date] = None) -> bool:
    """Deprecated alias for daily bar staleness; prefer is_bar_stale()."""
    if not latest_bar:
        return True
    try:
        bar_date = date.fromisoformat(str(latest_bar)[:10])
        target_day = exp_day if exp_day is not None else expected_latest_trading_day()
        return bar_date < target_day
    except Exception:
        return False


def _store_cached(
    key: tuple,
    ts: float,
    df: pd.DataFrame,
    source: str = "yfinance",
    persist: bool = True,
    batch: Optional[list[tuple[tuple, pd.DataFrame, Dict[str, Any]]]] = None,
    batch_lock: Optional[threading.Lock] = None,
    *,
    exp_day: Optional[date] = None,
) -> Dict[str, Any]:
    """Insert frame + wall-clock freshness metadata into bounded LRU cache."""
    now_utc = datetime.now(timezone.utc)
    now_ist = now_utc.astimezone(IST)
    latest_bar = _extract_latest_bar(df)
    df_copy = df.copy()
    meta = {
        "source": source,
        "interval": str(key[2] or "1d"),
        "fetched_at": now_utc.isoformat(),
        "fetched_at_ist": now_ist.strftime("%Y-%m-%d %H:%M:%S IST"),
        "latest_bar": latest_bar,
        "bars": int(len(df_copy)),
        "mono_ts": ts,
        "is_stale_bar": is_bar_stale(latest_bar, interval=str(key[2] or "1d"), exp_day=exp_day),
    }
    with _CACHE_LOCK:
        if key in _HISTORY_CACHE:
            _HISTORY_CACHE.move_to_end(key)
        _HISTORY_CACHE[key] = (ts, df_copy)
        _HISTORY_META[key] = meta
        while len(_HISTORY_CACHE) > MAX_CACHE_ENTRIES:
            evicted_key, _ = _HISTORY_CACHE.popitem(last=False)
            _HISTORY_META.pop(evicted_key, None)
            _STATS["evictions"] += 1
    if batch is not None:
        if batch_lock is not None:
            with batch_lock:
                batch.append((key, df_copy, meta))
        else:
            batch.append((key, df_copy, meta))
    elif persist:
        _persist_batch_to_db([(key, df_copy, meta)])
    return dict(meta)


def _ttl_seconds() -> int:
    try:
        return 300 if is_nse_open() else 1800
    except Exception:
        return 600


def _is_meta_within_ttl(
    meta: Optional[Dict[str, Any]],
    ttl: float,
    now_mono: float,
    respect_explicit_ttl: bool = False,
    *,
    nse_open: Optional[bool] = None,
    exp_day: Optional[date] = None,
    interval: Optional[str] = None,
    now_ist: Optional[Any] = None,
) -> bool:
    """Return True if cached bar is not stale AND entry is within TTL or post-close settled."""
    if not meta:
        return False
    eff_interval = str(interval or meta.get("interval") or "1d").strip().lower()
    if is_bar_stale(
        meta.get("latest_bar"),
        interval=eff_interval,
        now_ist=now_ist,
        nse_open=nse_open,
        exp_day=exp_day,
    ):
        return False
    mono_ts = float(meta.get("mono_ts") or 0.0)
    age = max(0.0, now_mono - mono_ts)
    if age < ttl:
        return True
    if respect_explicit_ttl:
        return False
    try:
        market_open = is_nse_open() if nse_open is None else bool(nse_open)
        if market_open:
            return False
        resolved_exp_day = expected_latest_trading_day() if exp_day is None else exp_day
        fetched_raw = str(meta.get("fetched_at") or "").strip()
        if not fetched_raw:
            return False
        fetched_dt = datetime.fromisoformat(fetched_raw.replace("Z", "+00:00"))
        if fetched_dt.tzinfo is None:
            fetched_dt = fetched_dt.replace(tzinfo=timezone.utc)
        fetched_ist = fetched_dt.astimezone(IST)
        settle_dt = _localize_ist(datetime.combine(resolved_exp_day, dtime(15, 30)))
        return fetched_ist >= settle_dt and (datetime.now(IST) - fetched_ist).total_seconds() < 86400 * 4
    except Exception:
        return False


def _get_key_lock(key: tuple) -> threading.Lock:
    with _KEY_LOCKS_LOCK:
        if len(_KEY_LOCKS) > MAX_CACHE_ENTRIES * 2:
            # Prune unheld locks to bound auxiliary lock table size
            stale = [k for k, lk in _KEY_LOCKS.items() if k != key and not lk.locked()]
            for k in stale[: len(stale) // 2 + 1]:
                _KEY_LOCKS.pop(k, None)
        lock = _KEY_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _KEY_LOCKS[key] = lock
        return lock


_YF_SYMBOL_ALIASES = {
    "BAJAJ_AUTO": "BAJAJ-AUTO",
    "SUDEEPHRM": "SUDEEPPHRM",
}


def normalize_yf_symbol(ticker: str) -> str:
    """Normalize plain NSE symbols or prefixed symbols to Yahoo Finance format."""
    s = (ticker or "").strip().upper()
    if not s:
        return s
    if s.startswith("^"):
        return s
    if s.endswith(".NS") or s.endswith(".BO"):
        base, ext = s[:-3], s[-3:]
        base = _YF_SYMBOL_ALIASES.get(base, base)
        return f"{base}{ext}"
    if "." in s:
        return s
    if s.startswith("NSE:") or s.startswith("NSE/"):
        s = s[4:]
    elif s.startswith("BSE:") or s.startswith("BSE/"):
        base = _YF_SYMBOL_ALIASES.get(s[4:], s[4:])
        return f"{base}.BO"
    s = _YF_SYMBOL_ALIASES.get(s, s)
    return f"{s}.NS"


def _nse_bucket_start_and_close(ts: pd.Timestamp, interval: str) -> tuple[pd.Timestamp, pd.Timestamp]:
    """Map an IST timestamp to its NSE session-aligned 2h or 4h candle start and close."""
    ts_ist = ts.tz_localize(IST) if ts.tzinfo is None else ts.tz_convert(IST)
    d = ts_ist.date()
    mins = ts_ist.hour * 60 + ts_ist.minute
    if interval == "2h":
        if mins < 11 * 60 + 15:
            start_t, end_t = dtime(9, 15), dtime(11, 15)
        elif mins < 13 * 60 + 15:
            start_t, end_t = dtime(11, 15), dtime(13, 15)
        else:
            start_t, end_t = dtime(13, 15), dtime(15, 30)
    else:  # "4h"
        if mins < 13 * 60 + 15:
            start_t, end_t = dtime(9, 15), dtime(13, 15)
        else:
            start_t, end_t = dtime(13, 15), dtime(15, 30)
    return (
        pd.Timestamp(datetime.combine(d, start_t), tz=IST),
        pd.Timestamp(datetime.combine(d, end_t), tz=IST),
    )


def is_bar_forming(bar_ts: Any, interval: str) -> bool:
    """Return True if the latest candle for `interval` has not yet closed in IST."""
    if bar_ts is None:
        return False
    iv = (interval or "1d").strip().lower()
    if iv in ("1wk", "1mo"):
        return False
    try:
        ts = pd.Timestamp(bar_ts)
        ts_ist = ts.tz_localize(IST) if ts.tzinfo is None else ts.tz_convert(IST)
        now_ist = pd.Timestamp(datetime.now(IST))
        if iv in ("2h", "4h"):
            _, close_ts = _nse_bucket_start_and_close(ts_ist, iv)
            return now_ist < close_ts
        if iv == "1d":
            return ts_ist.date() == now_ist.date() and is_trading_day(now_ist.date()) and now_ist.time() < dtime(15, 30)
        mins_map = {"1m": 1, "5m": 5, "15m": 15, "30m": 30, "1h": 60}
        step_mins = mins_map.get(iv)
        if step_mins is not None:
            if ts_ist.date() != now_ist.date() or not is_trading_day(now_ist.date()):
                return False
            close_ts = min(
                ts_ist + pd.Timedelta(minutes=step_mins),
                pd.Timestamp(datetime.combine(ts_ist.date(), dtime(15, 30)), tz=IST),
            )
            return now_ist < close_ts
        return False
    except Exception:
        return False


def resample_nse_intraday(
    df_1h: pd.DataFrame,
    interval: str,
    include_forming: bool = True,
) -> pd.DataFrame:
    """Resample 1h OHLCV candles into NSE session-aligned 2h or 4h candles (09:15 IST anchor)."""
    if df_1h is None or df_1h.empty or interval not in ("2h", "4h"):
        return df_1h if df_1h is not None else pd.DataFrame()

    df = _sanitize_ohlcv_df(df_1h)
    if df.empty:
        return pd.DataFrame()

    idx = pd.to_datetime(df.index, errors="coerce")
    valid_mask = ~idx.isna()
    df = df.loc[valid_mask].copy()
    idx = idx[valid_mask]
    if getattr(idx, "tz", None) is None:
        idx = idx.tz_localize(IST)
    else:
        idx = idx.tz_convert(IST)
    df.index = idx

    mins = idx.hour * 60 + idx.minute
    if interval == "2h":
        bucket_mins = np.where(mins < 11 * 60 + 15, 9 * 60 + 15, np.where(mins < 13 * 60 + 15, 11 * 60 + 15, 13 * 60 + 15))
    else:  # "4h"
        bucket_mins = np.where(mins < 13 * 60 + 15, 9 * 60 + 15, 13 * 60 + 15)
    df["_bucket"] = idx.normalize() + pd.to_timedelta(bucket_mins, unit="m")
    agg = df.groupby("_bucket", sort=True).agg(
        Open=("Open", "first"),
        High=("High", "max"),
        Low=("Low", "min"),
        Close=("Close", "last"),
        Volume=("Volume", "sum"),
    )
    agg.index.name = "Datetime"
    agg = _sanitize_ohlcv_df(agg)

    if not include_forming and not agg.empty and is_bar_forming(agg.index[-1], interval):
        agg = agg.iloc[:-1]
        agg.attrs["is_forming"] = False
    else:
        agg.attrs["is_forming"] = bool(include_forming and not agg.empty and is_bar_forming(agg.index[-1], interval))

    return agg


def get_history_meta(
    ticker: str,
    period: str = "6mo",
    interval: str = "1d",
    ttl_seconds: Optional[int] = None,
    force_refresh: bool = False,
    _persist_batch: Optional[list[tuple[tuple, pd.DataFrame, Dict[str, Any]]]] = None,
    _persist_lock: Optional[threading.Lock] = None,
) -> tuple[pd.DataFrame, Dict[str, Any]]:
    """Fetch OHLCV history plus wall-clock freshness & provenance metadata."""
    if interval in ("2h", "4h"):
        df_1h, meta = get_history_meta(
            ticker,
            period=period,
            interval="1h",
            ttl_seconds=ttl_seconds,
            force_refresh=force_refresh,
        )
        resampled = resample_nse_intraday(df_1h, interval, include_forming=True)
        out_meta = dict(meta)
        out_meta["interval"] = interval
        out_meta["bars"] = int(len(resampled))
        out_meta["latest_bar"] = _extract_latest_bar(resampled)
        is_f = bool(not resampled.empty and is_bar_forming(resampled.index[-1], interval))
        out_meta["is_forming"] = is_f
        resampled.attrs["is_forming"] = is_f
        return resampled, out_meta

    _ensure_hydrated()
    symbol = normalize_yf_symbol(ticker)
    if not symbol:
        return pd.DataFrame(), {
            "symbol": "",
            "source": "none",
            "fetched_at": None,
            "fetched_at_ist": None,
            "latest_bar": None,
            "bars": 0,
            "cache_hit": False,
            "age_seconds": None,
            "is_stale_bar": True,
        }

    explicit_ttl = ttl_seconds is not None
    ttl: int = ttl_seconds if explicit_ttl and ttl_seconds is not None else _ttl_seconds()
    key = (symbol, period, interval)
    now = time.monotonic()

    if not force_refresh:
        # Keep short daily charts (1mo/3mo/6mo) aligned with fresher 1y daily data so
        # Recommendations (1y) and Charts (6mo) never display stale mismatched prices.
        if interval == "1d" and period in ("1mo", "3mo", "6mo"):
            days_map = {"1mo": 31, "3mo": 92, "6mo": 184}
            key_1y = (symbol, "1y", "1d")
            df_1y = None
            meta_1y = None
            with _CACHE_LOCK:
                c1y = _HISTORY_CACHE.get(key_1y)
                m1y = _HISTORY_META.get(key_1y)
                mcur = _HISTORY_META.get(key)
                m1y_check = dict(m1y or {})
                if c1y and "mono_ts" not in m1y_check:
                    m1y_check["mono_ts"] = c1y[0]
                if c1y and _is_meta_within_ttl(m1y_check, ttl, now, respect_explicit_ttl=explicit_ttl, interval="1d"):
                    bar_1y = str((m1y or {}).get("latest_bar") or "")
                    bar_cur = str((mcur or {}).get("latest_bar") or "")
                    if not mcur or not _is_meta_within_ttl(mcur, ttl, now, respect_explicit_ttl=explicit_ttl, interval=interval) or bar_1y > bar_cur:
                        df_1y = c1y[1].copy()
                        meta_1y = dict(m1y or {})
            if df_1y is not None and not df_1y.empty:
                cutoff = df_1y.index[-1] - pd.Timedelta(days=days_map[period])
                sliced = df_1y[df_1y.index >= cutoff]
                if not sliced.empty:
                    stored_meta = _store_cached(
                        key,
                        float((meta_1y or {}).get("mono_ts") or now),
                        sliced,
                        source=str((meta_1y or {}).get("source") or "yfinance"),
                        persist=False,
                    )
                    stored_meta["symbol"] = symbol
                    stored_meta["cache_hit"] = True
                    stored_meta["age_seconds"] = round(max(0.0, now - float(stored_meta.get("mono_ts") or now)), 1)
                    return sliced.copy(), stored_meta

        with _CACHE_LOCK:
            cached = _HISTORY_CACHE.get(key)
            meta_row = _HISTORY_META.get(key)
            if cached:
                m_check = dict(meta_row or {})
                m_check["mono_ts"] = cached[0]
                if _is_meta_within_ttl(m_check, ttl, now, respect_explicit_ttl=explicit_ttl, interval=interval):
                    _HISTORY_CACHE.move_to_end(key)
                    _STATS["hits"] += 1
                    meta = dict(meta_row or {})
                    meta["symbol"] = symbol
                    meta["cache_hit"] = True
                    meta["age_seconds"] = round(now - cached[0], 1)
                    return cached[1].copy(), meta

            if meta_row and _is_meta_within_ttl(meta_row, ttl, now, respect_explicit_ttl=explicit_ttl, interval=interval):
                lazy_df = _load_df_from_db(key)
                if lazy_df is not None and not lazy_df.empty:
                    _HISTORY_CACHE[key] = (float(meta_row["mono_ts"]), lazy_df)
                    _STATS["hits"] += 1
                    meta = dict(meta_row)
                    meta["symbol"] = symbol
                    meta["cache_hit"] = True
                    meta["age_seconds"] = round(now - float(meta_row["mono_ts"]), 1)
                    return lazy_df.copy(), meta

        # Short-circuit recently unavailable/delisted tickers (e.g. TATAMOTORS.NS)
        if _is_unavailable_cooled(symbol, now):
            return pd.DataFrame(), {
                "symbol": symbol,
                "source": "unavailable_cached",
                "fetched_at": datetime.now(timezone.utc).isoformat(),
                "fetched_at_ist": datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S IST"),
                "latest_bar": None,
                "bars": 0,
                "cache_hit": True,
                "age_seconds": None,
                "is_stale_bar": True,
            }

    key_lock = _get_key_lock(key)
    with key_lock:
        now = time.monotonic()
        if not force_refresh:
            with _CACHE_LOCK:
                cached = _HISTORY_CACHE.get(key)
                meta_row = _HISTORY_META.get(key)
                if cached:
                    m_check = dict(meta_row or {})
                    m_check["mono_ts"] = cached[0]
                    if _is_meta_within_ttl(m_check, ttl, now, respect_explicit_ttl=explicit_ttl, interval=interval):
                        _HISTORY_CACHE.move_to_end(key)
                        _STATS["hits"] += 1
                        meta = dict(meta_row or {})
                        meta["symbol"] = symbol
                        meta["cache_hit"] = True
                        meta["age_seconds"] = round(now - cached[0], 1)
                        return cached[1].copy(), meta
        with _CACHE_LOCK:
            _STATS["misses"] += 1

        # Incremental 5d tail merge when >= 180 daily bars (or >= 100 intraday 1h bars) already cached
        base_df = pd.DataFrame()
        can_incremental_period = (
            (interval == "1d" and period in ("6mo", "1y", "2y", "5y"))
            or (interval == "1h" and period in ("3mo", "6mo", "1y"))
        )
        min_base_bars = 180 if interval == "1d" else 100
        if can_incremental_period:
            with _CACHE_LOCK:
                cached_entry = _HISTORY_CACHE.get(key)
                if cached_entry:
                    base_df = cached_entry[1].copy()
            if base_df.empty:
                loaded_db = _load_df_from_db(key)
                if loaded_db is not None:
                    base_df = loaded_db
            base_df = _sanitize_ohlcv_df(base_df)

        use_incremental = (
            can_incremental_period
            and len(base_df) >= min_base_bars
        )

        df = pd.DataFrame()
        source = "yfinance"
        if use_incremental:
            gap_days = 0
            in_sync_for_overlay = True
            delta_period = "5d"
            if interval == "1d":
                now_ist = datetime.now(IST)
                target_d1 = expected_previous_trading_day(now_ist)
                base_last = pd.Timestamp(base_df.index[-1]).date()
                gap_days = (target_d1 - base_last).days
                if gap_days > MAX_BACKFILL_DAYS:
                    _logger.warning(
                        "Daily cache gap for %s (%dd > MAX_BACKFILL_DAYS=%dd); falling through to full pull",
                        symbol,
                        gap_days,
                        MAX_BACKFILL_DAYS,
                    )
                    use_incremental = False
                    in_sync_for_overlay = False
                elif gap_days > 0:
                    in_sync_for_overlay = False
                    delta_period = "1mo" if gap_days > 4 else "5d"

            if use_incremental and in_sync_for_overlay:
                if interval == "1d":
                    # Prefer sub-second Dhan quote patch (live or last-close session) when base is up to D-1
                    try:
                        patched = overlay_dhan_live_quotes({symbol: base_df})
                        if symbol in patched:
                            df = patched[symbol]
                            source = "dhan_quote"
                    except Exception:
                        df = pd.DataFrame()
                else:
                    try:
                        patched = overlay_dhan_live_quotes_intraday({symbol: base_df})
                        if symbol in patched:
                            df = patched[symbol]
                            source = "dhan_quote"
                    except Exception:
                        df = pd.DataFrame()

            if use_incremental and df.empty:
                delta_df = pd.DataFrame()
                delta_src = "yfinance"
                try:
                    from backend.brokers._loop import run_sync
                    from backend.brokers.dhan import dhan_ready, get_dhan_client

                    if dhan_ready():
                        delta_df = run_sync(
                            get_dhan_client().fetch_ohlcv_dataframe(symbol, period=delta_period, interval=interval)
                        )
                        if delta_df is not None and not delta_df.empty:
                            delta_src = "dhan"
                except Exception:
                    delta_df = pd.DataFrame()

                if delta_df is None or delta_df.empty:
                    delta_src = "yfinance"
                    try:
                        delta_df = yf.Ticker(symbol).history(period=delta_period, interval=interval)
                        if delta_df is None:
                            delta_df = pd.DataFrame()
                    except Exception:
                        delta_df = pd.DataFrame()

                delta_df = _sanitize_ohlcv_df(delta_df)
                if not delta_df.empty:
                    if interval == "1h":
                        merged = _merge_intraday_incremental_tail(base_df, delta_df)
                    else:
                        max_r = 1400 if period == "5y" else (600 if period == "2y" else 320)
                        merged = _merge_incremental_tail(base_df, delta_df, max_rows=max_r)
                    if merged is not None and not merged.empty:
                        df = merged
                        source = f"{delta_src}_incremental"
                        if interval == "1d":
                            try:
                                patched_1d = overlay_dhan_live_quotes({symbol: df})
                                if symbol in patched_1d and not patched_1d[symbol].empty:
                                    df = patched_1d[symbol]
                                    source = "dhan_quote"
                            except Exception:
                                pass
                        elif interval == "1h":
                            try:
                                patched_1h = overlay_dhan_live_quotes_intraday({symbol: df})
                                if symbol in patched_1h and not patched_1h[symbol].empty:
                                    df = patched_1h[symbol]
                                    source = "dhan_quote"
                            except Exception:
                                pass
                    # If merged is None -> >25% split divergence detected -> fall through to full pull

        dhan_confirmed_empty = False
        yf_confirmed_empty = False
        transient_error = False
        if df.empty:
            # Full period pull (Prefer DhanHQ v2 when configured, else yfinance)
            try:
                from backend.brokers._loop import run_sync
                from backend.brokers.dhan import dhan_ready, get_dhan_client

                if dhan_ready():
                    df = run_sync(get_dhan_client().fetch_ohlcv_dataframe(symbol, period=period, interval=interval))
                    if df is not None and not df.empty:
                        source = "dhan"
                    else:
                        dhan_confirmed_empty = True
            except Exception as exc:
                df = pd.DataFrame()
                transient_error = True
                _logger.warning("Dhan history fetch failed for %s: %s", symbol, exc)

            if df is None or df.empty:
                source = "yfinance"
                try:
                    df = yf.Ticker(symbol).history(period=period, interval=interval)
                    if df is None:
                        df = pd.DataFrame()
                    if df.empty and not transient_error:
                        yf_confirmed_empty = True
                except Exception as exc:
                    df = pd.DataFrame()
                    transient_error = True
                    _logger.warning("yfinance history fetch failed for %s: %s", symbol, exc)

            # Append today's/latest session candle from Dhan quote if historical daily EOD stops at D-1
            if df is not None and not df.empty and interval == "1d":
                try:
                    patched_full = overlay_dhan_live_quotes({symbol: df})
                    if symbol in patched_full and not patched_full[symbol].empty:
                        df = patched_full[symbol]
                        source = "dhan_quote"
                except Exception:
                    pass
            elif df is not None and not df.empty and interval == "1h":
                try:
                    patched_full = overlay_dhan_live_quotes_intraday({symbol: df})
                    if symbol in patched_full and not patched_full[symbol].empty:
                        df = patched_full[symbol]
                        source = "dhan_quote"
                except Exception:
                    pass

        df = _sanitize_ohlcv_df(df)
        if not df.empty:
            _clear_unavailable(symbol)
            stored_meta = _store_cached(
                key,
                time.monotonic(),
                df,
                source=source,
                persist=(_persist_batch is None),
                batch=_persist_batch,
                batch_lock=_persist_lock,
            )
            stored_meta["symbol"] = symbol
            stored_meta["cache_hit"] = False
            stored_meta["age_seconds"] = 0.0
            return df, stored_meta

        # Scope persistent 6h cooldown strictly to confirmed empty payloads; transient errors get short RAM backoff
        if dhan_confirmed_empty or (not transient_error and yf_confirmed_empty):
            _mark_unavailable(symbol, 21600.0)
        else:
            _mark_transient_backoff(symbol, 300.0)
        return df, {
            "symbol": symbol,
            "source": "missing",
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "fetched_at_ist": datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S IST"),
            "latest_bar": None,
            "bars": 0,
            "cache_hit": False,
            "age_seconds": None,
            "is_stale_bar": True,
        }


def get_cached_history_only(
    ticker: str,
    period: str = "5y",
    interval: str = "1d",
) -> pd.DataFrame:
    """Return cached OHLCV DataFrame from L1 RAM or SQLite without network requests."""
    _ensure_hydrated()
    symbol = normalize_yf_symbol(ticker)
    if not symbol or interval in ("2h", "4h"):
        return pd.DataFrame()
    key = (symbol, period, interval)
    with _CACHE_LOCK:
        cached = _HISTORY_CACHE.get(key)
        if cached and cached[1] is not None and not cached[1].empty:
            _HISTORY_CACHE.move_to_end(key)
            return cached[1].copy()
        meta_row = _HISTORY_META.get(key)
    if meta_row:
        lazy_df = _load_df_from_db(key)
        if lazy_df is not None and not lazy_df.empty:
            with _CACHE_LOCK:
                _HISTORY_CACHE[key] = (float(meta_row.get("mono_ts") or time.monotonic()), lazy_df)
            return lazy_df.copy()
    return pd.DataFrame()


def get_history(
    ticker: str,
    period: str = "6mo",
    interval: str = "1d",
    ttl_seconds: Optional[int] = None,
    force_refresh: bool = False,
    _persist_batch: Optional[list[tuple[tuple, pd.DataFrame, Dict[str, Any]]]] = None,
    _persist_lock: Optional[threading.Lock] = None,
) -> pd.DataFrame:
    """Fetch OHLCV history with thread-safe TTL caching (optional force_refresh)."""
    df, _ = get_history_meta(
        ticker,
        period=period,
        interval=interval,
        ttl_seconds=ttl_seconds,
        force_refresh=force_refresh,
        _persist_batch=_persist_batch,
        _persist_lock=_persist_lock,
    )
    return df


def peek_history_meta(
    ticker: str,
    period: str = "6mo",
    interval: str = "1d",
    *,
    nse_open: Optional[bool] = None,
    exp_day: Optional[date] = None,
    ttl: Optional[int] = None,
) -> Optional[Dict[str, Any]]:
    """Read metadata for a cached history entry without decoding frames or network calls."""
    _ensure_hydrated()
    symbol = normalize_yf_symbol(ticker)
    lookup_interval = "1h" if interval in ("2h", "4h") else interval
    key = (symbol, period, lookup_interval)
    now = time.monotonic()
    eff_nse_open = is_nse_open() if nse_open is None else bool(nse_open)
    eff_exp_day = expected_latest_trading_day() if exp_day is None else exp_day
    eff_ttl = ttl if ttl is not None else (300 if eff_nse_open else 1800)
    with _CACHE_LOCK:
        meta = _HISTORY_META.get(key)
        cached = _HISTORY_CACHE.get(key)
        if not meta:
            return None
        mono_ts = cached[0] if cached else float(meta.get("mono_ts") or now)
        age = round(max(0.0, now - mono_ts), 1)
        out = dict(meta)
        out["mono_ts"] = mono_ts
        out["symbol"] = symbol
        out["interval"] = interval
        out["age_seconds"] = age
        out["within_ttl"] = _is_meta_within_ttl(
            out,
            eff_ttl,
            now,
            respect_explicit_ttl=False,
            nse_open=eff_nse_open,
            exp_day=eff_exp_day,
            interval=interval,
        )
        out["is_stale_bar"] = is_bar_stale(
            out.get("latest_bar"),
            interval=interval,
            nse_open=eff_nse_open,
            exp_day=eff_exp_day,
        )
        return out


def prefetch_cached_histories(
    tickers: Iterable[str],
    period: str = "6mo",
    interval: str = "1d",
) -> dict[str, pd.DataFrame]:
    """Batch-load available cached OHLCV frames from L1 RAM / Redis L2 / SQLite L3 with zero network I/O.

    Also reuses cached longer-period frames (e.g. ``1h/6mo`` -> ``1h/3mo``, ``1d/5y`` -> ``1d/1y``)
    and resamples cached ``1h`` frames for ``2h``/``4h`` requests so large universes render immediately.
    """
    if interval in ("2h", "4h"):
        raw_map = prefetch_cached_histories(tickers, period=period, interval="1h")
        out: dict[str, pd.DataFrame] = {}
        for sym, df in raw_map.items():
            res = resample_nse_intraday(df, interval, include_forming=True)
            if not res.empty:
                out[sym] = res
        return out

    _ensure_hydrated()
    symbols = list(dict.fromkeys(normalize_yf_symbol(t) for t in tickers if t))
    if not symbols:
        return {}

    fallback_periods: list[str] = [period]
    if interval == "1h":
        for p in ("6mo", "1y", "3mo"):
            if p not in fallback_periods:
                fallback_periods.append(p)
    elif interval == "1d":
        for p in ("1y", "2y", "5y", "6mo"):
            if p not in fallback_periods:
                fallback_periods.append(p)

    results: dict[str, pd.DataFrame] = {}
    remaining = list(symbols)

    for cand_period in fallback_periods:
        if not remaining:
            break
        need_db_keys: list[tuple] = []
        still_missing: list[str] = []
        newly_loaded: list[str] = []
        with _CACHE_LOCK:
            for sym in remaining:
                key = (sym, cand_period, interval)
                cached = _HISTORY_CACHE.get(key)
                if cached and cached[1] is not None and not cached[1].empty:
                    _HISTORY_CACHE.move_to_end(key)
                    results[sym] = cached[1].copy()
                    newly_loaded.append(sym)
                elif key in _HISTORY_META:
                    need_db_keys.append(key)
                else:
                    still_missing.append(sym)
        if need_db_keys:
            db_frames = _load_batch_from_db(need_db_keys)
            with _CACHE_LOCK:
                for k in need_db_keys:
                    df = db_frames.get(k)
                    meta = _HISTORY_META.get(k)
                    if df is not None and not df.empty:
                        if k not in _HISTORY_CACHE:
                            _HISTORY_CACHE[k] = (
                                float((meta or {}).get("mono_ts") or time.monotonic()),
                                df,
                            )
                        results[k[0]] = df.copy()
                        newly_loaded.append(k[0])
                    else:
                        still_missing.append(k[0])
        # Trim longer fallback windows to requested bar count when reusing broader cache
        if cand_period != period and interval in ("1d", "1h") and newly_loaded:
            tail_bars = {"1mo": 25, "3mo": 70, "6mo": 135, "1y": 265}.get(period)
            if interval == "1h":
                tail_bars = {"1mo": 160, "3mo": 460, "6mo": 920, "1y": 1800}.get(period)
            if tail_bars:
                for sym in newly_loaded:
                    if len(results[sym]) > tail_bars:
                        results[sym] = results[sym].iloc[-tail_bars:].copy()
        remaining = still_missing

    return results


def prefetch_histories(
    tickers: Iterable[str],
    period: str = "6mo",
    interval: str = "1d",
    ttl_seconds: Optional[int] = None,
    max_workers: Optional[int] = None,
    force_refresh: bool = False,
) -> dict[str, pd.DataFrame]:
    """Batch-load SQLite L2/L3 first, then incrementally update tails or download missing tickers."""
    if interval in ("2h", "4h"):
        raw_map = prefetch_histories(
            tickers,
            period=period,
            interval="1h",
            ttl_seconds=ttl_seconds,
            max_workers=max_workers,
            force_refresh=force_refresh,
        )
        out: dict[str, pd.DataFrame] = {}
        for sym, df in raw_map.items():
            res = resample_nse_intraday(df, interval, include_forming=True)
            if not res.empty:
                out[sym] = res
        return out

    _ensure_hydrated()
    explicit_ttl = ttl_seconds is not None
    ttl: int = ttl_seconds if explicit_ttl and ttl_seconds is not None else _ttl_seconds()
    now = time.monotonic()
    symbols = [normalize_yf_symbol(t) for t in tickers if t]
    symbols = list(dict.fromkeys(symbols))
    if not symbols:
        return {}

    flight_key = (tuple(sorted(symbols)), period, interval, bool(force_refresh))
    is_leader = False
    inflight_entry: Optional[tuple[threading.Event, Optional[dict[str, pd.DataFrame]]]] = None
    with _PREFETCH_INFLIGHT_LOCK:
        existing = _PREFETCH_INFLIGHT.get(flight_key)
        if existing is not None:
            inflight_entry = existing
        else:
            ev = threading.Event()
            inflight_entry = (ev, None)
            _PREFETCH_INFLIGHT[flight_key] = inflight_entry
            is_leader = True

    if not is_leader and inflight_entry is not None:
        inflight_entry[0].wait(timeout=60.0)
        with _PREFETCH_INFLIGHT_LOCK:
            done_entry = _PREFETCH_INFLIGHT.get(flight_key)
        if done_entry and done_entry[1] is not None:
            return {k: v.copy() for k, v in done_entry[1].items()}

    results: dict[str, pd.DataFrame] = {}
    try:
        results = _prefetch_histories_impl(
            symbols=symbols,
            period=period,
            interval=interval,
            ttl=ttl,
            explicit_ttl=explicit_ttl,
            now=now,
            max_workers=max_workers,
            force_refresh=force_refresh,
        )
        return results
    finally:
        if is_leader and inflight_entry is not None:
            ev = inflight_entry[0]
            with _PREFETCH_INFLIGHT_LOCK:
                _PREFETCH_INFLIGHT[flight_key] = (ev, results)
            ev.set()
            with _PREFETCH_INFLIGHT_LOCK:
                _PREFETCH_INFLIGHT.pop(flight_key, None)


def _prefetch_histories_impl(
    *,
    symbols: list[str],
    period: str,
    interval: str,
    ttl: int,
    explicit_ttl: bool,
    now: float,
    max_workers: Optional[int],
    force_refresh: bool,
) -> dict[str, pd.DataFrame]:
    results: dict[str, pd.DataFrame] = {}
    need_db_keys: list[tuple] = []
    missing: list[str] = []
    batch_nse_open = is_nse_open()
    batch_exp_day = expected_latest_trading_day()

    with _CACHE_LOCK:
        for sym in symbols:
            key = (sym, period, interval)
            cached = _HISTORY_CACHE.get(key)
            meta_row = _HISTORY_META.get(key)
            if not force_refresh and cached:
                m_check = dict(meta_row or {})
                m_check["mono_ts"] = cached[0]
                if _is_meta_within_ttl(
                    m_check,
                    ttl,
                    now,
                    respect_explicit_ttl=explicit_ttl,
                    nse_open=batch_nse_open,
                    exp_day=batch_exp_day,
                    interval=interval,
                ):
                    _HISTORY_CACHE.move_to_end(key)
                    _STATS["hits"] += 1
                    results[sym] = cached[1].copy()
                    continue
            if not force_refresh and meta_row and _is_meta_within_ttl(
                meta_row,
                ttl,
                now,
                respect_explicit_ttl=explicit_ttl,
                nse_open=batch_nse_open,
                exp_day=batch_exp_day,
                interval=interval,
            ):
                need_db_keys.append(key)
            elif not force_refresh and _is_unavailable_cooled(sym, now):
                continue
            else:
                _STATS["misses"] += 1
                missing.append(sym)

    if need_db_keys:
        db_frames = _load_batch_from_db(need_db_keys)
        with _CACHE_LOCK:
            for k in need_db_keys:
                df = db_frames.get(k)
                meta = _HISTORY_META.get(k)
                if df is not None and not df.empty and meta:
                    _HISTORY_CACHE[k] = (float(meta["mono_ts"]), df)
                    _STATS["hits"] += 1
                    results[k[0]] = df.copy()
                else:
                    missing.append(k[0])

    if not missing:
        return results

    # Partition missing/expired symbols for incremental updates whenever sufficient history is cached
    base_frames: dict[str, pd.DataFrame] = {}
    can_incremental_period = (
        (interval == "1d" and period in ("6mo", "1y", "2y", "5y"))
        or (interval == "1h" and period in ("3mo", "6mo", "1y"))
    )
    min_base_bars = 180 if interval == "1d" else 100
    if can_incremental_period:
        need_base_db: list[tuple] = []
        with _CACHE_LOCK:
            for sym in missing:
                k = (sym, period, interval)
                cached = _HISTORY_CACHE.get(k)
                if cached and len(cached[1]) >= min_base_bars:
                    base_frames[sym] = cached[1].copy()
                else:
                    meta = _HISTORY_META.get(k)
                    if meta and int(meta.get("bars") or 0) >= min_base_bars:
                        need_base_db.append(k)
        if need_base_db:
            loaded_bases = _load_batch_from_db(need_base_db)
            for k, bdf in loaded_bases.items():
                if len(bdf) >= min_base_bars:
                    base_frames[k[0]] = bdf

    incremental_syms = [s for s in missing if s in base_frames]
    full_syms = [s for s in missing if s not in base_frames]

    dhan_enabled = False
    try:
        from backend.brokers.dhan import dhan_ready

        if force_refresh and not os.environ.get("PYTEST_CURRENT_TEST"):
            from backend.brokers.dhan_auth import ensure_dhan_ready

            dhan_enabled = bool(ensure_dhan_ready(max_age_hours=18.0))
        else:
            dhan_enabled = bool(dhan_ready())
    except Exception:
        dhan_enabled = False

    pending_db: list[tuple[tuple, pd.DataFrame, Dict[str, Any]]] = []
    ts = time.monotonic()

    def _extract_yf_subframes(dl_df: Any, chunk_syms: list[str]) -> dict[str, pd.DataFrame]:
        out_frames: dict[str, pd.DataFrame] = {}
        if dl_df is None or getattr(dl_df, "empty", True):
            return out_frames
        if len(chunk_syms) == 1:
            sym = chunk_syms[0]
            sub = _sanitize_ohlcv_df(dl_df.dropna(how="all"))
            if not sub.empty:
                out_frames[sym] = sub
        else:
            lvl0 = set(dl_df.columns.get_level_values(0)) if hasattr(dl_df.columns, "get_level_values") else set()
            for sym in chunk_syms:
                if sym in lvl0:
                    sub = _sanitize_ohlcv_df(dl_df[sym].dropna(how="all"))
                    if not sub.empty:
                        out_frames[sym] = sub
        return out_frames

    def _yf_download_chunked(
        syms_list: list[str],
        dl_period: str,
        dl_interval: str,
        chunk_size: int = 120,
    ) -> dict[str, pd.DataFrame]:
        extracted: dict[str, pd.DataFrame] = {}
        if not syms_list:
            return extracted
        threads_opt: Any = int(max_workers) if max_workers and max_workers > 0 else True
        chunks = [syms_list[i : i + chunk_size] for i in range(0, len(syms_list), chunk_size)]
        if len(chunks) == 1:
            try:
                dl = yf.download(
                    tickers=chunks[0],
                    period=dl_period,
                    interval=dl_interval,
                    group_by="ticker",
                    threads=threads_opt,
                    progress=False,
                )
                extracted.update(_extract_yf_subframes(dl, chunks[0]))
            except Exception:
                pass
            return extracted

        def _fetch_chunk(ch: list[str]) -> dict[str, pd.DataFrame]:
            dl = yf.download(
                tickers=ch,
                period=dl_period,
                interval=dl_interval,
                group_by="ticker",
                threads=threads_opt,
                progress=False,
            )
            return _extract_yf_subframes(dl, ch)

        try:
            with ThreadPoolExecutor(max_workers=min(4, len(chunks))) as ex:
                fut_map = {ex.submit(_fetch_chunk, ch): ch for ch in chunks}
                for fut in as_completed(fut_map, timeout=45.0):
                    try:
                        extracted.update(fut.result(timeout=40.0))
                    except Exception:
                        continue
        except Exception:
            pass
        return extracted

    # Step 1: Ultra-fast incremental update for cached >=180-bar daily or >=100-bar 1h symbols
    pending_lock = threading.Lock()
    if incremental_syms:
        unpatched_inc = list(incremental_syms)
        if dhan_enabled and interval in ("1d", "1h"):
            inc_map = {s: base_frames[s] for s in incremental_syms}
            patched = (
                overlay_dhan_live_quotes(inc_map)
                if interval == "1d"
                else overlay_dhan_live_quotes_intraday(inc_map)
            )
            for sym, patched_df in patched.items():
                k = (sym, period, interval)
                _store_cached(
                    k, ts, patched_df, source="dhan_quote", persist=False,
                    batch=pending_db, batch_lock=pending_lock,
                )
                results[sym] = patched_df
                _clear_unavailable(sym)
            unpatched_inc = [s for s in incremental_syms if s not in results]

        if unpatched_inc:
            delta_map = _yf_download_chunked(unpatched_inc, "5d", interval, chunk_size=120)
            max_r = 1400 if period == "5y" else (600 if period == "2y" else 320)
            for sym, sub in delta_map.items():
                merged = (
                    _merge_intraday_incremental_tail(base_frames[sym], sub)
                    if interval == "1h"
                    else _merge_incremental_tail(base_frames[sym], sub, max_rows=max_r)
                )
                if merged is None:
                    full_syms.append(sym)
                elif not merged.empty:
                    k = (sym, period, interval)
                    _store_cached(
                        k, ts, merged, source="yfinance_incremental", persist=False,
                        batch=pending_db, batch_lock=pending_lock,
                    )
                    results[sym] = merged
                    _clear_unavailable(sym)

    # Step 2: Full-period download for cold symbols or symbols flagged for >25% split divergence
    dhan_tried: set[str] = set()
    if full_syms:
        remaining_yf_syms = list(full_syms)
        if dhan_enabled and len(remaining_yf_syms) <= 25:
            # Small batches: probe first symbol via DhanHQ directly and fan out across 4 workers
            first_sym = remaining_yf_syms[0]
            dhan_tried.add(first_sym)
            try:
                df_first = get_history(
                    first_sym,
                    period=period,
                    interval=interval,
                    ttl_seconds=ttl,
                    force_refresh=True,
                    _persist_batch=pending_db,
                    _persist_lock=pending_lock,
                )
                if df_first is not None and not df_first.empty:
                    results[first_sym] = df_first
            except Exception:
                pass
            if dhan_ready():
                workers = min(4, max(1, int(max_workers or 4)))
                dhan_tried.update(remaining_yf_syms[1:])
                with ThreadPoolExecutor(max_workers=workers) as ex:
                    futs = {
                        ex.submit(
                            get_history,
                            sym,
                            period=period,
                            interval=interval,
                            ttl_seconds=ttl,
                            force_refresh=True,
                            _persist_batch=pending_db,
                            _persist_lock=pending_lock,
                        ): sym
                        for sym in remaining_yf_syms[1:]
                    }
                    for fut in as_completed(futs):
                        sym = futs[fut]
                        try:
                            df = fut.result()
                            if df is not None and not df.empty:
                                results[sym] = df
                        except Exception:
                            pass
                remaining_yf_syms = []
            else:
                dhan_enabled = False
                remaining_yf_syms = [s for s in remaining_yf_syms if s not in results]

        if remaining_yf_syms:
            downloaded_map = _yf_download_chunked(remaining_yf_syms, period, interval, chunk_size=120)
            ts_full = time.monotonic()
            for sym, sub in downloaded_map.items():
                k = (sym, period, interval)
                _store_cached(
                    k, ts_full, sub, source="yfinance", persist=False,
                    batch=pending_db, batch_lock=pending_lock,
                )
                results[sym] = sub
                _clear_unavailable(sym)

            # Large universes (>25 syms): use Dhan historical backfill selectively for Yahoo misses (<=40)
            missed_after_yf = [s for s in remaining_yf_syms if s not in results and s not in dhan_tried]
            if dhan_enabled and missed_after_yf and dhan_ready():
                backfill_syms = missed_after_yf[:40]
                dhan_tried.update(backfill_syms)
                workers = min(4, max(1, int(max_workers or 4)))
                with ThreadPoolExecutor(max_workers=workers) as ex:
                    futs = {
                        ex.submit(
                            get_history,
                            sym,
                            period=period,
                            interval=interval,
                            ttl_seconds=ttl,
                            force_refresh=True,
                            _persist_batch=pending_db,
                            _persist_lock=pending_lock,
                        ): sym
                        for sym in backfill_syms
                    }
                    for fut in as_completed(futs):
                        sym = futs[fut]
                        try:
                            df = fut.result()
                            if df is not None and not df.empty:
                                results[sym] = df
                        except Exception:
                            pass

    # Overlay latest Dhan quotes on newly fetched/merged frames whenever Dhan is configured (400/batch)
    if dhan_enabled and results and interval in ("1d", "1h"):
        need_live_overlay = {
            sym: df
            for sym, df in results.items()
            if (_HISTORY_META.get((sym, period, interval), {}).get("source") != "dhan_quote")
        }
        if need_live_overlay:
            patched_live = (
                overlay_dhan_live_quotes(need_live_overlay)
                if interval == "1d"
                else overlay_dhan_live_quotes_intraday(need_live_overlay)
            )
            ts_live = time.monotonic()
            for sym, p_df in patched_live.items():
                k = (sym, period, interval)
                _store_cached(
                    k, ts_live, p_df, source="dhan_quote", persist=False,
                    batch=pending_db, batch_lock=pending_lock,
                )
                results[sym] = p_df

    # Fallback individual fetch for remaining missing symbols (bounded & skipping already tried/cooled symbols)
    still_missing = [sym for sym in missing if sym not in results]
    if still_missing:
        for sym in list(still_missing):
            if sym in base_frames and not base_frames[sym].empty:
                results[sym] = base_frames[sym]
        retry_syms = [
            sym
            for sym in still_missing
            if sym not in results and sym not in dhan_tried and not _is_unavailable_cooled(sym, now)
        ][:40]
        if retry_syms:
            with ThreadPoolExecutor(max_workers=min(8, len(retry_syms))) as ex:
                futs = {
                    ex.submit(
                        get_history,
                        sym,
                        period=period,
                        interval=interval,
                        ttl_seconds=ttl,
                        force_refresh=True,
                        _persist_batch=pending_db,
                        _persist_lock=pending_lock,
                    ): sym
                    for sym in retry_syms
                }
                for fut in as_completed(futs):
                    sym = futs[fut]
                    try:
                        df = fut.result()
                        if df is not None and not df.empty:
                            results[sym] = df
                    except Exception:
                        pass

    if pending_db:
        deduped = list({item[0]: item for item in pending_db}.values())
        _persist_batch_to_db(deduped)

    return results


def refresh_universe_data(
    universe: str = "nifty100",
    period: str = "1y",
    force_refresh: bool = True,
    include_indices: bool = True,
    interval: str = "1d",
) -> Dict[str, Any]:
    """Pull fresh OHLCV data for ALL symbols in a universe and return coverage audit."""
    global _GLOBAL_LAST_REFRESH
    _ensure_hydrated()
    from backend.scanner import UNIVERSES
    from backend.universe_store import resolve_universe_tickers

    eff_interval = "1h" if interval in ("2h", "4h") else (interval or "1d")
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        try:
            from backend.brokers.dhan_auth import ensure_dhan_ready

            ensure_dhan_ready(max_age_hours=18.0)
        except Exception:
            pass

    tickers = list(resolve_universe_tickers(universe, base_universes=UNIVERSES, default_key="nifty100"))
    if include_indices and eff_interval == "1d":
        for idx in ("^NSEI", "^NSEBANK"):
            if idx not in tickers:
                tickers.append(idx)

    # Clear target period/universe keys if force_refresh so zero stale cache lingers
    prefetch_histories(tickers, period=period, interval=eff_interval, max_workers=8, force_refresh=force_refresh)

    now_utc = datetime.now(timezone.utc)
    now_ist = now_utc.astimezone(IST)
    batch_nse_open = is_nse_open()
    batch_exp_day = expected_latest_trading_day()
    batch_ttl = 300 if batch_nse_open else 1800
    expected_date = batch_exp_day.isoformat()

    symbol_rows: list[Dict[str, Any]] = []
    failed_symbols: list[str] = []
    stale_symbols: list[str] = []
    sources: Dict[str, int] = {}

    for t in tickers:
        sym = normalize_yf_symbol(t)
        meta = peek_history_meta(
            sym,
            period=period,
            interval=eff_interval,
            nse_open=batch_nse_open,
            exp_day=batch_exp_day,
            ttl=batch_ttl,
        )
        if not meta or meta.get("bars", 0) == 0:
            failed_symbols.append(t)
            symbol_rows.append(
                {
                    "ticker": t,
                    "symbol": sym,
                    "status": "missing",
                    "source": "none",
                    "fetched_at": None,
                    "fetched_at_ist": None,
                    "latest_bar": None,
                    "age_seconds": None,
                }
            )
            continue

        src = str(meta.get("source") or "yfinance")
        sources[src] = sources.get(src, 0) + 1
        stale = bool(meta.get("is_stale_bar"))
        if stale:
            stale_symbols.append(t)
        symbol_rows.append(
            {
                "ticker": t,
                "symbol": sym,
                "status": "stale" if stale else "fresh",
                "source": src,
                "fetched_at": meta.get("fetched_at"),
                "fetched_at_ist": meta.get("fetched_at_ist"),
                "latest_bar": meta.get("latest_bar"),
                "bars": meta.get("bars", 0),
                "age_seconds": meta.get("age_seconds"),
            }
        )

    report = {
        "universe": universe,
        "period": period,
        "interval": interval,
        "cache_interval": eff_interval,
        "force_refresh": force_refresh,
        "refreshed_at": now_utc.isoformat(),
        "refreshed_at_ist": now_ist.strftime("%Y-%m-%d %H:%M:%S IST"),
        "market_open": bool(is_nse_open()),
        "expected_trading_date": expected_date,
        "total_symbols": len(tickers),
        "refreshed_ok": len(tickers) - len(failed_symbols),
        "failed_count": len(failed_symbols),
        "failed_symbols": failed_symbols,
        "stale_count": len(stale_symbols),
        "stale_symbols": stale_symbols,
        "sources": sources,
        "symbols": symbol_rows,
    }
    compact_report = {k: v for k, v in report.items() if k != "symbols"}
    _LAST_BULK_REFRESH[f"{universe}:{period}:{eff_interval}"] = compact_report
    if eff_interval == "1d":
        _LAST_BULK_REFRESH[universe] = compact_report
        _GLOBAL_LAST_REFRESH = dict(compact_report)
    _persist_bulk_reports()
    if force_refresh:
        try:
            from backend.fast_store import fast_invalidate

            fast_invalidate("recommend:")
            fast_invalidate("daily_verdict")
        except Exception:
            pass
    return report


def get_data_freshness_report(
    universe: str = "nifty100",
    period: str = "1y",
    interval: str = "1d",
) -> Dict[str, Any]:
    """Return full transparency report: timestamps, cache stats, and per-symbol coverage."""
    _ensure_hydrated()
    from backend.scanner import UNIVERSES
    from backend.universe_store import resolve_universe_tickers

    eff_interval = "1h" if interval in ("2h", "4h") else (interval or "1d")
    tickers = list(resolve_universe_tickers(universe, base_universes=UNIVERSES, default_key="nifty100"))
    now_utc = datetime.now(timezone.utc)
    now_ist = now_utc.astimezone(IST)
    batch_nse_open = is_nse_open()
    batch_exp_day = expected_latest_trading_day()
    batch_ttl = 300 if batch_nse_open else 1800
    expected_date = batch_exp_day.isoformat()

    symbol_rows: list[Dict[str, Any]] = []
    fresh_count = 0
    stale_count = 0
    missing_count = 0
    expired_ttl_count = 0
    stale_list: list[str] = []
    missing_list: list[str] = []
    sources: Dict[str, int] = {}
    fetched_times: list[str] = []
    bar_dates: list[str] = []

    for t in tickers:
        sym = normalize_yf_symbol(t)
        meta = peek_history_meta(
            sym,
            period=period,
            interval=eff_interval,
            nse_open=batch_nse_open,
            exp_day=batch_exp_day,
            ttl=batch_ttl,
        )
        if not meta or meta.get("bars", 0) == 0:
            missing_count += 1
            missing_list.append(t)
            symbol_rows.append(
                {
                    "ticker": t,
                    "symbol": sym,
                    "status": "missing",
                    "source": "none",
                    "fetched_at": None,
                    "fetched_at_ist": None,
                    "latest_bar": None,
                    "age_seconds": None,
                    "within_ttl": False,
                }
            )
            continue

        src = str(meta.get("source") or "yfinance")
        sources[src] = sources.get(src, 0) + 1
        if meta.get("fetched_at"):
            fetched_times.append(str(meta["fetched_at"]))
        if meta.get("latest_bar"):
            bar_dates.append(str(meta["latest_bar"])[:10])

        within_ttl = bool(meta.get("within_ttl", True))
        if not within_ttl:
            expired_ttl_count += 1
        bar_stale = bool(meta.get("is_stale_bar"))
        if bar_stale:
            stale_count += 1
            stale_list.append(t)
            status = "stale"
        elif not within_ttl:
            stale_count += 1
            stale_list.append(t)
            status = "ttl_expired"
        else:
            fresh_count += 1
            status = "fresh"

        symbol_rows.append(
            {
                "ticker": t,
                "symbol": sym,
                "status": status,
                "source": src,
                "fetched_at": meta.get("fetched_at"),
                "fetched_at_ist": meta.get("fetched_at_ist"),
                "latest_bar": meta.get("latest_bar"),
                "bars": meta.get("bars", 0),
                "age_seconds": meta.get("age_seconds"),
                "within_ttl": within_ttl,
            }
        )

    all_fetched = [
        str(m.get("fetched_at"))
        for m in _HISTORY_META.values()
        if m.get("fetched_at")
    ]
    newest_cov_fetched = max(fetched_times) if fetched_times else None
    last_bulk = (
        _LAST_BULK_REFRESH.get(f"{universe}:{period}:{eff_interval}")
        or (_LAST_BULK_REFRESH.get(universe) if eff_interval == "1d" else None)
        or (_GLOBAL_LAST_REFRESH if eff_interval == "1d" else None)
    )
    bulk_iso = str((last_bulk or {}).get("refreshed_at") or "")
    effective_iso = newest_cov_fetched or bulk_iso or None
    if newest_cov_fetched and bulk_iso:
        effective_iso = max(newest_cov_fetched, bulk_iso)
    effective_ist = None
    if effective_iso:
        try:
            dt_eff = datetime.fromisoformat(effective_iso.replace("Z", "+00:00"))
            if dt_eff.tzinfo is None:
                dt_eff = dt_eff.replace(tzinfo=timezone.utc)
            effective_ist = dt_eff.astimezone(IST).strftime("%Y-%m-%d %H:%M:%S IST")
        except Exception:
            effective_ist = (last_bulk or {}).get("refreshed_at_ist")

    return {
        "server_time_utc": now_utc.isoformat(),
        "server_time_ist": now_ist.strftime("%Y-%m-%d %H:%M:%S IST"),
        "market_open": bool(is_nse_open()),
        "ttl_seconds": _ttl_seconds(),
        "expected_trading_date": expected_date,
        "interval": interval,
        "cache_interval": eff_interval,
        "effective_refreshed_at": effective_iso,
        "effective_refreshed_at_ist": effective_ist,
        "cache_stats": {
            **cache_stats(),
            "oldest_fetched_at": min(all_fetched) if all_fetched else None,
            "newest_fetched_at": max(all_fetched) if all_fetched else None,
        },
        "last_bulk_refresh": last_bulk,
        "universe_coverage": {
            "universe": universe,
            "period": period,
            "interval": eff_interval,
            "total_symbols": len(tickers),
            "cached_symbols": len(tickers) - missing_count,
            "fresh_symbols": fresh_count,
            "stale_symbols": stale_count,
            "expired_ttl_symbols": expired_ttl_count,
            "missing_symbols": missing_count,
            "oldest_fetched_at": min(fetched_times) if fetched_times else None,
            "newest_fetched_at": newest_cov_fetched,
            "oldest_bar_date": min(bar_dates) if bar_dates else None,
            "newest_bar_date": max(bar_dates) if bar_dates else None,
            "sources": sources,
            "stale_list": stale_list[:30],
            "missing_list": missing_list[:30],
            "symbols": symbol_rows,
        },
    }


def get_latest_price(ticker: str, force_refresh: bool = False) -> float:
    """Return latest close/market price from cache or 5d bar fetch."""
    df = get_history(ticker, period="5d", interval="1d", force_refresh=force_refresh)
    if df.empty:
        return 0.0
    try:
        val = float(df["Close"].iloc[-1])
        return val if math.isfinite(val) and val > 0 else 0.0
    except Exception:
        return 0.0


def cache_stats() -> dict[str, Any]:
    """Return bounded cache occupancy, hit/miss counters, and fast-store backend info."""
    fast_info: dict[str, Any] = {}
    try:
        from backend.fast_store import fast_backend_info

        fast_info = fast_backend_info()
    except Exception:
        pass
    with _CACHE_LOCK:
        total = _STATS["hits"] + _STATS["misses"]
        return {
            "entries": len(_HISTORY_CACHE),
            "meta_entries": len(_HISTORY_META),
            "max_entries": MAX_CACHE_ENTRIES,
            "hits": _STATS["hits"],
            "misses": _STATS["misses"],
            "evictions": _STATS["evictions"],
            "hit_rate_pct": round(_STATS["hits"] / total * 100, 1) if total else 0.0,
            "fast_store": fast_info,
        }


def clear_cache(clear_db: bool = False) -> None:
    """Clear all cached OHLCV frames and metadata (plus DB rows if clear_db=True)."""
    global _GLOBAL_LAST_REFRESH, _HYDRATED_DB_PATH
    with _CACHE_LOCK:
        _HISTORY_CACHE.clear()
        _HISTORY_META.clear()
        _LAST_BULK_REFRESH.clear()
        _UNAVAILABLE_COOLDOWN.clear()
        _TRANSIENT_BACKOFF.clear()
        _ACTIVE_UI_TARGETS.clear()
        _GLOBAL_LAST_REFRESH = None
        _HYDRATED_DB_PATH = None
        _STATS["hits"] = 0
        _STATS["misses"] = 0
        _STATS["evictions"] = 0
    try:
        from backend.fast_store import fast_invalidate

        fast_invalidate("")
    except Exception:
        pass
    if clear_db:
        try:
            from backend.db import ensure_db, get_db

            ensure_db()
            with get_db() as conn:
                conn.execute("DELETE FROM market_ohlcv_cache")
                conn.execute("DELETE FROM settings WHERE key = ?", (_BULK_SETTINGS_KEY,))
        except Exception:
            pass


def purge_universe_cache(universe: str) -> None:
    """Remove bulk refresh reports and active watch targets for a deleted custom universe."""
    global _GLOBAL_LAST_REFRESH
    key = (universe or "").strip().lower()
    if not key:
        return
    removed = False
    with _CACHE_LOCK:
        for k in [
            k
            for k in list(_LAST_BULK_REFRESH.keys())
            if str(k).strip().lower() == key or str(k).strip().lower().startswith(f"{key}:")
        ]:
            _LAST_BULK_REFRESH.pop(k, None)
            removed = True
        if _GLOBAL_LAST_REFRESH and str(_GLOBAL_LAST_REFRESH.get("universe") or "").strip().lower() == key:
            _GLOBAL_LAST_REFRESH = None
            if _LAST_BULK_REFRESH:
                newest = max(
                    _LAST_BULK_REFRESH.values(),
                    key=lambda r: str((r or {}).get("refreshed_at") or ""),
                    default=None,
                )
                if isinstance(newest, dict):
                    _GLOBAL_LAST_REFRESH = dict(newest)
            removed = True
        for tk in [tk for tk in list(_ACTIVE_UI_TARGETS.keys()) if str(tk[0]).strip().lower() == key]:
            _ACTIVE_UI_TARGETS.pop(tk, None)
    if removed:
        _persist_bulk_reports()


def _live_cache_worker() -> None:
    """Keep active auto-scanner + viewed UI universes/timeframes pre-warmed for live loads."""
    # Give uvicorn a few seconds after startup before doing background pulls
    if _LIVE_STOP.wait(timeout=5):
        return

    while not _LIVE_STOP.is_set():
        any_gap_remaining = False
        try:
            dhan_active = False
            try:
                from backend.brokers.dhan_auth import ensure_dhan_ready

                dhan_active = bool(ensure_dhan_ready(max_age_hours=18.0))
            except Exception:
                try:
                    from backend.brokers.dhan import dhan_ready

                    dhan_active = bool(dhan_ready())
                except Exception:
                    dhan_active = False

            from backend.auto_scanner import get_auto_scan_config

            cfg = get_auto_scan_config()
            active_universe = cfg.get("universe") or "nifty100"

            # Refresh both auto-scanner universe (1d) and any recently viewed UI (universe, period, interval)
            targets: list[tuple[str, str, str]] = [(active_universe, "1y", "1d")]
            for t_key in get_active_watch_targets():
                if t_key not in targets:
                    targets.append(t_key)

            refreshed_any = False
            for idx_target, (u, p, iv) in enumerate(targets):
                if _LIVE_STOP.is_set():
                    break
                cov = get_data_freshness_report(universe=u, period=p, interval=iv).get("universe_coverage", {})
                now_mono = time.monotonic()
                missing_list = [
                    s["ticker"]
                    for s in (cov.get("symbols") or [])
                    if s.get("status") in ("missing", "ttl_expired")
                    and not _is_unavailable_cooled(normalize_yf_symbol(s.get("ticker", "")), now_mono)
                ]
                stale_count = int(cov.get("stale_symbols") or 0)
                expired_count = int(cov.get("expired_ttl_symbols") or 0)

                if is_nse_open() or (dhan_active and (stale_count > 0 or expired_count > 0)):
                    refresh_universe_data(
                        universe=u,
                        period=p,
                        force_refresh=True,
                        include_indices=(idx_target == 0 and iv == "1d"),
                        interval=iv,
                    )
                    refreshed_any = True
                elif missing_list:
                    fetched = prefetch_histories(missing_list, period=p, interval=iv, max_workers=6, force_refresh=False)
                    for t in missing_list:
                        sym = normalize_yf_symbol(t)
                        if sym not in fetched and not _is_unavailable_cooled(sym):
                            _mark_transient_backoff(sym, 300.0)
                    if idx_target == 0:
                        get_history("^NSEI", period="5d")
                        get_history("^NSEBANK", period="5d")
                    refreshed_any = True
                elif idx_target == 0:
                    nifty_m = peek_history_meta("^NSEI", period="5d")
                    bank_m = peek_history_meta("^NSEBANK", period="5d")
                    force_idx = bool(
                        dhan_active
                        and (
                            not nifty_m
                            or nifty_m.get("is_stale_bar")
                            or not bank_m
                            or bank_m.get("is_stale_bar")
                        )
                    )
                    get_history("^NSEI", period="5d", force_refresh=force_idx)
                    get_history("^NSEBANK", period="5d", force_refresh=force_idx)

                after_cov = get_data_freshness_report(universe=u, period=p, interval=iv).get("universe_coverage", {})
                if int(after_cov.get("stale_symbols") or 0) > 0 or int(after_cov.get("missing_symbols") or 0) > 0:
                    any_gap_remaining = True

            # Pre-warm fast computed store atomically so Today / Recommendations / Verdict never hit empty caches
            if not _LIVE_STOP.is_set():
                try:
                    from backend.recommender import recommend
                    from backend.daily_verdict import compute_daily_verdict

                    recommend(active_universe, 2, force_refresh=refreshed_any)
                    for u, _p, iv in targets:
                        if u != active_universe or iv != "1d":
                            recommend(u, 2, force_refresh=refreshed_any, interval=("4h" if iv == "1h" else "1d"))
                    if active_universe != "nifty50" and all(u != "nifty50" for u, _, _ in targets):
                        recommend("nifty50", 2, force_refresh=refreshed_any)
                    compute_daily_verdict(force_refresh=refreshed_any)
                except Exception:
                    pass

            # Run ₹0-AI strategy forward-test cycle & live MTM updates automatically
            if not _LIVE_STOP.is_set():
                try:
                    from backend.forward_tester import (
                        get_forward_test_config,
                        run_forward_test_cycle,
                        update_open_forward_trades_mtm,
                    )

                    if is_nse_open() and get_forward_test_config().get("enabled"):
                        run_forward_test_cycle(force_refresh=False)
                    else:
                        update_open_forward_trades_mtm()
                except Exception:
                    pass

            # Keep paper_trades mark-to-market & horizon prices current automatically (no manual Sync LTP)
            if not _LIVE_STOP.is_set():
                try:
                    from backend.simulation import refresh_paper_trade_prices

                    refresh_paper_trade_prices()
                except Exception:
                    pass

            # Automatically refresh portfolio broker sync (when connected) & live prices (even without Kite login)
            if not _LIVE_STOP.is_set():
                try:
                    from backend.positions import auto_refresh_portfolio

                    auto_refresh_portfolio(force_prices=bool(is_nse_open()))
                except Exception:
                    pass
        except Exception:
            pass

        wait_sec = (15 if dhan_active else 45) if is_nse_open() else (60 if any_gap_remaining else 300)
        _LIVE_WAKE.clear()
        waited = 0
        while waited < wait_sec and not _LIVE_STOP.is_set() and not _LIVE_WAKE.is_set():
            step = min(5, wait_sec - waited)
            if _LIVE_STOP.wait(timeout=step):
                break
            waited += step


def start_live_cache_refresher() -> None:
    """Start non-blocking background live-cache refresher (skipped under pytest)."""
    global _LIVE_THREAD
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return
    with _LIVE_LOCK:
        if _LIVE_THREAD and _LIVE_THREAD.is_alive():
            return
        _LIVE_STOP.clear()
        _LIVE_WAKE.clear()
        _LIVE_THREAD = threading.Thread(
            target=_live_cache_worker,
            name="aquapro-live-cache",
            daemon=True,
        )
        _LIVE_THREAD.start()


def stop_live_cache_refresher() -> None:
    """Signal background live-cache worker to exit cleanly."""
    with _LIVE_LOCK:
        _LIVE_STOP.set()
        _LIVE_WAKE.set()
