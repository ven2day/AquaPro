"""Unified Quant Brain & Optimal AI Decision Synthesizer.

Combines every quantitative engine for a symbol in parallel (`predict_symbol_move`,
`analyze_symbol_swing_history`, `audit_symbol_signal_accuracy`, and `analyze_symbol_technicals`
+ 8-layer Guard) into one accuracy-weighted consensus, then invokes the LLM once over those
verified metrics rather than re-fetching data in isolated silos.
"""

from __future__ import annotations

import json
import math
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Optional

from backend.ai_ops import BudgetExceededError, check_budget_available, record_llm_call
from backend.db import get_setting
from backend.settings_manager import get_llm_config
from tradingagents.utils.ticker import InvalidTickerError, normalize_ticker

_UNIFIED_MEM_LOCK = threading.Lock()
_UNIFIED_MEM_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


def _unified_ttl_seconds() -> int:
    try:
        from backend.market_cache import is_nse_open

        return 180 if is_nse_open() else 3600
    except Exception:
        return 1800


def _mem_get_unified(key: str) -> Optional[dict[str, Any]]:
    now_m = time.monotonic()
    with _UNIFIED_MEM_LOCK:
        hit = _UNIFIED_MEM_CACHE.get(key)
        if hit and now_m < hit[0]:
            return hit[1]
        if hit:
            _UNIFIED_MEM_CACHE.pop(key, None)
    return None


def _mem_set_unified(key: str, payload: dict[str, Any], ttl_s: float) -> None:
    exp = time.monotonic() + max(5.0, float(ttl_s))
    with _UNIFIED_MEM_LOCK:
        _UNIFIED_MEM_CACHE[key] = (exp, payload)
        if len(_UNIFIED_MEM_CACHE) > 256:
            oldest = min(_UNIFIED_MEM_CACHE, key=lambda k: _UNIFIED_MEM_CACHE[k][0])
            _UNIFIED_MEM_CACHE.pop(oldest, None)


def _clean_sym(raw: str) -> str:
    s = str(raw or "").strip().upper()
    for sfx in (".NS", ".BO", "-EQ", "-BE"):
        if s.endswith(sfx):
            s = s[: -len(sfx)]
    return s


def _build_deterministic_fallback(
    unified: dict[str, Any],
    *,
    reason: str,
) -> dict[str, Any]:
    ens = unified.get("ensemble") or {}
    sf = unified.get("swing_forecast") or {}
    tg = unified.get("technicals_guard") or {}
    tg_tech = (tg.get("technicals") or {}) if isinstance(tg.get("technicals"), dict) else {}
    plan = tg_tech.get("trade_plan") or tg.get("trade_plan") or {}
    price = float(unified.get("price") or 0.0)
    action = str(ens.get("action") or "WAIT")
    conf = int(round(float(ens.get("confidence_pct") or 50.0)))
    best_m = ens.get("best_historical_model") or {}
    best_txt = (
        f"Best historical model ({best_m.get('name')}): {best_m.get('win_rate_pct')}% over {best_m.get('wins')}/{best_m.get('signals')} calls."
        if best_m.get("win_rate_pct") is not None
        else "Historical sample size across all models is limited."
    )

    sl = plan.get("sl_2atr") or (round(price * 0.95, 2) if price > 0 else None)
    t1 = plan.get("target_1") or (round(price * 1.06, 2) if price > 0 else None)
    t2 = plan.get("target_2") or (round(price * 1.12, 2) if price > 0 else None)

    return {
        "ok": True,
        "mode": "deterministic_fallback",
        "fallback_reason": reason,
        "model": "quant_consensus_only",
        "cost_usd": 0.0,
        "cost_inr": 0.0,
        "symbol": unified.get("symbol"),
        "verdict": action,
        "conviction_pct": conf,
        "one_line_thesis": str(ens.get("headline") or f"{action} weighted quant consensus ({conf}%)."),
        "model_conflict_analysis": str(ens.get("agreement_label") or "Weighted consensus across 6 independent engines."),
        "historical_edge_note": best_txt,
        "execution_plan": {
            "entry_zone": f"₹{round(price * 0.992, 2)} – ₹{round(price * 1.005, 2)}" if price > 0 else "Wait for trigger",
            "stop_loss": f"₹{sl}" if sl is not None else "ATR / OB invalidation",
            "target_1": f"₹{t1}" if t1 is not None else "—",
            "target_2": f"₹{t2}" if t2 is not None else "—",
            "horizon": "10–20 trading days",
            "invalidation": f"Daily close below ₹{sl}" if sl is not None else "Trend structure break",
        },
        "key_risks": list((sf.get("early_warnings") or [])[:4]) or [
            "Ensure position size respects portfolio risk cap (1%–2% risk per trade)."
        ],
    }


def _compute_ensemble_from_parts(
    swing_pred: dict[str, Any],
    swing_hist: dict[str, Any],
    sig_audit: dict[str, Any],
    tech_guard: dict[str, Any],
) -> dict[str, Any]:
    """Assemble 6-model summary + accuracy-weighted consensus decision."""
    models_out: list[dict[str, Any]] = []
    bull_w = 0.0
    bear_w = 0.0
    neutral_w = 0.0

    # 1. Extract the 5 backtested strategy rows from `sig_audit`
    audit_rows = sig_audit.get("today_signals") or []
    best_by_win = sig_audit.get("best_by_window") or {}
    best_overall = best_by_win.get("1y") or best_by_win.get("2y") or best_by_win.get("5y")

    def _ref_win_metrics(row: dict[str, Any]) -> tuple[Optional[float], int, int, Optional[float], str]:
        wins_map = row.get("windows") or {}
        for wk, lbl in (("1y", "1Y"), ("2y", "2Y"), ("5y", "5Y"), ("3y", "3Y")):
            wm = wins_map.get(wk) or {}
            if wm.get("available") and wm.get("win_rate_pct") is not None and (wm.get("signals") or 0) >= 3:
                return (
                    float(wm["win_rate_pct"]),
                    int(wm["wins"]),
                    int(wm["signals"]),
                    wm.get("avg_return_pct"),
                    lbl,
                )
        wm1 = wins_map.get("1y") or {}
        if wm1.get("available") and wm1.get("win_rate_pct") is not None:
            return (
                float(wm1["win_rate_pct"]),
                int(wm1["wins"]),
                int(wm1["signals"]),
                wm1.get("avg_return_pct"),
                "1Y",
            )
        return None, 0, 0, None, "N/A"

    for row in audit_rows:
        sid = row["strategy_id"]
        sig = str(row.get("today_signal") or "WAIT")
        wr, wins, sigs, avg_ret, ref_lbl = _ref_win_metrics(row)
        # Weight model proportionally to proven zero-look-ahead edge above 35% baseline
        weight = max(0.20, min(1.50, ((wr if wr is not None else 48.0) - 35.0) / 30.0))

        # For LightGBM v2, enrich detail with multi-horizon forecast if available
        detail = str(row.get("detail") or "")
        if sid == "lgbm_v2" and swing_pred and not swing_pred.get("error"):
            hz = swing_pred.get("horizons") or {}
            d5p = (hz.get("d5") or {}).get("prob_up")
            d10p = (hz.get("d10") or {}).get("prob_up")
            d20p = (hz.get("d20") or {}).get("prob_up")
            if d10p is not None:
                detail = f"5D {d5p}% · 10D {d10p}% · 20D {d20p}% UP"
                if sig == "WAIT":
                    if float(d10p) >= 56.0:
                        sig = "BUY"
                    elif float(d10p) <= 44.0:
                        sig = "SELL"

        if sig == "BUY":
            bull_w += weight
        elif sig == "SELL":
            bear_w += weight
        else:
            neutral_w += weight * 0.5

        models_out.append({
            "id": sid,
            "name": row["short_name"],
            "kind": row["kind"],
            "today_signal": sig,
            "confidence_pct": row.get("confidence_pct"),
            "detail": detail,
            "ref_window": ref_lbl,
            "win_rate_pct": wr,
            "wins": wins,
            "signals": sigs,
            "avg_return_pct": avg_ret,
            "model_weight": round(weight, 2),
            "windows": row.get("windows") or {},
        })

    # 2. Add ZigZag Swing Forecast model (from swing_history 1Y or 5Y horizon)
    horizons_hist = (swing_hist or {}).get("horizons") or {}
    h_pref = horizons_hist.get("1y") or horizons_hist.get("2y") or horizons_hist.get("5y") or {}
    proj = h_pref.get("next_swing_projection") or {}
    wf_hist = h_pref.get("walkforward_backtest") or {}
    if proj:
        bias = str(proj.get("bias") or "BALANCED").upper()
        zz_sig = (
            "BUY"
            if ("UPSIDE" in bias or "BULL" in bias or "BOUNCE_ZONE" in bias)
            else ("SELL" if ("PULLBACK" in bias or "DIP" in bias or "BEAR" in bias) else "WAIT")
        )
        wf_acc = wf_hist.get("bias_accuracy_pct")
        wf_n = int(wf_hist.get("total_checkpoints") or 0)
        wf_wins = int(round((float(wf_acc) / 100.0) * wf_n)) if (wf_acc is not None and wf_n > 0) else 0
        zz_w = max(0.25, min(1.50, ((float(wf_acc) if wf_acc is not None else 50.0) - 35.0) / 30.0))

        if zz_sig == "BUY":
            bull_w += zz_w
        elif zz_sig == "SELL":
            bear_w += zz_w
        else:
            neutral_w += zz_w * 0.5

        ptop = (proj.get("projected_top") or {}).get("target_price")
        pbot = (proj.get("projected_bottom") or {}).get("target_price")
        u_prob = proj.get("upside_prob_pct")
        d_prob = proj.get("downside_prob_pct")
        models_out.append({
            "id": "zigzag_projection",
            "name": "ZigZag Swing AI",
            "kind": "ZigZag + Quantiles + S/R",
            "today_signal": zz_sig,
            "confidence_pct": u_prob if zz_sig == "BUY" else (d_prob if zz_sig == "SELL" else None),
            "detail": f"↑₹{ptop} ({u_prob}% up) / ↓₹{pbot} ({d_prob}% dip)" if ptop and pbot else str(proj.get("headline") or ""),
            "ref_window": "WF-20D",
            "win_rate_pct": float(wf_acc) if wf_acc is not None else None,
            "wins": wf_wins,
            "signals": wf_n,
            "avg_return_pct": None,
            "model_weight": round(zz_w, 2),
            "windows": {},
        })

    # 3. Also factor Technical Guard bias as contextual vote count
    guard_dec = (tech_guard or {}).get("decision") or {}
    ind = (tech_guard or {}).get("technicals") or {}
    buy_votes = sum(1 for m in models_out if m["today_signal"] == "BUY")
    sell_votes = sum(1 for m in models_out if m["today_signal"] == "SELL")
    wait_votes = sum(1 for m in models_out if m["today_signal"] == "WAIT")

    # Group into 3 independent signal families & down-weight weak (<45% WR) models
    family_map = {
        "lgbm_v2": "ml",
        "swing_logistic_v1": "ml",
        "zigzag_projection": "ml",
        "order_block_trend": "structure",
        "support_rsi_turn": "structure",
        "composite_engine": "composite",
    }
    fam_bull: dict[str, float] = {"ml": 0.0, "structure": 0.0, "composite": 0.0}
    fam_bear: dict[str, float] = {"ml": 0.0, "structure": 0.0, "composite": 0.0}
    bull_w_adj = 0.0
    bear_w_adj = 0.0
    bull_wrs: list[float] = []
    bear_wrs: list[float] = []

    for m in models_out:
        wr_val = m.get("win_rate_pct")
        n_sig = int(m.get("signals") or 0)
        eff_w = float(m.get("model_weight") or 0.35)
        if wr_val is not None and n_sig >= 5 and float(wr_val) < 45.0:
            eff_w = min(eff_w, 0.10)
        m["model_weight"] = round(eff_w, 2)
        fam = family_map.get(str(m.get("id") or ""), "ml")
        if m["today_signal"] == "BUY":
            fam_bull[fam] += eff_w
            bull_w_adj += eff_w
            if wr_val is not None and n_sig >= 3:
                bull_wrs.append(float(wr_val))
        elif m["today_signal"] == "SELL":
            fam_bear[fam] += eff_w
            bear_w_adj += eff_w
            if wr_val is not None and n_sig >= 3:
                bear_wrs.append(float(wr_val))

    bull_w = bull_w_adj
    bear_w = bear_w_adj
    net = bull_w - bear_w
    bull_fams = sum(1 for k in fam_bull if fam_bull[k] > 0.25 and fam_bull[k] > fam_bear[k])
    bear_fams = sum(1 for k in fam_bear if fam_bear[k] > 0.25 and fam_bear[k] > fam_bull[k])
    has_conflict = bull_fams >= 1 and bear_fams >= 1
    guard_act = str(guard_dec.get("action") or "").upper()
    guard_blocks_buy = guard_act in ("BLOCK", "EXIT", "HALT")

    active_n = max(1, len(models_out))
    if guard_blocks_buy and bear_fams >= 2 and bull_fams == 0:
        action = "SELL"
    elif has_conflict:
        action = "WAIT"
    elif not guard_blocks_buy and bull_fams >= 2 and bear_fams == 0 and buy_votes >= 2 and net >= 0.5:
        action = "BUY"
    elif bear_fams >= 2 and bull_fams == 0 and sell_votes >= 2 and net <= -0.5:
        action = "SELL"
    else:
        action = "WAIT"

    if action == "BUY":
        part = buy_votes / active_n
        wr_avg = (sum(bull_wrs) / len(bull_wrs)) if bull_wrs else 50.0
        conf = int(round(max(50.0, min(89.0, 48.0 + part * 28.0 + (wr_avg - 50.0) * 0.5))))
    elif action == "SELL":
        part = sell_votes / active_n
        wr_avg = (sum(bear_wrs) / len(bear_wrs)) if bear_wrs else 50.0
        conf = int(round(max(50.0, min(89.0, 48.0 + part * 28.0 + (wr_avg - 50.0) * 0.5))))
    else:
        if has_conflict:
            conf = int(round(max(20.0, min(42.0, 38.0 - abs(buy_votes - sell_votes) * 2.0))))
        else:
            max_side = max(buy_votes, sell_votes)
            conf = int(round(max(25.0, min(52.0, 28.0 + (max_side / active_n) * 35.0))))

    best_model_info = None
    if best_overall:
        best_model_info = {
            "id": best_overall.get("strategy_id"),
            "name": best_overall.get("strategy_name"),
            "win_rate_pct": best_overall.get("win_rate_pct"),
            "wins": best_overall.get("wins"),
            "signals": best_overall.get("signals"),
            "avg_return_pct": best_overall.get("avg_return_pct"),
        }

    agreement_label = (
        f"{buy_votes} BUY · {sell_votes} SELL · {wait_votes} WAIT ({bull_fams}/3 bull · {bear_fams}/3 bear families)"
    )
    if action == "BUY":
        headline = f"Family-aligned BUY ({bull_fams}/3 families · {buy_votes}/{len(models_out)} models bullish; 0 bearish families)."
    elif action == "SELL":
        headline = f"Family-aligned SELL / Exit warning ({bear_fams}/3 families · {sell_votes}/{len(models_out)} models bearish)."
    elif has_conflict:
        headline = f"CONFLICT — WAIT ({agreement_label}). Independent engines disagree; stay aside."
    else:
        headline = f"No clear alignment — WAIT ({agreement_label}). Needs ≥2/3 families aligned."

    if guard_dec.get("action") in ("BLOCK", "EXIT", "TRIM", "HALT"):
        layer_txt = guard_dec.get("layer_label") or str(guard_dec.get("layer") or guard_dec.get("action")).replace("_", " ").title()
        headline += f" Guard flag: {layer_txt}."

    return {
        "action": action,
        "confidence_pct": conf,
        "buy_votes": buy_votes,
        "sell_votes": sell_votes,
        "wait_votes": wait_votes,
        "bull_families": bull_fams,
        "bear_families": bear_fams,
        "has_conflict": has_conflict,
        "bull_weight": round(bull_w, 2),
        "bear_weight": round(bear_w, 2),
        "net_score": round(net, 2),
        "agreement_label": agreement_label,
        "headline": headline,
        "best_historical_model": best_model_info,
        "tech_score": ind.get("score"),
        "guard_action": guard_dec.get("action"),
        "guard_reason": guard_dec.get("reason"),
        "models": models_out,
    }


def get_unified_quant_symbol(
    symbol: str,
    *,
    horizon: int = 10,
    mode: str = "trades",
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Run all quantitative predictors, ZigZag swing history, 5Y audit & guard in parallel."""
    from aquapro.indicators import analyze_symbol_technicals
    from aquapro.protection import PositionIntel, evaluate_protection
    from backend.swing_movers import analyze_symbol_swing_history
    from backend.swing_predictor import predict_symbol_move
    from backend.symbol_backtest import audit_symbol_signal_accuracy

    norm_sym = normalize_ticker(symbol)
    base_sym = _clean_sym(norm_sym)
    cache_key = f"unified_quant:v2:{norm_sym}:{int(horizon)}:{mode}"
    real_engines = (
        getattr(predict_symbol_move, "__module__", "") == "backend.swing_predictor"
        and getattr(audit_symbol_signal_accuracy, "__module__", "") == "backend.symbol_backtest"
    )
    use_cache = real_engines and not force_refresh and not os.environ.get("PYTEST_CURRENT_TEST")
    if use_cache:
        mem_hit = _mem_get_unified(cache_key)
        if isinstance(mem_hit, dict) and mem_hit.get("price"):
            return mem_hit
        try:
            from backend.fast_store import fast_get

            disk_hit = fast_get(cache_key)
            if isinstance(disk_hit, dict) and disk_hit.get("price"):
                _mem_set_unified(cache_key, disk_hit, float(_unified_ttl_seconds()))
                return disk_hit
        except Exception:
            pass

    def _run_tech_guard() -> dict[str, Any]:
        ind = analyze_symbol_technicals(norm_sym, period="6mo")
        if not ind or ind.get("bars", 0) == 0:
            return {"technicals": None, "decision": None}
        pos = PositionIntel().classify(base_sym, 0.0, 0.0, float(ind["price"]))
        try:
            from backend.market_regime import get_current_regime
            mkt = get_current_regime() or {"regime": "SIDEWAYS", "nifty_change": 0.0}
        except Exception:
            mkt = {"regime": "SIDEWAYS", "nifty_change": 0.0}
        dec = evaluate_protection(base_sym, ind, pos, mkt)
        return {"technicals": ind, "position": pos, "market": mkt, "decision": dec}

    def _safe(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception as exc:
            return {"error": str(exc)}

    with ThreadPoolExecutor(max_workers=4) as pool:
        f_pred = pool.submit(_safe, predict_symbol_move, norm_sym, force_refresh=force_refresh)
        f_hist = pool.submit(_safe, analyze_symbol_swing_history, base_sym, force_refresh=force_refresh)
        f_audit = pool.submit(
            _safe,
            audit_symbol_signal_accuracy,
            norm_sym,
            horizon=horizon,
            mode=mode,
            force_refresh=force_refresh,
        )
        f_tech = pool.submit(_safe, _run_tech_guard)

        swing_pred = f_pred.result()
        swing_hist = f_hist.result()
        sig_audit = f_audit.result()
        tech_guard = f_tech.result()

    # Check if everything failed to find market bars
    price = (
        sig_audit.get("current_price")
        or swing_pred.get("price")
        or swing_hist.get("current_price")
        or ((tech_guard.get("technicals") or {}).get("price"))
    )
    if not price:
        err = sig_audit.get("error") or swing_pred.get("error") or swing_hist.get("error") or f"No market data for {base_sym}"
        return {"error": err, "symbol": base_sym}

    ensemble = _compute_ensemble_from_parts(swing_pred, swing_hist, sig_audit, tech_guard)

    payload_out = {
        "symbol": base_sym,
        "ticker": norm_sym,
        "price": round(float(price), 2),
        "as_of_date": sig_audit.get("as_of_date") or swing_pred.get("as_of_date") or swing_hist.get("latest_date"),
        "sector": swing_hist.get("sector"),
        "regime": ((swing_pred.get("hmm_regime") or {}).get("state") or (tech_guard.get("market") or {}).get("regime")),
        "horizon_days": sig_audit.get("horizon_days", horizon),
        "mode": sig_audit.get("mode", mode),
        "ensemble": ensemble,
        "models": ensemble["models"],
        "swing_forecast": None if swing_pred.get("error") else swing_pred,
        "swing_history": None if swing_hist.get("error") else swing_hist,
        "signal_audit": None if sig_audit.get("error") else sig_audit,
        "technicals_guard": None if tech_guard.get("error") else tech_guard,
    }
    if real_engines and not os.environ.get("PYTEST_CURRENT_TEST"):
        ttl_s = _unified_ttl_seconds()
        _mem_set_unified(cache_key, payload_out, float(ttl_s))
        try:
            from backend.fast_store import fast_set

            fast_set(cache_key, payload_out, ttl_seconds=ttl_s)
        except Exception:
            pass
    return payload_out


def generate_quant_ai_verdict(
    symbol: str,
    *,
    question: Optional[str] = None,
    depth: str = "quick",
) -> dict[str, Any]:
    """Synthesize ALL quantitative model outputs + historical win rates with 1 optimal Gemini call."""
    unified = get_unified_quant_symbol(symbol)
    if unified.get("error"):
        return unified

    api_key = get_setting("api_key_google") or os.environ.get("GOOGLE_API_KEY", "")
    if not api_key:
        return _build_deterministic_fallback(
            unified,
            reason="Google Gemini API key not configured — showing ₹0 Quant Ensemble Synthesis.",
        )

    llm_cfg = get_llm_config()
    model_name = llm_cfg["deep_think_llm"] if depth == "deep" else llm_cfg["quick_think_llm"]

    try:
        check_budget_available(model_name)
    except BudgetExceededError as exc:
        return _build_deterministic_fallback(unified, reason=str(exc))

    ens = unified["ensemble"]
    sf = unified.get("swing_forecast") or {}
    tg = unified.get("technicals_guard") or {}
    ind = tg.get("technicals") or {}
    hist = unified.get("swing_history") or {}
    h1 = (hist.get("horizons") or {}).get("1y") or {}
    zz_proj = h1.get("next_swing_projection") or {}

    # Compact verified telemetry (< ~900 tokens)
    compact_ctx = {
        "symbol": unified["symbol"],
        "price": unified["price"],
        "as_of_date": unified["as_of_date"],
        "sector": unified.get("sector"),
        "regime": unified.get("regime"),
        "ensemble": {
            "action": ens["action"],
            "confidence_pct": ens["confidence_pct"],
            "agreement": ens["agreement_label"],
            "best_historical_model": ens.get("best_historical_model"),
        },
        "all_models": [
            {
                "name": m["name"],
                "today": m["today_signal"],
                "detail": m["detail"],
                "hist_win_rate": m["win_rate_pct"],
                "wins_of_total": f"{m['wins']}/{m['signals']}",
                "avg_ret_pct": m["avg_return_pct"],
            }
            for m in unified["models"]
        ],
        "lightgbm_horizons": sf.get("horizons"),
        "triple_barrier": sf.get("triple_barrier"),
        "delivery_and_rs": {
            "delivery": sf.get("delivery"),
            "relative_strength": sf.get("relative_strength"),
            "compression": sf.get("compression"),
            "early_drivers": sf.get("early_drivers"),
            "early_warnings": sf.get("early_warnings"),
        },
        "zigzag_projection": {
            "verdict": hist.get("verdict"),
            "consistency": hist.get("consistency"),
            "bias": zz_proj.get("bias"),
            "projected_top": zz_proj.get("projected_top"),
            "projected_bottom": zz_proj.get("projected_bottom"),
            "walkforward_bias_acc": (h1.get("walkforward_backtest") or {}).get("bias_accuracy_pct"),
        },
        "technicals_and_guard": {
            "score": ind.get("score"),
            "rsi": (ind.get("rsi") or {}).get("value"),
            "macd": (ind.get("macd") or {}).get("signal"),
            "supertrend": (ind.get("supertrend") or {}).get("signal"),
            "sr": ind.get("sr"),
            "trade_plan": ind.get("trade_plan"),
            "guard": tg.get("decision"),
        },
        "user_question": question or "Synthesize all models, resolve conflicts using actual past symbol accuracy, and give a clear execution decision.",
    }

    system_prompt = (
        "You are an institutional NSE equity quant portfolio manager. You receive COMPLETE verified outputs "
        "from 6 quantitative models, ZigZag swing history, technicals, and 8-layer risk guardrails for one stock. "
        "Never invent numbers not present in the JSON. Weight each model by its ACTUAL proven historical win rate "
        "on THIS stock (`hist_win_rate`, `wins_of_total`) rather than trusting blind directional calls.\n"
        "Return valid JSON matching this exact schema:\n"
        "{\n"
        '  "verdict": "BUY" | "SELL" | "WAIT" | "REDUCE",\n'
        '  "conviction_pct": integer 0-100,\n'
        '  "one_line_thesis": "1 crisp sentence citing price, signal, and historical evidence",\n'
        '  "model_conflict_analysis": "2 sentences explaining which models agree vs disagree and why",\n'
        '  "historical_edge_note": "2 sentences evaluating whether signals actually worked on this symbol historically (1Y-5Y & ZigZag WF)",\n'
        '  "execution_plan": {\n'
        '    "entry_zone": "price range in ₹",\n'
        '    "stop_loss": "price in ₹ + logic",\n'
        '    "target_1": "price in ₹",\n'
        '    "target_2": "price in ₹",\n'
        '    "horizon": "expected holding period",\n'
        '    "invalidation": "clear exit condition"\n'
        "  },\n"
        '  "key_risks": ["2-4 crisp bullet risks grounded in the telemetry"]\n'
        "}"
    )

    t0 = time.perf_counter()
    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=api_key)
        resp = client.models.generate_content(
            model=model_name,
            contents=json.dumps(compact_ctx, default=str),
            config=types.GenerateContentConfig(
                system_instruction=system_prompt,
                response_mime_type="application/json",
                temperature=0.15,
                max_output_tokens=1100,
            ),
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        um = getattr(resp, "usage_metadata", None)
        tin = int(getattr(um, "prompt_token_count", 0) or 0)
        tout = int(getattr(um, "candidates_token_count", 0) or 0)
        call_rec = record_llm_call(
            model=model_name,
            tokens_in=tin,
            tokens_out=tout,
            operation="quant_brain_verdict",
            ticker=unified["symbol"],
            latency_ms=elapsed_ms,
        )

        raw = (getattr(resp, "text", None) or "").strip()
        if raw.startswith("```"):
            raw = raw.strip("`")
            if raw.lower().startswith("json"):
                raw = raw[4:].strip()
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            raise ValueError("Invalid JSON response")

        return {
            "ok": True,
            "mode": "ai",
            "model": model_name,
            "cost_usd": round(float(call_rec.get("cost_usd", 0.0) or 0.0), 6),
            "cost_inr": round(float(call_rec.get("cost_inr", 0.0) or 0.0), 4),
            "symbol": unified["symbol"],
            **parsed,
        }
    except Exception as exc:
        return _build_deterministic_fallback(unified, reason=f"AI call failed ({exc}) — showing ₹0 Quant Summary.")
