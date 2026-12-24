"""Daily Trading Verdict — synthesizes all filters into a single trade-or-skip decision.

Combines:
1. FII/DII flow bias
2. Today's calendar events (RBI, Fed, Budget, expiry)
3. Sector concentration risk
4. Quick recommendation count (how many high-conviction setups exist)

Outputs one of:
- GREEN ("TRADE"): aggressive day, multiple setups available
- YELLOW ("SELECTIVE"): caution, only HIGH conviction trades
- RED ("STAND DOWN"): too risky, skip or paper trade only

This is the "what should I actually do today" answer that ties everything together.
"""

from datetime import date
import threading
import time

_VERDICT_LOCKS_GUARD = threading.Lock()
_VERDICT_LOCKS: dict[str, threading.Lock] = {}
_VERDICT_MEM_LOCK = threading.Lock()
_VERDICT_MEM_CACHE: dict[str, tuple[float, dict]] = {}


def _verdict_ttl_seconds() -> int:
    try:
        from backend.market_cache import is_nse_open

        return 300 if is_nse_open() else 3600
    except Exception:
        return 1800


def _mem_get_verdict(cache_key: str) -> dict | None:
    now_m = time.monotonic()
    with _VERDICT_MEM_LOCK:
        hit = _VERDICT_MEM_CACHE.get(cache_key)
        if hit and now_m < hit[0]:
            return hit[1]
        if hit:
            _VERDICT_MEM_CACHE.pop(cache_key, None)
    return None


def _mem_set_verdict(cache_key: str, payload: dict, ttl_seconds: float) -> None:
    exp = time.monotonic() + max(5.0, float(ttl_seconds))
    with _VERDICT_MEM_LOCK:
        _VERDICT_MEM_CACHE[cache_key] = (exp, payload)
        if len(_VERDICT_MEM_CACHE) > 32:
            oldest = min(_VERDICT_MEM_CACHE, key=lambda k: _VERDICT_MEM_CACHE[k][0])
            _VERDICT_MEM_CACHE.pop(oldest, None)


def _get_verdict_lock(key: str) -> threading.Lock:
    with _VERDICT_LOCKS_GUARD:
        lock = _VERDICT_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _VERDICT_LOCKS[key] = lock
        return lock


def compute_daily_verdict(force_refresh: bool = False, universe: str = "nifty100") -> dict:
    """Synthesize all market filters into a single actionable verdict."""
    from backend.fast_store import fast_get, fast_set
    from backend.market_cache import _ttl_seconds
    import backend.recommender as rec_mod

    universe_key = (universe or "nifty100").strip().lower()
    universe_label = (
        "NIFTY 100 + My CSV"
        if universe_key == "nifty100_plus_csv"
        else f"NIFTY {universe_key[5:]}"
        if universe_key.startswith("nifty") and universe_key[5:].isdigit()
        else universe_key.upper()
    )
    cache_key = f"daily_verdict:{universe_key}"

    real_mc = getattr(rec_mod.get_history, "__module__", "") == "backend.market_cache"
    if real_mc and not force_refresh:
        mem_hit = _mem_get_verdict(cache_key)
        if isinstance(mem_hit, dict) and mem_hit.get("verdict"):
            return mem_hit
        cached = fast_get(cache_key)
        if isinstance(cached, dict) and cached.get("verdict"):
            _mem_set_verdict(cache_key, cached, _verdict_ttl_seconds())
            return cached

    with _get_verdict_lock(cache_key):
        if real_mc and not force_refresh:
            mem_hit = _mem_get_verdict(cache_key)
            if isinstance(mem_hit, dict) and mem_hit.get("verdict"):
                return mem_hit
            cached = fast_get(cache_key)
            if isinstance(cached, dict) and cached.get("verdict"):
                _mem_set_verdict(cache_key, cached, _verdict_ttl_seconds())
                return cached
        return _compute_daily_verdict_uncached(universe_key, universe_label, cache_key, real_mc)


def _compute_daily_verdict_uncached(universe_key: str, universe_label: str, cache_key: str, real_mc: bool) -> dict:
    from backend.fast_store import fast_set
    from backend.market_cache import _ttl_seconds

    caution_flags = []
    favorable_flags = []
    filter_results = {}

    # === 1. FII/DII Flow ===
    try:
        from backend.fii_dii import get_market_bias
        bias = get_market_bias()
        filter_results["fii_dii"] = bias

        if bias["bias"] == "BEARISH" and bias["confidence"] == "HIGH":
            caution_flags.append(f"FIIs heavily selling ({bias.get('today_fii_net', 0):,.0f} Cr)")
        elif bias["bias"] == "BEARISH":
            caution_flags.append("FIIs net sellers")
        elif bias["bias"] == "BULLISH" and bias["confidence"] == "HIGH":
            favorable_flags.append(f"FIIs heavily buying (+{bias.get('today_fii_net', 0):,.0f} Cr)")
        elif bias["bias"] == "BULLISH":
            favorable_flags.append("FIIs net buyers")
        elif bias["bias"] == "MIXED":
            fii_v = bias.get("today_fii_net")
            dii_v = bias.get("today_dii_net")
            if fii_v is not None and dii_v is not None and (float(fii_v) + float(dii_v)) >= 200.0:
                favorable_flags.append(f"DII buying absorbed FII selling (+₹{float(fii_v) + float(dii_v):,.0f} Cr net)")
            else:
                caution_flags.append("FII/DII flows are conflicting")
    except Exception:
        filter_results["fii_dii"] = None  # type: ignore[assignment]  # TODO: fix pre-existing mypy error

    # === 2. Calendar / Events ===
    try:
        from backend.calendar_data import get_today_events, get_market_events_in_range
        from datetime import timedelta
        today = date.today()
        next_3_days = get_market_events_in_range(today, today + timedelta(days=3))
        filter_results["events"] = next_3_days  # type: ignore[assignment]  # TODO: fix pre-existing mypy error

        for e in next_3_days:
            e_date = date.fromisoformat(e["date"])
            days_until = (e_date - today).days

            if e["type"] == "BUDGET" and days_until <= 1:
                caution_flags.append(f"Union Budget in {days_until} day{'s' if days_until != 1 else ''}")
            elif e["type"] == "RBI_POLICY":
                if days_until == 0:
                    caution_flags.append("RBI Policy decision TODAY")
                elif days_until == 1:
                    caution_flags.append("RBI Policy tomorrow")
            elif e["type"] == "FOMC":
                if days_until == 0:
                    caution_flags.append("Fed FOMC decision TODAY")
                elif days_until <= 2:
                    caution_flags.append(f"Fed FOMC in {days_until} day{'s' if days_until != 1 else ''}")
            elif e["type"] == "FNO_EXPIRY" and days_until == 0:
                caution_flags.append("F&O monthly expiry TODAY")
    except Exception:
        filter_results["events"] = None  # type: ignore[assignment]  # TODO: fix pre-existing mypy error

    # === 3. Sector Concentration ===
    try:
        from backend.concentration import get_concentration_summary
        conc = get_concentration_summary()
        filter_results["concentration"] = conc

        if conc["risk_level"] == "HIGH":
            caution_flags.append(f"Portfolio over-concentrated in {', '.join(conc.get('concentrated_sectors', []))}")
        elif conc["risk_level"] == "MEDIUM":
            caution_flags.append("Portfolio approaching sector limit")
    except Exception:
        filter_results["concentration"] = None  # type: ignore[assignment]  # TODO: fix pre-existing mypy error

    # === 4. Quick scan: how many HIGH-conviction setups exist in the selected universe? ===
    high_conviction_count = 0
    try:
        from backend.recommender import recommend
        recs = recommend(universe=universe_key, min_signals=2)
        filter_results["recommendation_counts"] = {
            "strong_buys": len(recs["strong_buys"]),
            "buys": len(recs["buys"]),
            "sells": len(recs["sells"]),
        }
        # Count STRONG BUYs with HIGH confidence
        for r in recs["strong_buys"]:
            if r.get("confidence") == "HIGH":
                high_conviction_count += 1

        if high_conviction_count >= 3:
            favorable_flags.append(f"{high_conviction_count} HIGH-conviction setups in {universe_label}")
        elif high_conviction_count == 0 and len(recs.get("buys") or []) < 5:
            caution_flags.append(f"No HIGH-conviction setups in {universe_label}")
    except Exception as e:
        print(f"[Daily Verdict] Recommender check failed: {e}", flush=True)
        filter_results["recommendation_counts"] = None  # type: ignore[assignment]  # TODO: fix pre-existing mypy error

    # === DECISION LOGIC ===
    caution_count = len(caution_flags)
    favorable_count = len(favorable_flags)

    if caution_count >= 3:
        verdict = "RED"
        label = "STAND DOWN"
        action = "Skip the day or paper trade only. Too many risk factors aligned."
        position_size = 0.0
        max_trades = 0
        min_conviction = "HIGH"
    elif caution_count >= 2:
        verdict = "RED"
        label = "STAND DOWN"
        action = "Don't open new positions. Manage existing trades only."
        position_size = 0.0
        max_trades = 0
        min_conviction = "HIGH"
    elif caution_count == 1 and favorable_count == 0:
        verdict = "YELLOW"
        label = "SELECTIVE"
        action = "Trade only HIGH conviction setups. Reduce position size to 50%."
        position_size = 0.5
        max_trades = 2
        min_conviction = "HIGH"
    elif caution_count == 1 and favorable_count >= 1:
        verdict = "YELLOW"
        label = "SELECTIVE"
        action = "Mixed signals. HIGH conviction trades only at 75% size."
        position_size = 0.75
        max_trades = 3
        min_conviction = "HIGH"
    elif favorable_count >= 2:
        verdict = "GREEN"
        label = "TRADE"
        action = "Aggressive day. Take multiple setups with full position sizing."
        position_size = 1.0
        max_trades = 5
        min_conviction = "MEDIUM"
    elif favorable_count == 1:
        verdict = "GREEN"
        label = "TRADE"
        action = "Favorable conditions. Trade normally with disciplined size."
        position_size = 1.0
        max_trades = 4
        min_conviction = "MEDIUM"
    else:
        verdict = "YELLOW"
        label = "SELECTIVE"
        action = "Quiet day, no clear edge. Trade only the best setups."
        position_size = 0.75
        max_trades = 2
        min_conviction = "HIGH"

    # Build reasoning
    reasoning_parts = []
    if caution_flags:
        reasoning_parts.append(f"Caution: {' · '.join(caution_flags)}")
    if favorable_flags:
        reasoning_parts.append(f"Favorable: {' · '.join(favorable_flags)}")
    if not reasoning_parts:
        reasoning_parts.append("Market conditions are neutral")

    reasoning = ". ".join(reasoning_parts)

    verdict_payload = {
        "verdict": verdict,
        "label": label,
        "action": action,
        "universe": universe_key,
        "caution_flags": caution_flags,
        "favorable_flags": favorable_flags,
        "recommended_position_size_pct": position_size,
        "max_trades_today": max_trades,
        "min_conviction_required": min_conviction,
        "reasoning": reasoning,
        "filter_results": filter_results,
        "computed_at": date.today().strftime("%Y-%m-%d"),
    }
    if real_mc:
        ttl_s = _verdict_ttl_seconds()
        _mem_set_verdict(cache_key, verdict_payload, float(ttl_s))
        try:
            fast_set(cache_key, verdict_payload, ttl_seconds=ttl_s)
        except Exception:
            pass
    return verdict_payload
