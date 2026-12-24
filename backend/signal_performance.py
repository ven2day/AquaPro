"""Per-signal performance analyzer + auto-tuner.

Reads closed paper_trades, explodes the JSON `triggered_signals` array,
and computes per-signal-type win rate, average return, and a Wilson lower
bound for honest small-sample estimation.

Then suggests new weights for the recommender's DEFAULT_WEIGHTS dict so
the system can learn from its own track record.

Design choices:
- A trade with N signals contributes 1 observation to each signal type
  (multi-attribution — every signal present gets credit/blame).
- Win = pnl_5d_pct > 0 for LONG (BUY/STRONG BUY), < 0 for SHORT.
  We default to using `direction` if present; otherwise infer from signal.
- Suggested weight uses Wilson lower bound at 80% CI to avoid swinging
  on tiny samples. Sign of weight is preserved (a bullish signal stays
  bullish; if its win rate is bad, magnitude shrinks toward 0, but it
  doesn't flip to bearish).
"""

from __future__ import annotations

import json
import math
from typing import Optional

from backend.db import get_db, get_setting, set_setting


# Maps the human-readable signal `type` field to the recommender's
# DEFAULT_WEIGHTS key. Must stay in sync with backend/recommender.py.
SIGNAL_TYPE_TO_KEY = {
    "Gap Up (Filled)": "gap_up_filled",
    "Gap Up (Held)": "gap_up_filled",
    "Gap Up (Unfilled)": "gap_up_open",
    "Gap Up (Filled / Fade)": "gap_up_open",
    "Gap Down (Filled - Reversal)": "gap_down_filled",
    "Gap Down (Unfilled)": "gap_down_open",
    "Volume Spike (Bullish)": "volume_bullish",
    "Volume Spike (Bearish)": "volume_bearish",
    "Breakout (Volume Confirmed)": "breakout_vol_confirmed",
    "Breakout (Weak Volume)": "breakout_weak",
    "Breakdown Below Support": "breakdown_support",
    "Near Major Support": "near_support",
    "Near Major Resistance": "near_resistance",
    "RSI Oversold": "rsi_oversold",
    "RSI Overbought": "rsi_overbought",
    "Cyclical (Bullish Month)": "cyclical_bullish",
    "Cyclical (Bearish Month)": "cyclical_bearish",
    "Strong Uptrend": "uptrend_strong",
    "Positional Golden Stack": "golden_stack",
    "Strong Downtrend": "downtrend_strong",
    "Dhan News Catalyst (Bullish)": "dhan_news_bullish",
    "Dhan News Risk (Bearish)": "dhan_news_bearish",
    "Dhan Mover (Top Gainer + Volume Shocker)": "dhan_mover_bullish",
    "Dhan Mover (Volume Shocker)": "dhan_mover_bullish",
    "Dhan Mover (NSE Top Gainer)": "dhan_mover_bullish",
    "Dhan Mover (NSE Top Loser)": "dhan_mover_bearish",
    "Dhan F&O Long Buildup": "dhan_oi_long_buildup",
    "Dhan F&O Short Buildup": "dhan_oi_short_buildup",
    "Dhan 24-Tech Consensus (Bullish)": "dhan_tech_bullish",
    "Dhan 24-Tech Consensus (Bearish)": "dhan_tech_bearish",
    "Dhan Fundamental Quality": "dhan_fundamental_bullish",
    "Dhan Fundamental Caution": "dhan_fundamental_bearish",
    "CAS Auction Imbalance (BTST Bullish)": "dhan_cas_bullish",
    "CAS Auction Pressure (Bearish)": "dhan_cas_bearish",
}

# Minimum trades required before we'll suggest a weight change.
# Below this, we report stats but mark them as "insufficient data".
MIN_SAMPLE_SIZE = 10

# Settings key under which tuned weights are persisted (JSON dict).
TUNED_WEIGHTS_KEY = "recommender_tuned_weights"

# Settings key for conditional per-regime overrides (Tier 4.1)
# Shape: {"BULL": {"volume_bullish": 2.4, ...}, "BEAR": {...}, "SIDEWAYS": {...}, "HIGH_VOL": {...}}
REGIME_WEIGHTS_KEY = "recommender_regime_weights"


BACKTEST_BLEND_WEIGHT = 0.35
VALID_CALIBRATION_SOURCES = ("paper", "backtest", "blended")


def _normalize_source(source: Optional[str]) -> str:
    s = (source or "paper").strip().lower()
    return s if s in VALID_CALIBRATION_SOURCES else "paper"


def _wilson_lower_bound(wins: float, n: float, z: float = 1.28) -> float:
    """Wilson score lower bound at confidence z (1.28 = 80% CI).

    Accepts integer or effective weighted sample counts. Returns 0.0 for n<=0.
    """
    if n <= 0:
        return 0.0
    p = max(0.0, min(1.0, wins / n))
    denom = 1 + z * z / n
    center = p + z * z / (2 * n)
    margin = z * math.sqrt((p * (1 - p) + z * z / (4 * n)) / n)
    return max(0.0, (center - margin) / denom)


def _is_win_for_signal(signal_direction: str, stock_return_5d_pct: float) -> bool:
    """A bullish signal 'wins' when the stock goes up; bearish when it goes down.

    `direction` on signal is one of: BULLISH | BEARISH | FADE.
    FADE is a contrarian sell signal (e.g., unfilled gap that should fade).
    """
    if stock_return_5d_pct is None:
        return False
    d = (signal_direction or "").upper()
    if d == "BULLISH":
        return stock_return_5d_pct > 0
    if d in ("BEARISH", "FADE"):
        return stock_return_5d_pct < 0
    # Unknown direction — treat as neutral (never a win, but also doesn't count)
    return False


def _load_signal_observations(
    window_days: int,
    source: str = "paper",
    backtest_run_id: Optional[str] = None,
    require_regime: bool = False,
) -> tuple[list[dict], dict]:
    """Load unified trade rows from paper_trades and/or recommender_backtests.

    Each returned row has:
        src: "paper" | "backtest"
        weight: float (1.0 for paper/pure-backtest, 0.35 for backtest in blended mode)
        raw_stock_return_5d: float (un-signed stock % change over 5d)
        triggered: list[dict]
        regime: str | None
    """
    from backend.db import _migrate_paper_trades_columns, _migrate_recommender_backtests_columns, list_recommender_backtest_runs

    src = _normalize_source(source)
    _migrate_paper_trades_columns()
    _migrate_recommender_backtests_columns()

    observations: list[dict] = []
    paper_count = 0
    backtest_count = 0
    chosen_run_id: Optional[str] = backtest_run_id

    if src in ("paper", "blended"):
        regime_clause = "AND regime_at_entry IS NOT NULL" if require_regime else ""
        with get_db() as conn:
            p_rows = conn.execute(
                f"""
                SELECT direction, signal, pnl_5d_pct, triggered_signals, entry_date, regime_at_entry
                FROM paper_trades
                WHERE pnl_5d_pct IS NOT NULL
                  AND triggered_signals IS NOT NULL
                  {regime_clause}
                  AND entry_date >= date('now', '-{int(window_days)} days')
                """
            ).fetchall()
        for r in p_rows:
            try:
                triggered = json.loads(r["triggered_signals"]) if r["triggered_signals"] else []
            except Exception:
                triggered = []
            if not isinstance(triggered, list) or not triggered:
                continue
            pnl = r["pnl_5d_pct"]
            if pnl is None:
                continue
            trade_dir = (r["direction"] or "LONG").upper()
            raw_stock_ret = float(pnl) if trade_dir == "LONG" else -float(pnl)
            observations.append({
                "src": "paper",
                "weight": 1.0,
                "raw_stock_return_5d": raw_stock_ret,
                "triggered": triggered,
                "regime": r["regime_at_entry"],
            })
            paper_count += 1

    if src in ("backtest", "blended"):
        if not chosen_run_id:
            runs = list_recommender_backtest_runs()
            chosen_run_id = runs[0]["run_id"] if runs else None

        if chosen_run_id:
            # Ensure older backtest runs without triggered_signals / regime_at_entry are backfilled once from cache
            with get_db() as conn:
                missing = conn.execute(
                    """SELECT 1 FROM recommender_backtests
                       WHERE run_id = ? AND return_5d IS NOT NULL
                         AND (triggered_signals IS NULL OR regime_at_entry IS NULL)
                       LIMIT 1""",
                    (chosen_run_id,),
                ).fetchone()
            if missing:
                try:
                    from backend.simulation import backfill_backtest_metadata
                    backfill_backtest_metadata(run_id=chosen_run_id)
                except Exception as exc:
                    print(f"[SignalPerf] backtest backfill skipped: {exc!r}", flush=True)

            regime_clause = "AND regime_at_entry IS NOT NULL" if require_regime else ""
            with get_db() as conn:
                bt_rows = conn.execute(
                    f"""
                    SELECT signal, return_5d, triggered_signals, trade_date, regime_at_entry
                    FROM recommender_backtests
                    WHERE run_id = ?
                      AND return_5d IS NOT NULL
                      AND triggered_signals IS NOT NULL
                      {regime_clause}
                      AND substr(trade_date, 1, 10) >= date('now', '-{int(window_days)} days')
                    """,
                    (chosen_run_id,),
                ).fetchall()

            bt_weight = BACKTEST_BLEND_WEIGHT if src == "blended" else 1.0
            for r in bt_rows:
                try:
                    triggered = json.loads(r["triggered_signals"]) if r["triggered_signals"] else []
                except Exception:
                    triggered = []
                if not isinstance(triggered, list) or not triggered:
                    continue
                ret = r["return_5d"]
                if ret is None:
                    continue
                sig_str = (r["signal"] or "").upper()
                is_short_trade = "SELL" in sig_str
                raw_stock_ret = -float(ret) if is_short_trade else float(ret)
                observations.append({
                    "src": "backtest",
                    "weight": bt_weight,
                    "raw_stock_return_5d": raw_stock_ret,
                    "triggered": triggered,
                    "regime": r["regime_at_entry"],
                })
                backtest_count += 1

    meta = {
        "source": src,
        "backtest_run_id": chosen_run_id,
        "paper_trades_count": paper_count,
        "backtest_rows_count": backtest_count,
        "blend_backtest_weight": BACKTEST_BLEND_WEIGHT if src == "blended" else (1.0 if src == "backtest" else 0.0),
    }
    return observations, meta


def compute_signal_performance_by_regime(
    window_days: int = 180,
    source: str = "paper",
    backtest_run_id: Optional[str] = None,
) -> dict:
    """Per-signal win rate split by market regime at entry."""
    from backend.recommender import DEFAULT_WEIGHTS

    observations, meta = _load_signal_observations(
        window_days=window_days,
        source=source,
        backtest_run_id=backtest_run_id,
        require_regime=True,
    )

    REGIMES = ["BULL", "BEAR", "SIDEWAYS", "HIGH_VOL"]

    # signal_key -> regime -> {eff_wins, eff_n, raw_wins, raw_n, return_sum, label}
    agg: dict[str, dict[str, dict]] = {}
    tagged_count = 0

    for obs in observations:
        regime = obs["regime"]
        if regime not in REGIMES:
            continue
        tagged_count += 1
        raw_stock_ret = obs["raw_stock_return_5d"]
        w_sample = obs["weight"]

        seen_in_trade: set[str] = set()
        for sig in obs["triggered"]:
            if not isinstance(sig, dict):
                continue
            sig_type = sig.get("type")
            sig_dir = sig.get("direction")
            if not sig_type:
                continue
            key = SIGNAL_TYPE_TO_KEY.get(sig_type)
            if not key or key in seen_in_trade:
                continue
            seen_in_trade.add(key)

            sig_bucket = agg.setdefault(key, {})
            r_bucket = sig_bucket.setdefault(
                regime,
                {"eff_wins": 0.0, "eff_n": 0.0, "raw_wins": 0, "raw_n": 0, "return_sum": 0.0, "label": sig_type},
            )
            won = _is_win_for_signal(sig_dir, raw_stock_ret)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            aligned_ret = raw_stock_ret if (sig_dir or "").upper() == "BULLISH" else -raw_stock_ret
            r_bucket["eff_n"] += w_sample
            r_bucket["raw_n"] += 1
            r_bucket["return_sum"] += aligned_ret * w_sample
            if won:
                r_bucket["eff_wins"] += w_sample
                r_bucket["raw_wins"] += 1

    out_signals = []
    for key, default_w in DEFAULT_WEIGHTS.items():
        sig_bucket = agg.get(key, {})
        label = (next(iter(sig_bucket.values()))["label"]
                 if sig_bucket else _key_to_label(key))
        by_regime = {}
        win_rates_with_n = []  # for spread calc — only regimes with raw_n>=5
        total_n = 0
        for regime in REGIMES:
            r = sig_bucket.get(regime)
            if not r or r["raw_n"] == 0:
                by_regime[regime] = {"n": 0, "wins": 0, "eff_n": 0.0, "eff_wins": 0.0, "win_rate": None,
                                     "avg_return_5d_pct": None}
                continue
            n = r["raw_n"]
            eff_n = r["eff_n"]
            total_n += n
            avg_ret = r["return_sum"] / eff_n if eff_n > 0 else 0.0
            wr = r["eff_wins"] / eff_n if eff_n > 0 else 0.0
            by_regime[regime] = {
                "n": n,
                "wins": r["raw_wins"],
                "eff_n": round(eff_n, 2),
                "eff_wins": round(r["eff_wins"], 2),
                "win_rate": round(wr, 3),
                "avg_return_5d_pct": round(avg_ret, 3),
            }
            if n >= 5:
                win_rates_with_n.append(wr)

        if len(win_rates_with_n) >= 2:
            spread = round(max(win_rates_with_n) - min(win_rates_with_n), 3)
            is_dependent = spread > 0.20
        else:
            spread = None
            is_dependent = False

        if total_n == 0:
            continue

        out_signals.append({
            "signal_type": label,
            "weight_key": key,
            "current_weight": round(default_w, 2),
            "total_n": total_n,
            "by_regime": by_regime,
            "regime_spread": spread,
            "is_regime_dependent": is_dependent,
        })

    out_signals.sort(key=lambda s: (-(s["regime_spread"] or 0), -s["total_n"]))  # type: ignore[operator]  # TODO: fix pre-existing mypy error

    return {
        "lookback_days": window_days,
        "regimes": REGIMES,
        "by_signal": out_signals,
        "total_tagged_trades": tagged_count,
        **meta,
    }


def compute_signal_performance(
    window_days: int = 90,
    source: str = "paper",
    backtest_run_id: Optional[str] = None,
) -> dict:
    """Aggregate per-signal stats over closed paper_trades and/or recommender_backtests."""
    from backend.recommender import DEFAULT_WEIGHTS

    observations, meta = _load_signal_observations(
        window_days=window_days,
        source=source,
        backtest_run_id=backtest_run_id,
        require_regime=False,
    )

    total_closed = len(observations)

    # signal_key -> weighted & raw aggregates
    agg: dict[str, dict] = {}

    for obs in observations:
        raw_stock_ret = obs["raw_stock_return_5d"]
        w_sample = obs["weight"]
        is_paper = obs["src"] == "paper"

        seen_types_in_trade: set[str] = set()
        for sig in obs["triggered"]:
            if not isinstance(sig, dict):
                continue
            sig_type = sig.get("type")
            sig_dir = sig.get("direction")
            if not sig_type:
                continue
            key = SIGNAL_TYPE_TO_KEY.get(sig_type)
            if not key or key in seen_types_in_trade:
                continue
            seen_types_in_trade.add(key)

            bucket = agg.setdefault(
                key,
                {
                    "eff_wins": 0.0,
                    "eff_n": 0.0,
                    "wins": 0,
                    "losses": 0,
                    "n": 0,
                    "paper_n": 0,
                    "backtest_n": 0,
                    "return_sum": 0.0,
                    "label": sig_type,
                },
            )
            won = _is_win_for_signal(sig_dir, raw_stock_ret)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            aligned_ret = raw_stock_ret if (sig_dir or "").upper() == "BULLISH" else -raw_stock_ret
            bucket["eff_n"] += w_sample
            bucket["n"] += 1
            if is_paper:
                bucket["paper_n"] += 1
            else:
                bucket["backtest_n"] += 1
            bucket["return_sum"] += aligned_ret * w_sample
            if won:
                bucket["eff_wins"] += w_sample
                bucket["wins"] += 1
            else:
                bucket["losses"] += 1

    # Build per-signal report
    out_signals = []
    for key, default_w in DEFAULT_WEIGHTS.items():
        bucket = agg.get(key)  # type: ignore[assignment]  # TODO: fix pre-existing mypy error
        label = bucket["label"] if bucket else _key_to_label(key)
        n = bucket["n"] if bucket else 0
        eff_n = bucket["eff_n"] if bucket else 0.0
        eff_wins = bucket["eff_wins"] if bucket else 0.0
        wins = bucket["wins"] if bucket else 0
        losses = bucket["losses"] if bucket else 0
        avg_ret = (bucket["return_sum"] / eff_n) if (bucket and eff_n > 0) else 0.0
        win_rate = (eff_wins / eff_n) if eff_n > 0 else 0.0
        wilson = _wilson_lower_bound(eff_wins, eff_n)

        if n < MIN_SAMPLE_SIZE:
            suggested = default_w
            verdict = "INSUFFICIENT_DATA"
        else:
            suggested = _suggest_weight(default_w, wilson)
            delta = suggested - default_w
            if abs(delta) < 0.25:
                verdict = "KEEP"
            elif delta > 0 and default_w >= 0:
                verdict = "TUNE_UP"
            elif delta < 0 and default_w >= 0:
                verdict = "TUNE_DOWN"
            elif delta < 0 and default_w < 0:
                verdict = "TUNE_UP"
            else:
                verdict = "TUNE_DOWN"

        out_signals.append({
            "signal_type": label,
            "weight_key": key,
            "current_weight": round(default_w, 2),
            "n": n,
            "paper_n": bucket["paper_n"] if bucket else 0,
            "backtest_n": bucket["backtest_n"] if bucket else 0,
            "effective_n": round(eff_n, 1),
            "wins": wins,
            "losses": losses,
            "win_rate": round(win_rate, 3),
            "wilson_lower_80": round(wilson, 3),
            "avg_return_5d_pct": round(avg_ret, 3),
            "suggested_weight": round(suggested, 2),
            "delta": round(suggested - default_w, 2),
            "verdict": verdict,
        })

    # Sort: most-observed signals first, then by absolute delta
    out_signals.sort(key=lambda s: (-s["n"], -abs(s["delta"])))  # type: ignore[arg-type, operator]  # TODO: fix pre-existing mypy error

    return {
        "lookback_days": window_days,
        "total_closed_trades": total_closed,
        "min_sample_size": MIN_SAMPLE_SIZE,
        **meta,
        "signals": out_signals,
    }


def _suggest_weight(current: float, wilson_lower: float) -> float:
    """Map Wilson lower-bound win rate to a suggested weight.

    Logic:
    - Baseline win rate is 0.50. If wilson > 0.50 the signal is *honestly* good.
    - Scale magnitude by (wilson - 0.30) / 0.20 so wilson=0.50 → 1.0x current
      and wilson=0.70 → 2.0x current.
    - Preserve sign of current weight (bullish stays bullish).
    - Clip magnitude to [0.0, 3.5] to avoid runaway.
    """
    if current == 0:
        return 0.0
    sign = 1 if current > 0 else -1
    magnitude = abs(current)
    # Scaling: wilson=0.30 → 0x, 0.50 → 1x, 0.70 → 2x, capped at 0..2.5
    scale = (wilson_lower - 0.30) / 0.20
    scale = max(0.0, min(2.5, scale))
    new_mag = magnitude * scale
    new_mag = max(0.0, min(3.5, new_mag))
    return round(sign * new_mag, 2)


_EXTRA_KEY_LABELS = {
    "golden_stack": "Golden Stack (20>50>200 SMA)",
}


def _key_to_label(key: str) -> str:
    """Best-effort reverse lookup for display when no trades hit this signal yet."""
    if key in _EXTRA_KEY_LABELS:
        return _EXTRA_KEY_LABELS[key]
    for label, k in SIGNAL_TYPE_TO_KEY.items():
        if k == key:
            return label
    return " ".join(w.capitalize() for w in key.split("_"))


# --- Tuned weight persistence ---

def get_tuned_weights() -> dict[str, float]:
    """Return user-applied weight overrides from settings, or empty dict."""
    raw = get_setting(TUNED_WEIGHTS_KEY)
    if not raw:
        return {}
    try:
        d = json.loads(raw)
        if isinstance(d, dict):
            return {k: float(v) for k, v in d.items()}
    except Exception:
        pass
    return {}


def _invalidate_signal_caches() -> None:
    try:
        from backend.fast_store import fast_invalidate
        fast_invalidate("recommend:")
        fast_invalidate("daily_verdict:")
    except Exception:
        pass


def apply_tuned_weights(
    window_days: int = 90,
    only_keys: Optional[list[str]] = None,
    source: str = "paper",
    backtest_run_id: Optional[str] = None,
) -> dict:
    """Compute signal performance and persist suggested weights to settings."""
    perf = compute_signal_performance(
        window_days=window_days,
        source=source,
        backtest_run_id=backtest_run_id,
    )
    new_weights = get_tuned_weights()  # start from existing overrides
    applied = []
    for s in perf["signals"]:
        if s["verdict"] == "INSUFFICIENT_DATA":
            continue
        if only_keys is not None and s["weight_key"] not in only_keys:
            continue
        cur_live = float(new_weights.get(s["weight_key"], s["current_weight"]))
        if abs(float(s["suggested_weight"]) - cur_live) < 0.05:
            continue
        new_weights[s["weight_key"]] = s["suggested_weight"]
        applied.append({
            "key": s["weight_key"],
            "from": s["current_weight"],
            "to": s["suggested_weight"],
            "delta": s["delta"],
            "n": s["n"],
            "win_rate": s["win_rate"],
        })

    set_setting(TUNED_WEIGHTS_KEY, json.dumps(new_weights))
    _invalidate_signal_caches()
    return {"applied": applied, "active_overrides": new_weights, "source": perf.get("source")}


def reset_tuned_weights() -> None:
    """Clear all weight overrides — recommender falls back to DEFAULT_WEIGHTS."""
    set_setting(TUNED_WEIGHTS_KEY, None)
    _invalidate_signal_caches()


def get_active_weights() -> dict[str, float]:
    """Return DEFAULT_WEIGHTS merged with any user-applied tuned overrides."""
    from backend.recommender import DEFAULT_WEIGHTS
    merged = dict(DEFAULT_WEIGHTS)
    merged.update(get_tuned_weights())
    return merged


# --- Conditional per-regime weights (Tier 4.1) ---

MIN_SAMPLE_PER_REGIME = 5
REGIME_OVERRIDE_THRESHOLD = 0.10


def compute_regime_conditional_weights(
    window_days: int = 180,
    source: str = "paper",
    backtest_run_id: Optional[str] = None,
) -> dict:
    """For each signal × regime, suggest a regime-specific weight."""
    perf = compute_signal_performance_by_regime(
        window_days=window_days,
        source=source,
        backtest_run_id=backtest_run_id,
    )

    out_by_regime: dict[str, dict] = {}
    summary: dict[str, dict] = {}
    base_tuned = get_tuned_weights()

    for sig in perf["by_signal"]:
        key = sig["weight_key"]
        base_weight = base_tuned.get(key, sig["current_weight"])

        for regime, stats in sig["by_regime"].items():
            n = stats.get("n", 0)
            if n < MIN_SAMPLE_PER_REGIME:
                continue
            eff_n = float(stats.get("eff_n", n) or n)
            eff_wins = float(stats.get("eff_wins", stats.get("wins", 0)) or 0)
            wins = stats.get("wins", 0)
            wilson = _wilson_lower_bound(eff_wins, eff_n)
            wr = stats.get("win_rate", 0) or 0

            if abs(wilson - 0.5) < REGIME_OVERRIDE_THRESHOLD:
                continue

            suggested = _suggest_weight(base_weight, wilson)
            delta = suggested - base_weight
            if abs(delta) < 0.25:
                continue

            verdict = "OVERRIDE_UP" if delta > 0 and base_weight >= 0 else \
                      "OVERRIDE_DOWN" if delta < 0 and base_weight >= 0 else \
                      "OVERRIDE_DOWN" if delta > 0 and base_weight < 0 else \
                      "OVERRIDE_UP"

            out_by_regime.setdefault(regime, {})[key] = {
                "current": round(base_weight, 2),
                "suggested": round(suggested, 2),
                "delta": round(delta, 2),
                "n": n,
                "wins": wins,
                "win_rate": round(wr, 3),
                "wilson_lower_80": round(wilson, 3),
                "avg_return_5d_pct": stats.get("avg_return_5d_pct"),
                "verdict": verdict,
            }

    for regime in ("BULL", "BEAR", "SIDEWAYS", "HIGH_VOL"):
        regime_overrides = out_by_regime.get(regime, {})
        summary[regime] = {
            "override_count": len(regime_overrides),
        }

    return {
        "lookback_days": window_days,
        "min_sample_per_regime": MIN_SAMPLE_PER_REGIME,
        "source": perf.get("source"),
        "backtest_run_id": perf.get("backtest_run_id"),
        "by_regime": out_by_regime,
        "summary": summary,
    }


def get_regime_weights() -> dict[str, dict[str, float]]:
    """Load persisted per-regime weight overrides from settings."""
    raw = get_setting(REGIME_WEIGHTS_KEY)
    if not raw:
        return {}
    try:
        d = json.loads(raw)
        if isinstance(d, dict):
            return {regime: {k: float(v) for k, v in (overrides or {}).items()}
                    for regime, overrides in d.items()}
    except Exception:
        pass
    return {}


def apply_regime_weights(
    window_days: int = 180,
    only_regimes: Optional[list[str]] = None,
    source: str = "paper",
    backtest_run_id: Optional[str] = None,
) -> dict:
    """Compute conditional regime weights and persist them to settings."""
    suggestions = compute_regime_conditional_weights(
        window_days=window_days,
        source=source,
        backtest_run_id=backtest_run_id,
    )
    new_regime_weights = get_regime_weights()
    applied_per_regime: dict[str, list] = {}

    for regime, overrides in suggestions["by_regime"].items():
        if only_regimes is not None and regime not in only_regimes:
            continue
        applied_per_regime[regime] = []
        regime_dict = new_regime_weights.setdefault(regime, {})
        for key, info in overrides.items():
            cur_r = regime_dict.get(key)
            if cur_r is not None and abs(float(info["suggested"]) - float(cur_r)) < 0.05:
                continue
            regime_dict[key] = info["suggested"]
            applied_per_regime[regime].append({
                "key": key, "to": info["suggested"], "delta": info["delta"],
                "n": info["n"], "win_rate": info["win_rate"],
            })

    set_setting(REGIME_WEIGHTS_KEY, json.dumps(new_regime_weights))
    _invalidate_signal_caches()
    return {
        "applied": applied_per_regime,
        "active_regime_weights": new_regime_weights,
        "source": suggestions.get("source"),
    }


def reset_regime_weights() -> None:
    """Clear all per-regime overrides — falls back to base tuned weights."""
    set_setting(REGIME_WEIGHTS_KEY, None)
    _invalidate_signal_caches()


def get_active_weights_for_regime(regime: Optional[str]) -> dict[str, float]:
    """Resolve the full weight dict for a given regime.

    Layered merge: DEFAULT_WEIGHTS -> base tuned -> regime overrides.
    If `regime` is None or unknown, returns the base tuned dict (no regime layer).
    """
    from backend.recommender import DEFAULT_WEIGHTS
    merged = dict(DEFAULT_WEIGHTS)
    merged.update(get_tuned_weights())
    if regime:
        regime_overrides = get_regime_weights().get(regime, {})
        merged.update(regime_overrides)
    return merged
