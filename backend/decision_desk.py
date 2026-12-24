"""Single Canonical 4-Gate Decision Engine for AquaPro.

Unifies all independent signal sources into ONE honest verdict per symbol so
every page (Desk, Signals, Predict, Sectors, Holdings, Lab) agrees:

1. Gate 1 — Safety & Breakdown Risk (falling-knife / Guard block -> AVOID)
2. Gate 2 — Honest 3-Family Consensus (ML Forecast + Structure/OB/S-R + Trend/Composite)
   Balanced mode: >=2/3 families agree with ZERO opposing family; conflicts -> CONFLICT.
3. Gate 3 — Entry Location (never chase extended tops -> WAIT_PULLBACK)
4. Gate 4 — Risk/Reward (>=1.5x to T1 with concrete Entry/SL/T1/T2/Qty)

All verdicts compute in <300ms warm (zero AI cost).
"""

from __future__ import annotations

import math
import threading
import time
from typing import Any, Optional

from tradingagents.utils.ticker import normalize_ticker

_BOARD_LOCK = threading.Lock()
_BOARD_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_ITEMS_CACHE: dict[str, tuple[float, dict[str, dict[str, Any]]]] = {}
_CACHE_TTL_OPEN_S = 20.0
_CACHE_TTL_CLOSED_S = 120.0

ACTION_LABELS: dict[str, str] = {
    "STRONG_BUY": "STRONG BUY",
    "BUY": "BUY NOW",
    "WAIT_PULLBACK": "WAIT DIP",
    "CONFLICT": "CONFLICT",
    "AVOID": "AVOID",
    "SELL": "SELL / EXIT",
    "WAIT": "WAIT",
}

HOLDING_ACTION_ORDER: dict[str, int] = {
    "EXIT": 0,
    "SELL": 0,
    "AVOID": 1,
    "TRIM": 2,
    "WATCH": 3,
    "ADD": 4,
    "HOLD": 5,
}


def _clean_sym(raw: str) -> str:
    s = str(raw or "").strip().upper()
    for sfx in (".NS", ".BO", "-EQ", "-BE"):
        if s.endswith(sfx):
            s = s[: -len(sfx)]
    return s


def _safe_float(v: Any, default: Optional[float] = None) -> Optional[float]:
    try:
        f = float(v)
        return f if math.isfinite(f) else default
    except Exception:
        return default


def _cache_ttl() -> float:
    try:
        from backend.market_cache import is_nse_open

        return _CACHE_TTL_OPEN_S if is_nse_open() else _CACHE_TTL_CLOSED_S
    except Exception:
        return 60.0


def _mem_get(key: str) -> Optional[dict[str, Any]]:
    now_m = time.monotonic()
    with _BOARD_LOCK:
        hit = _BOARD_CACHE.get(key)
        if hit and now_m < hit[0]:
            return hit[1]
        if hit:
            _BOARD_CACHE.pop(key, None)
    return None


def _mem_set(key: str, payload: dict[str, Any], full_items: Optional[dict[str, dict[str, Any]]] = None) -> None:
    exp = time.monotonic() + _cache_ttl()
    with _BOARD_LOCK:
        _BOARD_CACHE[key] = (exp, payload)
        if full_items is not None:
            _ITEMS_CACHE[key] = (exp, full_items)
        if len(_BOARD_CACHE) > 24:
            oldest = min(_BOARD_CACHE, key=lambda k: _BOARD_CACHE[k][0])
            _BOARD_CACHE.pop(oldest, None)
            _ITEMS_CACHE.pop(oldest, None)


def _mem_get_item(key: str, clean_symbol: str) -> Optional[dict[str, Any]]:
    now_m = time.monotonic()
    with _BOARD_LOCK:
        hit = _ITEMS_CACHE.get(key)
        if hit and now_m < hit[0]:
            return hit[1].get(clean_symbol)
        if hit:
            _ITEMS_CACHE.pop(key, None)
    return None


def clear_decision_cache() -> None:
    with _BOARD_LOCK:
        _BOARD_CACHE.clear()
        _ITEMS_CACHE.clear()


def _evaluate_one_symbol(
    symbol: str,
    *,
    budget: float,
    rec_item: Optional[dict[str, Any]] = None,
    sr_item: Optional[dict[str, Any]] = None,
    ml_pred: Optional[dict[str, Any]] = None,
    holding: Optional[dict[str, Any]] = None,
    market_verdict: str = "YELLOW",
) -> dict[str, Any]:
    """Compute the canonical 4-gate decision for one NSE/BSE equity."""
    clean = _clean_sym(symbol)
    price = (
        _safe_float((sr_item or {}).get("price"))
        or _safe_float((rec_item or {}).get("price"))
        or _safe_float((holding or {}).get("last_price"))
        or 0.0
    )
    chg_pct = (
        _safe_float((sr_item or {}).get("chg_pct"))
        if sr_item and sr_item.get("chg_pct") is not None
        else _safe_float((rec_item or {}).get("change_pct"))
    )
    sector = str((sr_item or {}).get("sector") or (rec_item or {}).get("sector") or "").strip()
    name = str((sr_item or {}).get("name") or (rec_item or {}).get("name") or clean).strip()

    # ── Collect Breakdown Risk & Extension from S/R and Recommender ──
    sr_knife = (sr_item or {}).get("breakdown_risk") or {}
    sr_knife_level = (
        str(sr_knife.get("grade") or sr_knife.get("level") or "").upper()
        if isinstance(sr_knife, dict)
        else str(sr_knife).upper()
    )
    sr_knife_score = _safe_float(sr_knife.get("score"), 0.0) if isinstance(sr_knife, dict) else 0.0
    rec_knife = (rec_item or {}).get("breakdown_risk") or {}
    rec_knife_level = (
        str(rec_knife.get("grade") or rec_knife.get("level") or "").upper()
        if isinstance(rec_knife, dict)
        else str(rec_knife).upper()
    )
    rec_knife_score = _safe_float(rec_knife.get("score"), 0.0) if isinstance(rec_knife, dict) else 0.0
    rec_dir_raw = str((rec_item or {}).get("direction") or "").upper()
    sr_entry_timing = str((sr_item or {}).get("entry_timing") or "").upper()
    sr_ext = (sr_item or {}).get("extension") or {}
    sr_ext_blocked = bool(sr_ext.get("is_extended")) if isinstance(sr_ext, dict) else False
    sr_dist_s1 = _safe_float((sr_item or {}).get("dist_s1_pct"))
    sr_is_bottom = bool((sr_item or {}).get("is_bottom_support") or (sr_item or {}).get("is_confirmed_bottom"))
    sr_is_pullback = bool((sr_item or {}).get("is_pullback_buy"))
    sr_verdict = str((sr_item or {}).get("verdict") or "").upper()
    sr_buy_score = _safe_float((sr_item or {}).get("buy_score"), 0.0) or 0.0
    sr_turnaround = (sr_item or {}).get("turnaround") or {}
    sr_turn_confirmed = bool(sr_turnaround.get("confirmed")) if isinstance(sr_turnaround, dict) else False
    sr_turn_label = str(sr_turnaround.get("label") or "").upper() if isinstance(sr_turnaround, dict) else ""

    # ── Family 1: ML / Quantitative Forecast (LightGBM v2 OOS) ──
    ml_vote = "WAIT"
    ml_reason = "No LightGBM v2 forecast cached"
    p10 = _safe_float((ml_pred or {}).get("prob_up_10d"))
    p20 = _safe_float((ml_pred or {}).get("prob_up_20d"))
    p5 = _safe_float((ml_pred or {}).get("prob_up_5d"))
    exp_r = _safe_float((ml_pred or {}).get("expected_r"))
    if p10 is not None:
        if p10 >= 55.0:
            ml_vote = "BULL"
            ml_reason = f"LightGBM 10D UP {p10:.1f}%" + (f" · 20D {p20:.1f}%" if p20 is not None else "")
        elif p10 <= 45.0:
            ml_vote = "BEAR"
            ml_reason = f"LightGBM 10D DOWN {100.0 - p10:.1f}%" + (f" (UP {p10:.1f}%)" if p10 is not None else "")
        else:
            ml_vote = "WAIT"
            ml_reason = f"LightGBM neutral ({p10:.1f}% UP 10D)"

    # ── Family 2: Structure / Price Action (S/R Floor + Institutional Order Block) ──
    rec_ob = (rec_item or {}).get("order_block")
    sr_bull_ob = (sr_item or {}).get("best_bull_ob")
    ob = rec_ob if isinstance(rec_ob, dict) else (sr_bull_ob if isinstance(sr_bull_ob, dict) else None)
    ob_invalid = bool((ob or {}).get("invalidated")) if isinstance(ob, dict) else False
    ob_side = ""
    if isinstance(ob, dict) and not ob_invalid:
        raw_side = str(ob.get("side") or "").upper()
        if raw_side in ("BULL", "BEAR"):
            ob_side = raw_side
        elif ob.get("dir") in (1, "1", "BULL"):
            ob_side = "BULL"
        elif ob.get("dir") in (-1, "-1", "BEAR"):
            ob_side = "BEAR"
        elif ob.get("bull") is True:
            ob_side = "BULL"
        elif ob.get("bull") is False:
            ob_side = "BEAR"
        elif ob is sr_bull_ob:
            ob_side = "BULL"
    ob_status = str((ob or {}).get("status") or "").upper() if isinstance(ob, dict) else ""
    ob_dist = _safe_float((ob or {}).get("dist_pct")) if isinstance(ob, dict) else None
    ob_near = ob_status == "IN_ZONE" or (ob_dist is None or abs(ob_dist) <= 4.0)
    ob_bull = ob_side == "BULL" and ob_near and ob_status in ("UNTESTED", "IN_ZONE", "ACTIVE", "TOUCHED", "RETESTED_HELD", "")
    ob_bear = ob_side == "BEAR" and ob_near and ob_status in ("UNTESTED", "IN_ZONE", "ACTIVE", "TOUCHED", "RETESTED_HELD", "")
    struct_bull_pts = 0
    struct_bear_pts = 0
    struct_notes: list[str] = []
    if sr_is_bottom or sr_verdict in ("BUY_NOW", "NEAR_SUPPORT") or sr_buy_score >= 62.0:
        struct_bull_pts += 1
        if sr_dist_s1 is not None:
            struct_notes.append(f"{sr_dist_s1:.1f}% above S1")
        else:
            struct_notes.append("Near Support floor")
    if sr_is_pullback or sr_turn_confirmed or sr_turn_label in ("CONFIRMED", "REVERSING", "TURN_UP"):
        struct_bull_pts += 1
        struct_notes.append("Turnaround / pullback")
    if ob_bull:
        struct_bull_pts += 1
        struct_notes.append(f"Bull OB ({ob_status or 'ACTIVE'})")
    if ob_bear:
        struct_bear_pts += 2
        struct_notes.append(f"Bear OB ({ob_status or 'ACTIVE'})")
    if sr_knife_level in ("FALLING_KNIFE", "HIGH", "SEVERE", "CRITICAL") or rec_knife_level in ("FALLING_KNIFE", "HIGH", "SEVERE", "CRITICAL"):
        struct_bear_pts += 1
        struct_notes.append("Support cracking")

    if struct_bull_pts >= 1 and struct_bear_pts == 0:
        struct_vote = "BULL"
        struct_reason = " · ".join(struct_notes) or "Support / OB bullish"
    elif struct_bear_pts >= 1 and struct_bull_pts == 0:
        struct_vote = "BEAR"
        struct_reason = " · ".join(struct_notes) or "Bear OB / broken floor"
    elif struct_bull_pts >= 1 and struct_bear_pts >= 1:
        struct_vote = "WAIT"
        struct_reason = "Mixed structure: " + " · ".join(struct_notes)
    else:
        struct_vote = "WAIT"
        struct_reason = (
            f"{sr_dist_s1:.1f}% above S1 (no floor trigger)" if sr_dist_s1 is not None else "Mid-range — no clean S/R or OB"
        )

    # ── Family 3: Trend & Composite Momentum (Recommender + Sector) ──
    rec_dir = str((rec_item or {}).get("direction") or "").upper()
    rec_score = _safe_float((rec_item or {}).get("score"), 0.0) or 0.0
    sec_quad = str((sr_item or {}).get("sector_quadrant") or "").upper()
    if rec_dir in ("STRONG BUY", "BUY") or rec_score >= 2.0:
        trend_vote = "BULL"
        trend_reason = f"Composite {rec_dir or 'BUY'} (score {rec_score:+.1f})"
    elif rec_dir in ("STRONG SELL", "SELL") or rec_score <= -2.0:
        trend_vote = "BEAR"
        trend_reason = f"Composite {rec_dir or 'SELL'} (score {rec_score:+.1f})"
    else:
        trend_vote = "WAIT"
        trend_reason = f"Composite neutral (score {rec_score:+.1f})" if rec_item else "No active composite signal"
    if sec_quad in ("LEADING", "IMPROVING") and trend_vote == "BULL":
        trend_reason += f" · Sector {sec_quad.title()}"

    families = [
        {"id": "ml", "name": "ML Forecast", "vote": ml_vote, "reason": ml_reason},
        {"id": "structure", "name": "Price Action (S/R + OB)", "vote": struct_vote, "reason": struct_reason},
        {"id": "trend", "name": "Trend & Composite", "vote": trend_vote, "reason": trend_reason},
    ]
    bull_fams = sum(1 for f in families if f["vote"] == "BULL")
    bear_fams = sum(1 for f in families if f["vote"] == "BEAR")
    has_conflict = bull_fams >= 1 and bear_fams >= 1

    # ── Single Canonical Execution Plan (coherent source + realistic swing SL floor) ──
    sr_tp = (sr_item or {}).get("trade_plan") or {}
    rec_tp = (rec_item or {}).get("trade_plan") or {}

    def _valid_long_plan(tp: dict[str, Any], e_key: str) -> tuple[Optional[float], Optional[float], Optional[float], Optional[float]]:
        e = _safe_float(tp.get(e_key)) or price
        s = _safe_float(tp.get("stop_loss")) or _safe_float(tp.get("ob_stop_loss"))
        t = _safe_float(tp.get("target_1"))
        t_2 = _safe_float(tp.get("target_2"))
        if e and s and t and e > s > 0 and t > e and (e - s) >= e * 0.015:
            return e, s, t, t_2
        return None, None, None, None

    entry, sl, t1, t2 = _valid_long_plan(rec_tp, "entry_limit")
    if entry is None:
        entry, sl, t1, t2 = _valid_long_plan(sr_tp, "entry")
    if entry is None:
        entry = _safe_float(sr_tp.get("entry")) or _safe_float(rec_tp.get("entry_limit")) or price
        sl = (
            _safe_float(rec_tp.get("stop_loss"))
            or _safe_float(rec_tp.get("ob_stop_loss"))
            or _safe_float(sr_tp.get("stop_loss"))
            or _safe_float((ml_pred or {}).get("stop_price"))
        )
        t1 = (
            _safe_float(rec_tp.get("target_1"))
            or _safe_float(sr_tp.get("target_1"))
            or _safe_float((ml_pred or {}).get("target_price"))
        )
        t2 = _safe_float(rec_tp.get("target_2")) or _safe_float(sr_tp.get("target_2"))
        if entry and bear_fams < 2 and (sl is None or sl >= entry or (entry - sl) < entry * 0.015):
            sl = round(entry * 0.96, 2)
        if entry and t1 and t1 <= entry and bear_fams < 2:
            t1 = round(entry * 1.075, 2)

    rr_ratio: Optional[float] = None
    if entry and sl and t1 and entry > sl > 0 and t1 > entry:
        rr_ratio = round((t1 - entry) / (entry - sl), 2)
    else:
        rr_ratio = _safe_float(sr_tp.get("rr_ratio")) or _safe_float(rec_tp.get("rr_ratio"))

    risk_per_share = (entry - sl) if (entry and sl and entry > sl) else None
    qty_for_budget = int(budget // entry) if (entry and entry > 0) else 0
    max_risk_inr = round(qty_for_budget * risk_per_share, 0) if (risk_per_share and qty_for_budget > 0) else None
    est_profit_t1_inr = round(qty_for_budget * (t1 - entry), 0) if (t1 and entry and t1 > entry and qty_for_budget > 0) else None

    # ── 4 Strict Gates ──
    # Gate 1: Safety / Breakdown Risk
    knife_blocked = (
        sr_entry_timing == "FALLING_KNIFE"
        or rec_dir_raw == "AVOID_KNIFE"
        or sr_knife_level in ("FALLING_KNIFE", "HIGH", "SEVERE", "CRITICAL")
        or rec_knife_level in ("FALLING_KNIFE", "HIGH", "SEVERE", "CRITICAL")
        or (sr_knife_score or 0.0) >= 60.0
        or (rec_knife_score or 0.0) >= 60.0
    )
    g1_ok = not knife_blocked
    g1_detail = (
        "Breakdown / falling-knife risk — do not catch"
        if knife_blocked
        else ("Watch dip risk" if sr_knife_level in ("WATCH", "MODERATE") or rec_knife_level in ("WATCH", "MODERATE") else "Safety clear")
    )

    # Gate 2: Honest Family Consensus (Balanced: >=2/3 families agree, 0 opposing)
    g2_bull = bull_fams >= 2 and bear_fams == 0
    g2_bear = bear_fams >= 2 and bull_fams == 0
    g2_ok = g2_bull
    if has_conflict:
        g2_detail = f"Conflict ({bull_fams} BULL vs {bear_fams} BEAR)"
    elif g2_bull:
        g2_detail = f"{bull_fams}/3 families bullish, 0 bearish"
    elif g2_bear:
        g2_detail = f"{bear_fams}/3 families bearish, 0 bullish"
    else:
        g2_detail = f"Weak alignment ({bull_fams}/3 bull · {bear_fams}/3 bear)"

    # Gate 3: Entry Location (don't chase extended tops!)
    extended = (
        sr_ext_blocked
        or sr_entry_timing == "WAIT_PULLBACK"
        or (sr_dist_s1 is not None and sr_dist_s1 > 7.5 and not sr_is_bottom and not sr_is_pullback)
    )
    g3_ok = not extended
    g3_detail = (
        f"Extended ({sr_dist_s1:.1f}% above S1) — wait for pullback"
        if (extended and sr_dist_s1 is not None)
        else ("Extended above support — wait for dip" if extended else "Healthy entry zone near support / turn")
    )

    # Gate 4: Risk / Reward >= 1.5
    rr_min = 1.8 if bull_fams == 3 else 1.5
    g4_ok = rr_ratio is not None and rr_ratio >= rr_min
    g4_detail = (
        f"R:R {rr_ratio:.2f} (meets ≥{rr_min:.1f})"
        if g4_ok and rr_ratio is not None
        else (f"R:R {rr_ratio:.2f} < {rr_min:.1f} min" if rr_ratio is not None else "Missing SL/T1 risk plan")
    )

    gates = [
        {"id": "safety", "label": "Safety / No Knife", "passed": g1_ok, "detail": g1_detail},
        {"id": "consensus", "label": "Family Consensus", "passed": g2_ok, "detail": g2_detail},
        {"id": "location", "label": "Entry Location", "passed": g3_ok, "detail": g3_detail},
        {"id": "rr", "label": "Reward : Risk", "passed": g4_ok, "detail": g4_detail},
    ]
    gates_passed = sum(1 for g in gates if g["passed"])

    # ── Single Final Action & Honest Conviction ──
    if knife_blocked:
        action = "AVOID"
        conviction = 18
        summary = f"AVOID — {g1_detail}."
    elif has_conflict:
        action = "CONFLICT"
        conviction = 32
        summary = f"CONFLICT — {g2_detail}. Skip until engines agree."
    elif g2_bear:
        action = "SELL"
        conviction = min(88, 55 + bear_fams * 10)
        summary = f"SELL / EXIT — {bear_fams}/3 families bearish ({', '.join(f['name'] for f in families if f['vote'] == 'BEAR')})."
    elif g2_bull and not g3_ok:
        action = "WAIT_PULLBACK"
        conviction = 50
        summary = f"Bullish ({bull_fams}/3) but extended — {g3_detail}."
    elif g2_bull and not g4_ok:
        action = "WAIT"
        conviction = 46
        summary = f"Bullish ({bull_fams}/3) but weak payoff — {g4_detail}."
    elif g2_bull and g1_ok and g3_ok and g4_ok:
        is_strong = bull_fams == 3 and (rr_ratio or 0.0) >= 1.8 and market_verdict != "RED"
        action = "STRONG_BUY" if is_strong else "BUY"
        base_c = 66 if is_strong else 56
        if sr_is_bottom:
            base_c += 6
        if ob_bull:
            base_c += 5
        if p10 is not None and p10 >= 60.0:
            base_c += 5
        if (rr_ratio or 0.0) >= 2.2:
            base_c += 4
        if market_verdict == "RED":
            base_c -= 10
        conviction = int(max(52, min(92, base_c)))
        drivers = [f["name"] for f in families if f["vote"] == "BULL"]
        summary = f"{ACTION_LABELS[action]} — {bull_fams}/3 aligned ({', '.join(drivers)}), R:R {rr_ratio:.2f}."
    else:
        action = "WAIT"
        conviction = 38 + bull_fams * 5
        summary = f"WAIT — {g2_detail}."

    # ── Holding-Specific Action Overlay (for stocks user actually owns!) ──
    holding_info: Optional[dict[str, Any]] = None
    if holding:
        qty_h = _safe_float(holding.get("quantity"), 0.0) or 0.0
        avg_h = _safe_float(holding.get("average_price"), 0.0) or 0.0
        pnl_pct_h = _safe_float(holding.get("pnl_pct"))
        pnl_h = _safe_float(holding.get("pnl"))
        if action in ("SELL", "AVOID") or (pnl_pct_h is not None and pnl_pct_h <= -10.0):
            h_action = "EXIT" if (action == "AVOID" or (pnl_pct_h is not None and pnl_pct_h <= -10.0)) else "TRIM"
            h_reason = (
                f"Hard loss alert ({pnl_pct_h:.1f}%) — protect capital."
                if (pnl_pct_h is not None and pnl_pct_h <= -10.0)
                else summary
            )
        elif action == "CONFLICT":
            h_action = "WATCH"
            h_reason = "Models disagree — hold stop tight, do not add."
        elif action in ("STRONG_BUY", "BUY"):
            h_action = "ADD"
            h_reason = f"All 4 gates pass — safe to hold or add on plan (R:R {rr_ratio:.2f})."
        elif action == "WAIT_PULLBACK":
            h_action = "HOLD"
            h_reason = "Uptrend extended — trail stop & avoid chasing."
        else:
            h_action = "HOLD"
            h_reason = "No exit trigger; monitor support."

        holding_info = {
            "source": str(holding.get("source") or "manual").upper(),
            "quantity": int(round(qty_h)),
            "average_price": round(avg_h, 2),
            "current_value": round(_safe_float(holding.get("current_value"), 0.0) or 0.0, 2),
            "pnl": round(pnl_h, 2) if pnl_h is not None else None,
            "pnl_pct": round(pnl_pct_h, 2) if pnl_pct_h is not None else None,
            "holding_action": h_action,
            "holding_reason": h_reason,
        }

    return {
        "ticker": clean,
        "name": name,
        "sector": sector,
        "price": round(price, 2),
        "change_pct": round(chg_pct, 2) if chg_pct is not None else None,
        "action": action,
        "action_label": ACTION_LABELS[action],
        "conviction_pct": conviction,
        "gates_passed": gates_passed,
        "gates_total": 4,
        "gates": gates,
        "bull_families": bull_fams,
        "bear_families": bear_fams,
        "has_conflict": has_conflict,
        "families": families,
        "summary": summary,
        "trade_plan": {
            "entry": round(entry, 2) if entry else None,
            "stop_loss": round(sl, 2) if sl else None,
            "target_1": round(t1, 2) if t1 else None,
            "target_2": round(t2, 2) if t2 else None,
            "rr_ratio": rr_ratio,
            "qty_for_budget": qty_for_budget,
            "max_risk_inr": max_risk_inr,
            "est_profit_t1_inr": est_profit_t1_inr,
        },
        "ml_10d_up_pct": round(p10, 1) if p10 is not None else None,
        "ml_expected_r": exp_r,
        "dist_s1_pct": round(sr_dist_s1, 1) if sr_dist_s1 is not None else None,
        "is_bottom_support": sr_is_bottom,
        "sr_buy_score": round(sr_buy_score, 0),
        "holding": holding_info,
    }


def _collect_ml_preds_for_symbols(tickers: list[str]) -> dict[str, dict[str, Any]]:
    """Fast zero-network batch LightGBM v2 predictions over cached 1Y daily frames."""
    from backend.market_cache import get_cached_history_only
    from backend.swing_ml import predict_batch_ml_v2

    arrays_by_sym: dict[str, tuple[Any, Any, Any, Any, list[str]]] = {}
    for t in tickers:
        try:
            sym = normalize_ticker(t)
        except Exception:
            continue
        df = get_cached_history_only(sym, period="1y", interval="1d")
        if df is None or df.empty or len(df) < 65:
            continue
        clean = df.dropna(subset=["High", "Low", "Close"])
        if len(clean) < 65:
            continue
        vols = clean["Volume"].fillna(0).to_numpy(dtype=float) if "Volume" in clean.columns else [0.0] * len(clean)
        dates = [idx.strftime("%Y-%m-%d") if hasattr(idx, "strftime") else str(idx)[:10] for idx in clean.index]
        arrays_by_sym[sym] = (
            clean["High"].to_numpy(dtype=float),
            clean["Low"].to_numpy(dtype=float),
            clean["Close"].to_numpy(dtype=float),
            vols,
            dates,
        )
    if not arrays_by_sym:
        return {}
    try:
        preds = predict_batch_ml_v2(arrays_by_sym)
        return {_clean_sym(k): v for k, v in preds.items()}
    except Exception:
        return {}


def build_decision_board(
    universe: str = "unified",
    *,
    budget: float = 50000.0,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Build the single canonical Decision Desk payload for Home & cross-page sync."""
    from backend.calendar_data import get_upcoming_events
    from backend.daily_verdict import compute_daily_verdict
    from backend.fii_dii import get_market_bias
    from backend.market_regime import get_current_regime
    from backend.positions import get_positions_view
    from backend.recommender import recommend
    from backend.sr_scanner import scan_universe_support_resistance

    u_key = (universe or "unified").strip().lower()
    eff_budget = max(5000.0, min(10_000_000.0, float(budget or 50000.0)))
    cache_key = f"decision_board:v1:{u_key}:{int(eff_budget)}"

    if not force_refresh:
        cached = _mem_get(cache_key)
        if cached is not None:
            return cached

    # 1. Market context
    try:
        dv = compute_daily_verdict(force_refresh=force_refresh, universe=u_key)
    except Exception:
        dv = {}
    market_verdict = str(dv.get("verdict") or "YELLOW").upper()
    market_action = (
        "TRADE"
        if market_verdict == "GREEN"
        else ("STAND_DOWN" if market_verdict == "RED" else "SELECTIVE")
    )
    try:
        reg = get_current_regime()
    except Exception:
        reg = {}
    try:
        fii = get_market_bias()
    except Exception:
        fii = {}
    try:
        cal = get_upcoming_events(days_ahead=7)
    except Exception:
        cal = {}

    # 2. Fetch Recommender, S/R 2Y scan, and Positions (all cached / fast)
    rec_map: dict[str, dict[str, Any]] = {}
    try:
        rec_payload = recommend(universe=u_key, min_signals=2, interval="1d", include_forming=True, force_refresh=force_refresh)
        for bucket in ("strong_buys", "buys", "strong_sells", "sells", "wait_pullback", "avoid_knife", "neutral", "watch"):
            for item in rec_payload.get(bucket) or []:
                c = _clean_sym(item.get("ticker") or "")
                if c:
                    rec_map[c] = item
    except Exception:
        pass

    sr_map: dict[str, dict[str, Any]] = {}
    try:
        sr_payload = scan_universe_support_resistance(universe=u_key, period="2y", budget=eff_budget, force_refresh=force_refresh)
        for item in sr_payload.get("items") or []:
            c = _clean_sym(item.get("ticker") or "")
            if c:
                sr_map[c] = item
    except Exception:
        pass

    holdings_map: dict[str, dict[str, Any]] = {}
    try:
        pv = get_positions_view()
        for p in pv.get("positions") or []:
            c = _clean_sym(p.get("tradingsymbol") or "")
            if c:
                holdings_map[c] = p
    except Exception:
        pass

    # 3. Union of relevant tickers + single fast LightGBM batch call
    all_tickers = sorted(set(rec_map.keys()) | set(sr_map.keys()) | set(holdings_map.keys()))
    ml_map = _collect_ml_preds_for_symbols(all_tickers)

    evaluated: list[dict[str, Any]] = []
    for sym in all_tickers:
        evaluated.append(
            _evaluate_one_symbol(
                sym,
                budget=eff_budget,
                rec_item=rec_map.get(sym),
                sr_item=sr_map.get(sym),
                ml_pred=ml_map.get(sym),
                holding=holdings_map.get(sym),
                market_verdict=market_verdict,
            )
        )

    buy_now = sorted(
        [x for x in evaluated if x["action"] in ("STRONG_BUY", "BUY")],
        key=lambda x: (1 if x["action"] == "STRONG_BUY" else 0, x["conviction_pct"], x["trade_plan"]["rr_ratio"] or 0.0),
        reverse=True,
    )
    wait_pullback = sorted(
        [x for x in evaluated if x["action"] == "WAIT_PULLBACK"],
        key=lambda x: (x["bull_families"], x["conviction_pct"]),
        reverse=True,
    )
    conflicts = sorted(
        [x for x in evaluated if x["action"] == "CONFLICT"],
        key=lambda x: x["ticker"],
    )
    avoids = sorted(
        [x for x in evaluated if x["action"] in ("AVOID", "SELL")],
        key=lambda x: (1 if x["action"] == "SELL" else 0, x["conviction_pct"]),
        reverse=True,
    )
    holdings_actions = sorted(
        [x for x in evaluated if x.get("holding") is not None],
        key=lambda x: (
            HOLDING_ACTION_ORDER.get(str((x.get("holding") or {}).get("holding_action") or "HOLD"), 9),
            -((x.get("holding") or {}).get("current_value") or 0.0),
        ),
    )

    urgent_holdings = sum(
        1
        for x in holdings_actions
        if (x.get("holding") or {}).get("holding_action") in ("EXIT", "TRIM", "WATCH")
    )

    # Compact map so any other page can stamp the exact same verdict badge with 1 call
    verdicts_map = {
        x["ticker"]: {
            "action": x["action"],
            "action_label": x["action_label"],
            "conviction_pct": x["conviction_pct"],
            "gates_passed": x["gates_passed"],
            "summary": x["summary"],
        }
        for x in evaluated
    }

    payload = {
        "universe": u_key,
        "budget_inr": eff_budget,
        "generated_at_epoch": int(time.time()),
        "market": {
            "verdict": market_verdict,
            "action": market_action,
            "headline": dv.get("headline") or dv.get("reason") or f"{market_action} session.",
            "regime": reg.get("regime") or "UNKNOWN",
            "fii_bias": fii.get("bias") or fii.get("signal") or "NEUTRAL",
            "fii_net_cr": _safe_float(fii.get("fii_net_cr") or fii.get("latest_fii_net")),
            "high_impact_events": len(cal.get("high_impact") or []) if isinstance(cal, dict) else 0,
        },
        "counts": {
            "scanned": len(evaluated),
            "buy_now": len(buy_now),
            "strong_buy": sum(1 for x in buy_now if x["action"] == "STRONG_BUY"),
            "wait_pullback": len(wait_pullback),
            "conflict": len(conflicts),
            "avoid_or_sell": len(avoids),
            "holdings_total": len(holdings_actions),
            "holdings_attention": urgent_holdings,
        },
        "buy_now": buy_now[:25],
        "wait_pullback": wait_pullback[:30],
        "holdings_actions": holdings_actions,
        "conflicts": conflicts[:40],
        "avoids": avoids[:40],
        "verdicts_map": verdicts_map,
    }
    full_items_map = {x["ticker"]: x for x in evaluated}
    _mem_set(cache_key, payload, full_items=full_items_map)
    return payload


def evaluate_symbol_decision(
    symbol: str,
    *,
    universe: str = "unified",
    budget: float = 50000.0,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Return the exact canonical 4-gate decision for a single symbol (plus 6-model detail)."""
    clean = _clean_sym(symbol)
    u_key = (universe or "unified").strip().lower()
    eff_budget = max(5000.0, min(10_000_000.0, float(budget or 50000.0)))
    cache_key = f"decision_board:v1:{u_key}:{int(eff_budget)}"
    board = build_decision_board(universe=u_key, budget=eff_budget, force_refresh=force_refresh)
    cached_item = _mem_get_item(cache_key, clean)
    if cached_item is not None:
        return {"market": board["market"], **cached_item}
    for bucket in ("buy_now", "wait_pullback", "holdings_actions", "conflicts", "avoids"):
        for item in board.get(bucket) or []:
            if item["ticker"] == clean:
                return {"market": board["market"], **item}

    # Not in universe scan -> evaluate directly on cached frame + ML
    ml_map = _collect_ml_preds_for_symbols([clean])
    from backend.positions import get_positions_view

    holding = None
    try:
        for p in get_positions_view().get("positions") or []:
            if _clean_sym(p.get("tradingsymbol") or "") == clean:
                holding = p
                break
    except Exception:
        holding = None

    item = _evaluate_one_symbol(
        clean,
        budget=budget,
        ml_pred=ml_map.get(clean),
        holding=holding,
        market_verdict=board["market"]["verdict"],
    )
    return {"market": board["market"], **item}
