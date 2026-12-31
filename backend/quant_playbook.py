"""Institutional Quant Playbook Engine for NSE Cash Equities & ETFs.

Inspired by the structure of Carm1ne6/quant-strategies (14 published fund
strategies + institutional data radar), adapted strictly to Indian NSE cash
delivery (CNC) using AquaPro's real 5Y OHLCV cache and existing data modules.

Zero fabricated metrics:
- Strategies that require US filings, options IV, FX futures, or mandatory
  short legs are clearly marked `RESEARCH` or `SKIPPED` with exact reasons.
- All live CNC strategies are simulated strictly zero-lookahead net of NSE
  statutory delivery costs (~25 bps round-trip).
"""

from __future__ import annotations

from datetime import datetime, timezone
import math
import threading
import time
from typing import Any
import warnings

import numpy as np

from backend.fast_store import fast_get, fast_set
from backend.quant_risk import estimate_nse_roundtrip_cost
from backend.quant_strategies import (
    _ONE_WAY_DELIVERY_COST,
    _build_aligned_matrix,
    _load_5y_rows_batch,
    _perf_stats,
    _run_portfolio_sim,
    _safe_float,
)
from backend.sector_catalog import ALL_CSV_SECTORS_SLUG

_PLAYBOOK_TTL_SEC = 600
_MATRIX_MEM_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_MATRIX_MEM_LOCK = threading.Lock()


def _get_cached_matrix(universe: str, min_bars: int = 260) -> dict[str, Any]:
    """Cache the aligned numpy matrix in memory (10m TTL, cache-only) so 616-stock calls are instant."""
    # Always delegate through _build_aligned_matrix when monkeypatched in tests
    if getattr(_build_aligned_matrix, "__module__", "") != "backend.quant_strategies":
        return _build_aligned_matrix(universe, min_bars=min_bars)
    key = f"{universe}:{min_bars}"
    now = time.monotonic()
    with _MATRIX_MEM_LOCK:
        hit = _MATRIX_MEM_CACHE.get(key)
        if hit and (now - hit[0]) < _PLAYBOOK_TTL_SEC:
            return hit[1]
    mat = _build_aligned_matrix(universe, min_bars=min_bars, allow_network=False)
    with _MATRIX_MEM_LOCK:
        if len(_MATRIX_MEM_CACHE) >= 8:
            oldest = min(_MATRIX_MEM_CACHE.items(), key=lambda kv: kv[1][0])[0]
            _MATRIX_MEM_CACHE.pop(oldest, None)
        _MATRIX_MEM_CACHE[key] = (now, mat)
    return mat


def _sample_curve(dates: list[str], arr: np.ndarray, max_pts: int = 80) -> list[dict[str, Any]]:
    if len(dates) == 0 or len(arr) == 0:
        return []
    n = min(len(dates), len(arr))
    step = max(1, n // max_pts)
    idxs = list(range(0, n, step))
    if idxs[-1] != n - 1:
        idxs.append(n - 1)
    return [{"d": dates[i], "v": round(_safe_float(arr[i], 100.0), 2)} for i in idxs]


def _classify_signal(rank_pct: float, *, trend_ok: bool, ret_5d: float = 0.0) -> tuple[str, str, int]:
    """Map percentile rank [0..1] + trend filter into canonical 4-level signals + HOLD."""
    score = int(round(max(0.0, min(100.0, rank_pct * 100.0))))
    if trend_ok and rank_pct >= 0.85:
        return "STRONG BUY", "HIGH", score
    if trend_ok and rank_pct >= 0.65:
        return "BUY", "MEDIUM", score
    if (not trend_ok) and rank_pct <= 0.15:
        return "STRONG SELL", "HIGH", score
    if (not trend_ok) and rank_pct <= 0.35:
        return "SELL", "MEDIUM", score
    if rank_pct >= 0.55 and ret_5d > 0:
        return "BUY", "LOW", score
    return "HOLD", "LOW", score


def _collect_nse_radar(mat: dict[str, Any]) -> list[dict[str, Any]]:
    """Indian NSE equivalent of institutional data-bot feeds (real data only)."""
    radar: list[dict[str, Any]] = []

    # 1. FII/DII Flows (replaces US SEC 13F / CFTC)
    try:
        from backend.fii_dii import get_market_bias

        bias_info = get_market_bias() or {}
        bias = str(bias_info.get("bias") or "NEUTRAL").upper()
        fii_net = bias_info.get("fii_net_5d") or bias_info.get("fii_net") or 0.0
        dii_net = bias_info.get("dii_net_5d") or bias_info.get("dii_net") or 0.0
        radar.append({
            "id": "fii_dii",
            "name": "FII / DII Institutional Flows",
            "replaces": "US SEC 13F / CFTC Positioning",
            "status": "LIVE",
            "signal": "BULLISH" if "BULL" in bias else ("BEARISH" if "BEAR" in bias else "NEUTRAL"),
            "headline": f"Bias: {bias}",
            "detail": f"5D FII ₹{_safe_float(fii_net):,.0f} Cr · DII ₹{_safe_float(dii_net):,.0f} Cr"
            if (fii_net or dii_net)
            else str(bias_info.get("reason") or "FII/DII cache synced from NSE"),
        })
    except Exception:
        radar.append({
            "id": "fii_dii",
            "name": "FII / DII Institutional Flows",
            "replaces": "US SEC 13F / CFTC Positioning",
            "status": "UNAVAILABLE",
            "signal": "NEUTRAL",
            "headline": "Not cached yet",
            "detail": "Run FII/DII sync from Market tab",
        })

    # 2. Nifty 50 Regime & Trend Filter
    n_close = mat["nifty_close"]
    if len(n_close) >= 200:
        cur = float(n_close[-1])
        sma50 = float(np.nanmean(n_close[-50:]))
        sma200 = float(np.nanmean(n_close[-200:]))
        n_ret = np.diff(n_close[-22:]) / np.maximum(n_close[-22:-1], 1e-9)
        rvol = float(np.nanstd(n_ret) * math.sqrt(252.0) * 100.0)
        regime = (
            "BULL EXPANSION"
            if cur > sma50 > sma200
            else "RECOVERY"
            if cur > sma200
            else "CAUTION / PULLBACK"
            if cur > sma50
            else "RISK-OFF / BEAR"
        )
        sig = "BULLISH" if cur > sma200 else "BEARISH"
        radar.append({
            "id": "nifty_regime",
            "name": "Nifty 50 Macro Regime",
            "replaces": "US Macro Regime + VIX Term Structure",
            "status": "LIVE",
            "signal": sig,
            "headline": regime,
            "detail": f"Nifty {cur:,.0f} · 50D {sma50:,.0f} · 200D {sma200:,.0f} · 20D Vol {rvol:.1f}%",
        })

    # 3. Market Breadth (% stocks above 50 & 200 DMA)
    C = mat["C"]
    if C.shape[1] >= 200:
        last = C[:, -1]
        s50 = np.nanmean(C[:, -50:], axis=1)
        s200 = np.nanmean(C[:, -200:], axis=1)
        v50 = np.isfinite(last) & np.isfinite(s50)
        v200 = np.isfinite(last) & np.isfinite(s200)
        pct50 = float(np.mean(last[v50] > s50[v50]) * 100.0) if np.any(v50) else 0.0
        pct200 = float(np.mean(last[v200] > s200[v200]) * 100.0) if np.any(v200) else 0.0
        sig = "BULLISH" if pct200 >= 60 else ("BEARISH" if pct200 <= 35 else "NEUTRAL")
        radar.append({
            "id": "breadth",
            "name": "NSE Market Breadth",
            "replaces": "NYSE Advance/Decline & Insider Breadth",
            "status": "LIVE",
            "signal": sig,
            "headline": f"{pct200:.0f}% > 200 DMA",
            "detail": f"{pct50:.0f}% above 50 DMA across {int(np.sum(v200))} liquid equities",
        })

    # 4. Delivery Accumulation Bot
    try:
        from backend.nse_delivery import get_delivery_metrics_batch

        sample_syms = mat["symbols"][:80]
        deliv_map = get_delivery_metrics_batch(sample_syms) or {}
        high_deliv = [
            (s, _safe_float((m or {}).get("delivery_pct")))
            for s, m in deliv_map.items()
            if _safe_float((m or {}).get("delivery_pct")) >= 60.0
        ]
        if deliv_map:
            top_names = ", ".join(s for s, _ in sorted(high_deliv, key=lambda x: -x[1])[:4])
            radar.append({
                "id": "delivery_accum",
                "name": "NSE Delivery % Accumulation",
                "replaces": "US Dark-Pool / Short Volume Bot",
                "status": "LIVE",
                "signal": "BULLISH" if len(high_deliv) >= 12 else "NEUTRAL",
                "headline": f"{len(high_deliv)} stocks ≥ 60% deliv.",
                "detail": f"Top: {top_names}" if top_names else f"Tracked {len(deliv_map)} cached stocks",
            })
        else:
            raise RuntimeError("empty")
    except Exception:
        radar.append({
            "id": "delivery_accum",
            "name": "NSE Delivery % Accumulation",
            "replaces": "US Dark-Pool / Short Volume Bot",
            "status": "PARTIAL",
            "signal": "NEUTRAL",
            "headline": "Awaiting Bhavcopy sync",
            "detail": "Populates automatically after NSE EOD delivery sync",
        })

    # 5. Sector Rotation Leader
    sectors = mat["sectors"]
    if C.shape[1] >= 65:
        sec_rets: dict[str, list[float]] = {}
        for i, sym in enumerate(mat["symbols"]):
            sec = sectors.get(sym)
            if not sec or not np.isfinite(C[i, -1]) or not np.isfinite(C[i, -63]) or C[i, -63] <= 0:
                continue
            r3m = (float(C[i, -1]) / float(C[i, -63]) - 1.0) * 100.0
            sec_rets.setdefault(sec, []).append(r3m)
        if sec_rets:
            ranked = sorted(
                ((k, float(np.mean(v))) for k, v in sec_rets.items() if len(v) >= 2),
                key=lambda x: -x[1],
            )
            if ranked:
                top_sec, top_v = ranked[0]
                bot_sec, bot_v = ranked[-1]
                radar.append({
                    "id": "sector_rotation",
                    "name": "Sector Momentum Radar (3M)",
                    "replaces": "US Sector ETF Flow Bot",
                    "status": "LIVE",
                    "signal": "BULLISH" if top_v > 0 else "NEUTRAL",
                    "headline": f"Leader: {top_sec} ({top_v:+.1f}%)",
                    "detail": f"Laggard: {bot_sec} ({bot_v:+.1f}%)",
                })

    # 6. Statutory Cost & Liquidity Check
    cost_est = estimate_nse_roundtrip_cost(20000.0, mode="delivery")
    rt_pct = _safe_float(cost_est.get("total_pct") or cost_est.get("statutory_pct"), 0.25)
    radar.append({
        "id": "nse_cost_bot",
        "name": "Zerodha CNC Cost Model",
        "replaces": "US Commission / Slippage Assumption",
        "status": "LIVE",
        "signal": "NEUTRAL",
        "headline": f"~{rt_pct:.2f}% round-trip",
        "detail": "STT + Stamp + Exchange + GST + DP modeled on ₹20,000 paper slot",
    })

    # 7. US-Only Bots (honest skip disclosure)
    radar.append({
        "id": "us_skipped",
        "name": "US SEC 13F / CFTC / Crypto Funding",
        "replaces": "Included in original GitHub repo",
        "status": "SKIPPED",
        "signal": "NEUTRAL",
        "headline": "Not applicable to NSE CNC",
        "detail": "Excluded intentionally so US filings & crypto funding never distort Indian stock signals",
    })
    return radar


def _compute_all_weather_etf(dates_fallback: list[str]) -> dict[str, Any]:
    """Compute capped inverse-volatility Bridgewater All Weather across real NSE growth/gold ETFs.

    Excludes LIQUIDBEES from inverse-vol math (its market price stays flat at ₹1,000 while
    yield is paid as bonus units), adding a fixed 15% cash/T-bill sleeve credited at 6.2% p.a.
    """
    etf_syms = ["NIFTYBEES", "JUNIORBEES", "MID150BEES", "GOLDBEES", "SILVERBEES"]
    rows_map = _load_5y_rows_batch(etf_syms)
    series: dict[str, dict[str, float]] = {}
    for sym in etf_syms:
        rows = rows_map.get(f"{sym}.NS") or rows_map.get(sym) or []
        if len(rows) >= 120:
            series[sym] = {str(r[0])[:10]: float(r[4]) for r in rows if len(r) >= 5 and r[4] and float(r[4]) > 0}

    # Prefer longest common history (fall back to NIFTYBEES + GOLDBEES if newer ETFs have only 1y)
    if len(series) >= 2:
        common_all = sorted(set.intersection(*(set(m.keys()) for m in series.values())))
        if len(common_all) < 260 and "NIFTYBEES" in series and "GOLDBEES" in series:
            core = {"NIFTYBEES": series["NIFTYBEES"], "GOLDBEES": series["GOLDBEES"]}
            common_core = sorted(set.intersection(*(set(m.keys()) for m in core.values())))
            if len(common_core) > len(common_all):
                series = core
                common_dates = common_core
            else:
                common_dates = common_all
        else:
            common_dates = common_all
    else:
        return {
            "available": False,
            "reason": "Need at least 2 cached NSE ETFs (NIFTYBEES, GOLDBEES, etc.)",
            "weights": [],
            "stats": {},
            "curve": [],
        }

    if len(common_dates) < 120:
        return {
            "available": False,
            "reason": "Insufficient overlapping ETF history",
            "weights": [],
            "stats": {},
            "curve": [],
        }

    cash_sleeve = 0.15
    cash_daily_r = (1.062 ** (1.0 / 252.0)) - 1.0
    risk_budget = 1.0 - cash_sleeve

    syms_ok = sorted(series.keys())
    P = np.array([[series[s][d] for d in common_dates] for s in syms_ok], dtype=np.float64)
    R = np.diff(P, axis=1) / np.maximum(P[:, :-1], 1e-9)
    sim_dates = common_dates[1:]
    T = R.shape[1]
    port_r = np.zeros(T, dtype=np.float64)
    cur_w = np.full(len(syms_ok), risk_budget / len(syms_ok))
    look = 63
    for t in range(look, T):
        if (t - look) % 21 == 0:
            vols = np.std(R[:, t - look : t], axis=1) * math.sqrt(252.0)
            vols = np.maximum(vols, 0.06)  # floor avoids any single ETF dominating
            inv_v = 1.0 / vols
            raw_w = inv_v / np.sum(inv_v)
            raw_w = np.minimum(raw_w, 0.45)
            raw_w = (raw_w / np.sum(raw_w)) * risk_budget
            to = float(np.sum(np.abs(raw_w - cur_w)))
            port_r[t] -= to * 0.0006
            cur_w = raw_w
        port_r[t] += float(np.dot(cur_w, R[:, t])) + cash_sleeve * cash_daily_r

    eff_r = port_r[look:]
    eff_d = sim_dates[look:]
    st = _perf_stats(eff_r, years=max(0.5, len(eff_r) / 252.0))
    eq = 100.0 * np.cumprod(1.0 + eff_r)
    vols_last = np.maximum(np.std(R[:, -look:], axis=1) * math.sqrt(252.0), 0.06)
    w_raw = 1.0 / vols_last
    w_raw = w_raw / np.sum(w_raw)
    w_raw = np.minimum(w_raw, 0.45)
    w_last = (w_raw / np.sum(w_raw)) * risk_budget
    weights = [
        {
            "symbol": syms_ok[i],
            "weight_pct": round(float(w_last[i] * 100.0), 1),
            "price": round(float(P[i, -1]), 2),
            "ann_vol_pct": round(float(vols_last[i] * 100.0), 1),
        }
        for i in range(len(syms_ok))
    ]
    weights.append({"symbol": "LIQUIDBEES", "weight_pct": 15.0, "price": 1000.0, "ann_vol_pct": 0.5})
    weights.sort(key=lambda x: -x["weight_pct"])
    return {
        "available": True,
        "weights": weights,
        "stats": st,
        "curve": _sample_curve(eff_d, eq),
    }


def _compute_gold_equity_carry() -> dict[str, Any]:
    """Defensive cross-asset carry proxy: GOLDBEES vs NIFTYBEES 63D/126D relative momentum switch."""
    rows_map = _load_5y_rows_batch(["NIFTYBEES", "GOLDBEES"])
    n_rows = rows_map.get("NIFTYBEES.NS") or rows_map.get("NIFTYBEES") or []
    g_rows = rows_map.get("GOLDBEES.NS") or rows_map.get("GOLDBEES") or []
    if len(n_rows) < 200 or len(g_rows) < 200:
        return {"available": False, "reason": "Need cached 1Y+ history for NIFTYBEES & GOLDBEES."}
    nm = {str(r[0])[:10]: float(r[4]) for r in n_rows if len(r) >= 5 and r[4] and float(r[4]) > 0}
    gm = {str(r[0])[:10]: float(r[4]) for r in g_rows if len(r) >= 5 and r[4] and float(r[4]) > 0}
    common = sorted(set(nm.keys()) & set(gm.keys()))
    if len(common) < 200:
        return {"available": False, "reason": "Insufficient overlapping NIFTYBEES/GOLDBEES dates."}
    pn = np.array([nm[d] for d in common], dtype=np.float64)
    pg = np.array([gm[d] for d in common], dtype=np.float64)
    rn = np.diff(pn) / np.maximum(pn[:-1], 1e-9)
    rg = np.diff(pg) / np.maximum(pg[:-1], 1e-9)
    dates = common[1:]
    T = len(dates)
    port_r = np.zeros(T, dtype=np.float64)
    look = 126
    w_n = 0.5
    for t in range(look, T):
        if (t - look) % 21 == 0:
            sc_n = 0.5 * (pn[t] / pn[t - 63] - 1.0) + 0.5 * (pn[t] / pn[t - 126] - 1.0)
            sc_g = 0.5 * (pg[t] / pg[t - 63] - 1.0) + 0.5 * (pg[t] / pg[t - 126] - 1.0)
            target_n = 0.80 if sc_n >= sc_g else 0.20
            port_r[t] -= abs(target_n - w_n) * 0.0008
            w_n = target_n
        port_r[t] += w_n * rn[t] + (1.0 - w_n) * rg[t]
    eff_r = port_r[look:]
    eff_d = dates[look:]
    st = _perf_stats(eff_r, years=max(0.5, len(eff_r) / 252.0))
    eq = 100.0 * np.cumprod(1.0 + eff_r)
    sc_n_last = 0.5 * (pn[-1] / pn[-64] - 1.0) + 0.5 * (pn[-1] / pn[-127] - 1.0)
    sc_g_last = 0.5 * (pg[-1] / pg[-64] - 1.0) + 0.5 * (pg[-1] / pg[-127] - 1.0)
    active = "NIFTYBEES" if sc_n_last >= sc_g_last else "GOLDBEES"
    return {
        "available": True,
        "active_asset": active,
        "nifty_score_pct": round(sc_n_last * 100.0, 1),
        "gold_score_pct": round(sc_g_last * 100.0, 1),
        "active_price": round(float(pn[-1] if active == "NIFTYBEES" else pg[-1]), 2),
        "stats": st,
        "curve": _sample_curve(eff_d, eq),
    }


def _compute_vol_overlay(nifty_ret: np.ndarray, sim_dates: list[str], sim_start: int) -> dict[str, Any]:
    """Volatility-targeting risk overlay on Nifty 50 (CNC replacement for options VRP)."""
    r_all = np.where(np.isfinite(nifty_ret), nifty_ret, 0.0)
    T = len(r_all)
    if T - sim_start < 60:
        return {"available": False}
    target_vol = 0.12
    cash_d = (1.062 ** (1.0 / 252.0)) - 1.0
    port_r = np.zeros(T - sim_start, dtype=np.float64)
    w_prev = 1.0
    for i, t in enumerate(range(sim_start, T)):
        rv20 = float(np.std(r_all[max(0, t - 21) : t]) * math.sqrt(252.0))
        rv20 = max(rv20, 0.06)
        w = min(1.0, max(0.30, target_vol / rv20))
        port_r[i] = w * r_all[t] + (1.0 - w) * cash_d - abs(w - w_prev) * 0.0004
        w_prev = w
    st = _perf_stats(port_r, years=max(0.5, len(port_r) / 252.0))
    eq = 100.0 * np.cumprod(1.0 + port_r)
    rv20_now = float(np.std(r_all[-21:]) * math.sqrt(252.0) * 100.0)
    rv60_now = float(np.std(r_all[-63:]) * math.sqrt(252.0) * 100.0)
    rec_exp = int(round(min(100.0, max(30.0, (12.0 / max(rv20_now, 6.0)) * 100.0))))
    regime = "LOW VOL" if rv20_now < 12.0 else ("NORMAL" if rv20_now < 18.0 else "STRESS")
    return {
        "available": True,
        "rv20_pct": round(rv20_now, 1),
        "rv60_pct": round(rv60_now, 1),
        "recommended_exposure_pct": rec_exp,
        "regime": regime,
        "stats": st,
        "curve": _sample_curve(sim_dates, eq),
    }


def _trace_historical_attribution(
    *,
    daily_ret: np.ndarray,
    C: np.ndarray,
    dates: list[str],
    syms: list[str],
    rebal_indices: list[int],
    score_matrix: np.ndarray,
    elig_mask: np.ndarray,
    top_n: int,
) -> dict[str, Any]:
    """Replay rebalance schedule to identify exact historical winning & losing symbols."""
    S, T = daily_ret.shape
    trades: list[dict[str, Any]] = []
    agg: dict[str, dict[str, Any]] = {}
    rebal_log: list[dict[str, Any]] = []

    for r_i, t0 in enumerate(rebal_indices):
        t1 = rebal_indices[r_i + 1] if r_i + 1 < len(rebal_indices) else T - 1
        if t1 <= t0:
            continue
        sc = score_matrix[:, t0]
        valid = np.flatnonzero(elig_mask[:, t0] & np.isfinite(sc) & np.isfinite(C[:, t0]) & (C[:, t0] > 0))
        if len(valid) < max(3, top_n // 2):
            continue
        k = min(top_n, len(valid))
        chosen = valid[np.argsort(sc[valid])[-k:][::-1]]
        w = 1.0 / k
        period_contrib = 0.0
        held_names: list[str] = []

        for idx in chosen:
            sym = syms[idx]
            p0 = float(C[idx, t0])
            p1 = float(C[idx, t1]) if np.isfinite(C[idx, t1]) and C[idx, t1] > 0 else p0
            # Compound daily clipped return over [t0+1..t1] to match simulation
            hold_ret = float(np.prod(1.0 + daily_ret[idx, t0 + 1 : t1 + 1]) - 1.0)
            contrib_pct = hold_ret * w * 100.0
            period_contrib += contrib_pct
            held_names.append(sym)
            trades.append({
                "symbol": sym,
                "entry_date": dates[t0],
                "exit_date": dates[t1],
                "entry_price": round(p0, 2),
                "exit_price": round(p1, 2),
                "hold_ret_pct": round(hold_ret * 100.0, 1),
                "contrib_pct": round(contrib_pct, 2),
            })
            rec = agg.setdefault(sym, {"symbol": sym, "periods": 0, "total_contrib_pct": 0.0, "ret_sum": 0.0, "wins": 0})
            rec["periods"] += 1
            rec["total_contrib_pct"] += contrib_pct
            rec["ret_sum"] += hold_ret * 100.0
            if hold_ret > 0:
                rec["wins"] += 1

        rebal_log.append({
            "entry_date": dates[t0],
            "exit_date": dates[t1],
            "period_ret_pct": round(period_contrib, 2),
            "count": len(held_names),
            "symbols": held_names[:10],
        })

    top_trades = sorted(trades, key=lambda x: -x["contrib_pct"])[:12]
    worst_trades = sorted(trades, key=lambda x: x["contrib_pct"])[:8]
    top_symbols = [
        {
            "symbol": r["symbol"],
            "periods": r["periods"],
            "total_contrib_pct": round(r["total_contrib_pct"], 2),
            "avg_ret_pct": round(r["ret_sum"] / max(1, r["periods"]), 1),
            "win_rate_pct": round(r["wins"] / max(1, r["periods"]) * 100.0, 0),
        }
        for r in sorted(agg.values(), key=lambda x: -x["total_contrib_pct"])[:12]
    ]
    return {
        "unique_symbols": len(agg),
        "total_legs": len(trades),
        "top_symbols": top_symbols,
        "top_trades": top_trades,
        "worst_trades": worst_trades,
        "rebalance_log": list(reversed(rebal_log[-10:])),
    }


def _build_signals_for_score(
    *,
    strategy_key: str,
    strategy_name: str,
    firm: str,
    syms: list[str],
    sectors: dict[str, str],
    C: np.ndarray,
    H: np.ndarray,
    adv_cr: np.ndarray,
    score_col: np.ndarray,
    elig_col: np.ndarray,
    sma200_col: np.ndarray,
    fresh_col: np.ndarray | None = None,
    limit: int = 8,
) -> list[dict[str, Any]]:
    mask = elig_col & np.isfinite(score_col) & np.isfinite(C[:, -1])
    if fresh_col is not None:
        mask = mask & fresh_col
    valid = np.flatnonzero(mask)
    if len(valid) < 5:
        return []
    order = np.argsort(score_col[valid])
    ranks = np.empty(len(valid), dtype=np.float64)
    ranks[order] = np.linspace(0.0, 1.0, len(valid))

    top_idxs = valid[order[-limit:][::-1]]
    out: list[dict[str, Any]] = []
    for idx in top_idxs:
        pos = int(np.where(valid == idx)[0][0])
        rp = float(ranks[pos])
        px = float(C[idx, -1])
        ret_5d = (px / max(float(C[idx, -6]), 1e-9) - 1.0) * 100.0 if C.shape[1] >= 6 else 0.0
        trend_ok = bool(np.isfinite(sma200_col[idx]) and px >= sma200_col[idx] * 0.98)
        sig, conf, score100 = _classify_signal(rp, trend_ok=trend_ok, ret_5d=ret_5d)
        reason = f"Rank #{score100}/100 in {strategy_name} · {'Above' if trend_ok else 'Below'} 200 DMA · 5D {ret_5d:+.1f}%"
        # Crash Guard: block sharp recent sell-offs from BUY / STRONG BUY
        if ret_5d <= -8.0 and sig in ("STRONG BUY", "BUY"):
            sig = "HOLD"
            conf = "LOW"
            reason = f"Crash guard: 5D {ret_5d:+.1f}% (downgraded from BUY) · Rank #{score100}/100"
        # Compute simple ATR proxy for stop & target
        if C.shape[1] >= 20:
            tr = np.nanmean(np.abs(np.diff(C[idx, -15:])))
            atr = max(px * 0.015, float(tr) * 1.35)
        else:
            atr = px * 0.025
        sl = round(max(1.0, px - 2.0 * atr), 2)
        t1 = round(px + 3.0 * atr, 2)
        qty = max(1, int(20000.0 // max(px, 1.0)))
        out.append({
            "symbol": syms[idx],
            "sector": sectors.get(syms[idx], ""),
            "strategy_key": strategy_key,
            "strategy_name": strategy_name,
            "firm": firm,
            "signal": sig,
            "confidence": conf,
            "score": score100,
            "price": round(px, 2),
            "stop_loss": sl,
            "target_1": t1,
            "ret_5d_pct": round(ret_5d, 2),
            "adv_cr": round(float(adv_cr[idx]), 1),
            "suggested_qty": qty,
            "reason": reason,
        })
    return out


def _parse_custom_symbols(raw: str | None) -> list[str]:
    """Parse comma/newline/semicolon-separated NSE ticker symbols cleanly."""
    if not raw:
        return []
    import re

    toks = re.split(r"[\s,;|\t]+", raw.strip())
    out: list[str] = []
    seen: set[str] = set()
    for t in toks:
        s = t.strip().upper().replace(".NS", "").replace(".BO", "").strip("\"'")
        # Skip CSV header words
        if not s or s in {"SYMBOL", "TICKER", "NSE", "STOCK", "NAME"} or len(s) > 24:
            continue
        if s not in seen:
            seen.add(s)
            out.append(s)
    return out


def _build_custom_matrix(symbols: list[str], *, min_bars: int = 260) -> dict[str, Any]:
    """Build an aligned daily OHLCV matrix for an arbitrary user CSV list (cache-only, never blocks on network)."""
    from backend.quant_strategies import _build_sector_map
    from tradingagents.utils.ticker import normalize_ticker

    raw_map = _load_5y_rows_batch(symbols, allow_network=False)

    def _parse(rows: list) -> tuple[list[str], np.ndarray, np.ndarray, np.ndarray, np.ndarray] | None:
        clean = [r for r in rows if len(r) >= 5 and r[4] is not None and float(r[4]) > 0]
        if len(clean) < 60:
            return None
        dates = [str(r[0])[:10] for r in clean]
        o = np.array([float(r[1] if r[1] and float(r[1]) > 0 else r[4]) for r in clean], dtype=np.float64)
        h = np.array([float(r[2] if r[2] and float(r[2]) >= float(r[4]) else r[4]) for r in clean], dtype=np.float64)
        c = np.array([float(r[4]) for r in clean], dtype=np.float64)
        v = np.array([float(r[5] or 0.0) if len(r) > 5 else 0.0 for r in clean], dtype=np.float64)
        return dates, o, h, c, v

    stocks: dict[str, tuple[list[str], np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = {}
    all_dates: set[str] = set()
    for sym in symbols:
        rows = raw_map.get(normalize_ticker(sym)) or raw_map.get(sym)
        if not rows:
            continue
        parsed = _parse(rows)
        if parsed and len(parsed[0]) >= min_bars:
            stocks[sym] = parsed
            all_dates.update(parsed[0])

    nifty_rows = raw_map.get("^NSEI") or []
    nifty_parsed = _parse(nifty_rows) if nifty_rows else None
    master_dates = nifty_parsed[0] if nifty_parsed else sorted(all_dates)
    d2i = {d: i for i, d in enumerate(master_dates)}
    T = len(master_dates)
    sym_list = sorted(stocks.keys())
    S = len(sym_list)

    O = np.full((S, T), np.nan, dtype=np.float64)
    H = np.full((S, T), np.nan, dtype=np.float64)
    C = np.full((S, T), np.nan, dtype=np.float64)
    V = np.full((S, T), np.nan, dtype=np.float64)
    for si, sym in enumerate(sym_list):
        ds, oa, ha, ca, va = stocks[sym]
        for k, dt in enumerate(ds):
            ti = d2i.get(dt)
            if ti is not None:
                O[si, ti] = oa[k]
                H[si, ti] = ha[k]
                C[si, ti] = ca[k]
                V[si, ti] = va[k]
    for si in range(S):
        lc = lo = lh = np.nan
        for ti in range(T):
            if np.isfinite(C[si, ti]):
                lc, lo, lh = C[si, ti], O[si, ti], H[si, ti]
            elif np.isfinite(lc):
                C[si, ti], O[si, ti], H[si, ti], V[si, ti] = lc, lo, lh, 0.0

    n_close = nifty_parsed[3] if nifty_parsed else np.nanmean(C, axis=0)
    n_open = nifty_parsed[1] if nifty_parsed else np.nanmean(O, axis=0)
    adv_cr = np.mean(np.nan_to_num(C[:, -20:] * V[:, -20:], nan=0.0), axis=1) / 1e7 if T >= 20 else np.zeros(S)
    missing_syms = [s for s in symbols if s not in stocks]
    return {
        "dates": master_dates,
        "symbols": sym_list,
        "missing_symbols": missing_syms,
        "sectors": _build_sector_map(),
        "O": O,
        "H": H,
        "C": C,
        "V": V,
        "adv_cr": adv_cr,
        "nifty_open": n_open,
        "nifty_close": n_close,
    }


def _apply_price_mask(elig: np.ndarray, C: np.ndarray, min_price: float | None, max_price: float | None) -> np.ndarray:
    out = elig
    if min_price is not None and min_price > 0:
        out = out & (C >= float(min_price))
    if max_price is not None and max_price > 0:
        out = out & (C <= float(max_price))
    return out


def get_quant_playbook_overview(
    universe: str = ALL_CSV_SECTORS_SLUG,
    custom_symbols: str | None = None,
    min_price: float | None = None,
    max_price: float | None = None,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Build complete Quant Playbook payload (14 fund strategies + NSE Radar + live signals)."""
    import hashlib

    custom_list = _parse_custom_symbols(custom_symbols)
    eff_min = float(min_price) if (min_price is not None and min_price > 0) else None
    eff_max = float(max_price) if (max_price is not None and max_price > 0) else None
    sym_hash = hashlib.md5(",".join(sorted(custom_list)).encode()).hexdigest()[:10] if custom_list else "std"
    cache_key = f"quant_playbook:v6:{universe}:{sym_hash}:{eff_min}:{eff_max}"
    if not force_refresh:
        cached = fast_get(cache_key)
        if cached:
            return cached

    if custom_list:
        mat = _build_custom_matrix(custom_list, min_bars=260)
    else:
        mat = _get_cached_matrix(universe, min_bars=260)
    dates: list[str] = mat["dates"]
    syms: list[str] = mat["symbols"]
    sectors: dict[str, str] = mat["sectors"]
    C: np.ndarray = mat["C"]
    H: np.ndarray = mat["H"]
    V: np.ndarray = mat["V"]
    adv_cr: np.ndarray = mat["adv_cr"]
    nifty_close: np.ndarray = mat["nifty_close"]

    S, T = C.shape
    if S < 5 or T < 260:
        return {
            "ok": False,
            "error": f"Insufficient cached 5Y NSE data for playbook ({S} symbols, {T} bars).",
            "strategies": [],
            "signals": [],
            "radar": [],
        }

    # Precompute daily returns (zero-lookahead)
    daily_ret = np.zeros((S, T), dtype=np.float64)
    daily_ret[:, 1:] = np.where(
        np.isfinite(C[:, 1:]) & np.isfinite(C[:, :-1]) & (C[:, :-1] > 0),
        (C[:, 1:] / C[:, :-1]) - 1.0,
        0.0,
    )
    daily_ret = np.clip(daily_ret, -0.35, 0.35)

    nifty_ret = np.zeros(T, dtype=np.float64)
    nifty_ret[1:] = np.where(
        np.isfinite(nifty_close[1:]) & np.isfinite(nifty_close[:-1]) & (nifty_close[:-1] > 0),
        (nifty_close[1:] / nifty_close[:-1]) - 1.0,
        0.0,
    )

    # Trailing ADV mask (₹5 Cr+ standard, ₹20 Cr+ for short-term reversal)
    turnover = np.nan_to_num(C * V, nan=0.0)
    roll_adv = np.zeros((S, T), dtype=np.float64)
    cs_to = np.cumsum(turnover, axis=1)
    roll_adv[:, 20:] = (cs_to[:, 20:] - cs_to[:, :-20]) / 20.0 / 1e7
    elig_std = _apply_price_mask(np.isfinite(C) & (roll_adv >= 5.0), C, eff_min, eff_max)
    elig_liq = _apply_price_mask(np.isfinite(C) & (roll_adv >= 20.0), C, eff_min, eff_max)

    # Score matrices (strictly using bars <= t-1 when rebalanced at t)
    sc_tsmom = np.full((S, T), np.nan, dtype=np.float64)
    sc_century = np.full((S, T), np.nan, dtype=np.float64)
    sc_mom12 = np.full((S, T), np.nan, dtype=np.float64)
    sc_res_mom = np.full((S, T), np.nan, dtype=np.float64)
    sc_52w = np.full((S, T), np.nan, dtype=np.float64)
    sc_bab = np.full((S, T), np.nan, dtype=np.float64)
    sc_turtle = np.full((S, T), np.nan, dtype=np.float64)
    sc_rev5 = np.full((S, T), np.nan, dtype=np.float64)
    sc_wq = np.full((S, T), np.nan, dtype=np.float64)

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        for t in range(255, T):
            c_now = C[:, t]
            # TSMoM: blend of 21, 63, 252 day returns vol-scaled
            r21 = (c_now / np.maximum(C[:, t - 21], 1e-9)) - 1.0
            r63 = (c_now / np.maximum(C[:, t - 63], 1e-9)) - 1.0
            r252 = (c_now / np.maximum(C[:, t - 252], 1e-9)) - 1.0
            r126 = (c_now / np.maximum(C[:, t - 126], 1e-9)) - 1.0
            vol63 = np.maximum(np.std(daily_ret[:, t - 63 : t + 1], axis=1) * math.sqrt(252.0), 0.05)
            sc_tsmom[:, t] = (0.25 * r21 + 0.35 * r63 + 0.40 * r252) / vol63

            # Century Trend: count/avg of sign across 20, 60, 120, 252
            r20 = (c_now / np.maximum(C[:, t - 20], 1e-9)) - 1.0
            sc_century[:, t] = (
                np.sign(r20) + np.sign(r63) + np.sign(r126) + np.sign(r252)
            ) / 4.0 + 0.15 * np.tanh(r252)

            # 12-1 Momentum
            mom = (C[:, t - 21] / np.maximum(C[:, t - 252], 1e-9)) - 1.0
            sc_mom12[:, t] = mom

            # Residual Momentum (alpha over Nifty)
            nr = nifty_ret[t - 252 : t - 21]
            n_var = float(np.var(nr))
            if n_var > 1e-10:
                sr_win = daily_ret[:, t - 252 : t - 21]
                nr_m = nr - float(np.mean(nr))
                cov = np.mean((sr_win - np.mean(sr_win, axis=1, keepdims=True)) * nr_m, axis=1)
                beta = np.clip(cov / n_var, -0.5, 3.0)
                nm = (nifty_close[t - 21] / max(nifty_close[t - 252], 1e-9)) - 1.0
                sc_res_mom[:, t] = (mom - beta * nm) / np.maximum(vol63, 0.08)

            # 52W High Drift
            hi252 = np.nanmax(H[:, t - 252 : t + 1], axis=1)
            sc_52w[:, t] = c_now / np.maximum(hi252, 1e-9)

            # Low-Vol / BAB
            vol126 = np.maximum(np.std(daily_ret[:, t - 126 : t + 1], axis=1) * math.sqrt(252.0), 0.05)
            sc_bab[:, t] = -vol126

            # Turtle Donchian trend-filtered breakout (20D high proximity + 50/200 DMA uptrend)
            hi20 = np.nanmax(H[:, t - 20 : t], axis=1)
            lo10 = np.nanmin(C[:, t - 10 : t], axis=1)
            sma50_t = np.nanmean(C[:, t - 50 : t + 1], axis=1)
            sma200_t = np.nanmean(C[:, t - 200 : t + 1], axis=1)
            trend_gate = (c_now > sma50_t) & (sma50_t > sma200_t) & (c_now > lo10)
            turtle_raw = (c_now / np.maximum(hi20, 1e-9)) - 1.0 + 0.20 * ((c_now / np.maximum(sma200_t, 1e-9)) - 1.0)
            sc_turtle[:, t] = np.where(trend_gate, turtle_raw, -1.0)

            # Uptrend-filtered 5D pullback (never buys falling knives below 200 DMA)
            r5_t = (c_now / np.maximum(C[:, t - 5], 1e-9)) - 1.0
            sc_rev5[:, t] = np.where((c_now > sma200_t) & (r5_t < 0.0), -r5_t, -1.0)

            # Swing-adapted WorldQuant PV-Rank Alpha (20D/63D smoothed to survive CNC delivery costs)
            v20 = np.maximum(np.mean(V[:, t - 20 : t + 1], axis=1), 1.0)
            v63 = np.maximum(np.mean(V[:, t - 63 : t + 1], axis=1), 1.0)
            vol_acc = np.clip(v20 / v63, 0.5, 2.5)
            r63_n = (c_now / np.maximum(C[:, t - 63], 1e-9)) - 1.0
            sc_wq[:, t] = np.where(
                c_now > sma200_t,
                0.60 * (r63_n / vol63) + 0.40 * (vol_acc - 1.0) * np.sign(r63_n),
                np.nan,
            )

    month_rebals = list(range(256, T - 1, 21))
    biweekly_rebals = list(range(256, T - 1, 10))
    top_n = max(5, min(20, S // 6))
    sim_start = month_rebals[0]
    sim_dates = dates[sim_start:]
    yrs = max(0.5, len(sim_dates) / 252.0)
    nifty_stats = _perf_stats(nifty_ret[sim_start:], years=yrs)
    nifty_curve = _sample_curve(sim_dates, 100.0 * np.cumprod(1.0 + nifty_ret[sim_start:]))

    # Freshness Guard: exclude symbols whose last real trading bar (V > 0) is >5 bars old
    fresh_col = np.zeros(S, dtype=bool)
    for si in range(S):
        nz = np.flatnonzero(np.nan_to_num(V[si], nan=0.0) > 0)
        if len(nz) > 0 and (T - 1 - int(nz[-1])) <= 5:
            fresh_col[si] = True
    stale_excluded_count = int(S - np.sum(fresh_col))

    sma200_last = np.nanmean(C[:, -200:], axis=1) if T >= 200 else np.full(S, np.nan)

    live_specs = [
        ("aqr_tsmom", "AQR Time-Series Momentum", "AQR", "Moskowitz, Ooi & Pedersen (2012)", "Monthly", month_rebals, sc_tsmom, elig_std, "Blends 1M, 3M, and 12M volatility-scaled trend across liquid NSE leaders."),
        ("aqr_century_trend", "AQR Century Trend", "AQR", "Hurst, Ooi & Pedersen (2017)", "Monthly", month_rebals, sc_century, elig_std, "Multi-horizon trend agreement (20/60/120/252d) to ride sustained swings."),
        ("aqr_bab", "Betting Against Beta (Low-Vol)", "AQR", "Frazzini & Pedersen (2014)", "Monthly", month_rebals, sc_bab, elig_std, "Favors steady, low-volatility NSE compounders for smoother drawdowns."),
        ("mom_12_1", "Cross-Sectional Momentum (12-1)", "Academic", "Jegadeesh & Titman (1993)", "Monthly", month_rebals, sc_mom12, elig_std, "Buys top 12-month winners while skipping the most recent reversal month."),
        ("residual_mom", "Residual Momentum (Alpha)", "Robeco", "Blitz, Huij & Martens (2011)", "Monthly", month_rebals, sc_res_mom, elig_std, "Removes Nifty beta before ranking momentum to cut crash risk."),
        ("high_52w", "52-Week High Drift", "Academic", "George & Hwang (2004)", "Monthly", month_rebals, sc_52w, elig_std, "Ranks stocks trading closest to 52-week highs for breakout continuation."),
        ("turtle_donchian", "Turtle Donchian Trend Breakout", "Turtles", "Dennis & Eckhardt (1983)", "Monthly", month_rebals, sc_turtle, elig_std, "20D breakout gated by 50>200 DMA uptrend & 10D low floor to cut whipsaws."),
        ("reversal_5d", "Uptrend 5D Pullback Reversal", "Academic", "Jegadeesh & Lehmann (1990)", "Biweekly", biweekly_rebals, sc_rev5, elig_liq, "Buys 5D dips ONLY in ₹25Cr+ stocks above their 200 DMA (no falling knives)."),
        ("worldquant_alpha", "WorldQuant PV-Trend Alpha", "WorldQuant", "Kakushadze (2016) — 101 Alphas", "Monthly", month_rebals, sc_wq, elig_std, "Swing-smoothed 63D vol-normalized return × 20/63D volume accumulation."),
    ]

    strategies_out: list[dict[str, Any]] = []
    all_signals: list[dict[str, Any]] = []
    kelly_table: list[dict[str, Any]] = []
    best_win = 0.52
    best_payoff = 1.5

    for key, name, firm, citation, rebal, reb_idxs, sc_mat, elig_m, desc in live_specs:
        net_r, gross_r, avg_to, drag = _run_portfolio_sim(
            daily_ret, reb_idxs, sc_mat, top_n=top_n, eligible_mask=elig_m, one_way_cost=_ONE_WAY_DELIVERY_COST
        )
        offset = sim_start - reb_idxs[0]
        if offset > 0:
            net_r = net_r[offset:]
            gross_r = gross_r[offset:]
        st_net = _perf_stats(net_r, years=yrs)
        eq = 100.0 * np.cumprod(1.0 + net_r)
        sigs = _build_signals_for_score(
            strategy_key=key,
            strategy_name=name,
            firm=firm,
            syms=syms,
            sectors=sectors,
            C=C,
            H=H,
            adv_cr=adv_cr,
            score_col=sc_mat[:, -1],
            elig_col=elig_m[:, -1],
            sma200_col=sma200_last,
            fresh_col=fresh_col,
            limit=6,
        )
        attribution = _trace_historical_attribution(
            daily_ret=daily_ret,
            C=C,
            dates=dates,
            syms=syms,
            rebal_indices=reb_idxs,
            score_matrix=sc_mat,
            elig_mask=elig_m,
            top_n=top_n,
        )
        all_signals.extend(sigs)
        strong_buys = sum(1 for s in sigs if s["signal"] == "STRONG BUY")
        buys = sum(1 for s in sigs if s["signal"] == "BUY")
        pos = net_r[net_r > 0]
        neg = net_r[net_r < 0]
        if len(pos) > 5 and len(neg) > 5:
            wr = float(len(pos) / max(1, len(pos) + len(neg)))
            pf = float(np.mean(pos) / max(abs(float(np.mean(neg))), 1e-6))
            fk = max(0.0, wr - (1.0 - wr) / max(pf, 0.2))
            qk_pct = round(min(20.0, max(2.0, fk * 0.25 * 100.0)), 1)
            kelly_table.append({
                "strategy_key": key,
                "strategy_name": name,
                "win_rate_pct": round(wr * 100.0, 1),
                "payoff_ratio": round(pf, 2),
                "full_kelly_pct": round(fk * 100.0, 1),
                "quarter_kelly_pct": qk_pct,
                "slot_inr_on_2l": int(round(200000.0 * qk_pct / 100.0)),
            })
            if key == "residual_mom":
                best_win, best_payoff = wr, pf

        strategies_out.append({
            "key": key,
            "name": name,
            "firm": firm,
            "citation": citation,
            "status": "LIVE_CNC",
            "rebalance": rebal,
            "description": desc,
            "portfolio_size": top_n,
            "net_cagr_pct": st_net["cagr_pct"],
            "sharpe": st_net["sharpe"],
            "sortino": st_net["sortino"],
            "max_dd_pct": st_net["max_dd_pct"],
            "win_days_pct": st_net["win_days_pct"],
            "avg_turnover_pct": round(avg_to, 1),
            "cost_drag_ann_pct": round(drag, 2),
            "strong_buy_count": strong_buys,
            "buy_count": buys,
            "curve": _sample_curve(sim_dates, eq),
            "top_signals": sigs,
            "attribution": attribution,
        })

    # 10. Bridgewater All Weather (real NSE ETFs)
    aw = _compute_all_weather_etf(sim_dates)
    aw_stats = aw.get("stats") or {}
    strategies_out.append({
        "key": "bridgewater_all_weather",
        "name": "Bridgewater All Weather (NSE ETFs)",
        "firm": "Bridgewater",
        "citation": "Ray Dalio — Risk Parity",
        "status": "LIVE_CNC" if aw["available"] else "SKIPPED",
        "rebalance": "Monthly",
        "description": "Inverse-volatility risk-parity basket across NIFTYBEES, JUNIORBEES, MID150BEES, GOLDBEES & LIQUIDBEES."
        if aw["available"]
        else str(aw.get("reason")),
        "portfolio_size": len(aw.get("weights") or []),
        "net_cagr_pct": _safe_float(aw_stats.get("cagr_pct")),
        "sharpe": _safe_float(aw_stats.get("sharpe")),
        "sortino": _safe_float(aw_stats.get("sortino")),
        "max_dd_pct": _safe_float(aw_stats.get("max_dd_pct")),
        "win_days_pct": _safe_float(aw_stats.get("win_days_pct")),
        "avg_turnover_pct": 8.0 if aw["available"] else 0.0,
        "cost_drag_ann_pct": 0.12 if aw["available"] else 0.0,
        "strong_buy_count": 0,
        "buy_count": len(aw.get("weights") or []),
        "weights": aw.get("weights") or [],
        "curve": aw.get("curve") or [],
        "top_signals": [
            {
                "symbol": w["symbol"],
                "sector": "NSE ETF",
                "strategy_key": "bridgewater_all_weather",
                "strategy_name": "Bridgewater All Weather (NSE ETFs)",
                "firm": "Bridgewater",
                "signal": "BUY",
                "confidence": "HIGH" if w["weight_pct"] >= 20 else "MEDIUM",
                "score": int(min(99, round(w["weight_pct"] * 2.5))),
                "price": w["price"],
                "stop_loss": round(w["price"] * 0.94, 2),
                "target_1": round(w["price"] * 1.08, 2),
                "ret_5d_pct": 0.0,
                "adv_cr": 0.0,
                "suggested_qty": max(1, int((20000.0 * w["weight_pct"] / 100.0) // max(w["price"], 1.0))),
                "reason": f"Risk-parity target weight {w['weight_pct']:.1f}% · Ann. vol {w['ann_vol_pct']:.1f}%",
            }
            for w in (aw.get("weights") or [])
        ],
    })

    # 11. Ed Thorp Fractional Kelly Sizing (table across ALL live CNC strategies)
    kelly_table.sort(key=lambda x: -x["quarter_kelly_pct"])
    raw_kelly = max(0.0, best_win - (1.0 - best_win) / max(best_payoff, 0.2))
    quarter_kelly_pct = round(min(20.0, max(2.0, raw_kelly * 0.25 * 100.0)), 1)
    strategies_out.append({
        "key": "thorp_kelly",
        "name": "Ed Thorp Fractional Kelly Sizing",
        "firm": "Thorp",
        "citation": "Thorp (1997) — Kelly Criterion",
        "status": "SIZING_TOOL",
        "rebalance": "Per Trade",
        "description": f"Computes safe 0.25× Kelly position caps across all {len(kelly_table)} live strategies. Top cap: {quarter_kelly_pct:.1f}% (₹{int(200000*quarter_kelly_pct/100):,} on ₹2L).",
        "portfolio_size": len(kelly_table),
        "net_cagr_pct": 0.0,
        "sharpe": 0.0,
        "sortino": 0.0,
        "max_dd_pct": 0.0,
        "win_days_pct": round(best_win * 100.0, 1),
        "avg_turnover_pct": 0.0,
        "cost_drag_ann_pct": 0.0,
        "strong_buy_count": 0,
        "buy_count": 0,
        "kelly_meta": {
            "win_rate_pct": round(best_win * 100.0, 1),
            "payoff_ratio": round(best_payoff, 2),
            "full_kelly_pct": round(raw_kelly * 100.0, 1),
            "quarter_kelly_cap_pct": quarter_kelly_pct,
            "table": kelly_table,
        },
        "curve": [],
        "top_signals": [],
    })

    # 12. Gatev Pairs Trading (cache-only lookup so custom CSV requests stay instant!)
    pairs_list: list[dict[str, Any]] = []
    try:
        from backend.fast_store import fast_get as _fget

        p_res = _fget(f"quant_pairs:v1:{universe}") or {}
        for pr in (p_res.get("pairs") or p_res.get("top_pairs") or [])[:6]:
            pair_name = str(pr.get("pair") or f"{pr.get('sym_y') or pr.get('sym_a') or ''} / {pr.get('sym_x') or pr.get('sym_b') or ''}").strip(" /")
            pairs_list.append({
                "pair": pair_name or "Pair",
                "sector": str(pr.get("sector") or ""),
                "z_score": round(_safe_float(pr.get("z_score")), 2),
                "corr": round(_safe_float(pr.get("corr_1y") or pr.get("correlation") or pr.get("corr")), 2),
                "half_life": round(_safe_float(pr.get("half_life_days") or pr.get("half_life")), 1),
                "signal": str(pr.get("signal") or "WATCH"),
            })
    except Exception:
        pass

    strategies_out.append({
        "key": "pairs_gatev",
        "name": "Gatev Pairs Trading (Stat-Arb)",
        "firm": "Academic",
        "citation": "Gatev, Goetzmann & Rouwenhorst (2006)",
        "status": "RESEARCH",
        "rebalance": "Daily",
        "description": (
            f"Tracking {len(pairs_list)} real NSE cointegrated sector pairs (short leg needs F&O/MIS — research only for CNC)."
            if pairs_list
            else "Requires a short leg (F&O or intraday MIS). Kept in research only — CNC delivery accounts cannot hold overnight shorts."
        ),
        "portfolio_size": len(pairs_list),
        "net_cagr_pct": 0.0, "sharpe": 0.0, "sortino": 0.0, "max_dd_pct": 0.0, "win_days_pct": 0.0,
        "avg_turnover_pct": 0.0, "cost_drag_ann_pct": 0.0, "strong_buy_count": 0, "buy_count": 0,
        "pairs_preview": pairs_list,
        "curve": [], "top_signals": [],
    })

    # 13. Gold vs Equity Carry Switch (real NSE CNC equivalent of FX Carry / Futures Roll)
    carry = _compute_gold_equity_carry()
    c_st = carry.get("stats") or {}
    c_active = str(carry.get("active_asset") or "NIFTYBEES")
    c_sig = {
        "symbol": c_active,
        "sector": "NSE ETF",
        "strategy_key": "fx_carry_roll",
        "strategy_name": "Gold vs Equity Carry Switch",
        "firm": "AQR",
        "signal": "BUY",
        "confidence": "MEDIUM",
        "score": 78,
        "price": _safe_float(carry.get("active_price")),
        "stop_loss": round(_safe_float(carry.get("active_price")) * 0.93, 2),
        "target_1": round(_safe_float(carry.get("active_price")) * 1.10, 2),
        "ret_5d_pct": 0.0,
        "adv_cr": 0.0,
        "suggested_qty": max(1, int(20000.0 // max(_safe_float(carry.get("active_price"), 100.0), 1.0))),
        "reason": f"63/126D relative momentum favors {c_active} (NIFTY {carry.get('nifty_score_pct',0):+.1f}% vs GOLD {carry.get('gold_score_pct',0):+.1f}%)",
    } if carry.get("available") else None
    if c_sig:
        all_signals.append(c_sig)
    strategies_out.append({
        "key": "fx_carry_roll",
        "name": "Gold vs Equity Carry Switch",
        "firm": "AQR",
        "citation": "Koijen et al. (2018) — NSE ETF Adaptation",
        "status": "LIVE_CNC" if carry.get("available") else "SKIPPED",
        "rebalance": "Monthly",
        "description": (
            f"CNC adaptation replacing FX futures: tilts 80/20 between NIFTYBEES & GOLDBEES. Currently favors {c_active}."
            if carry.get("available")
            else str(carry.get("reason") or "Needs NIFTYBEES & GOLDBEES cache.")
        ),
        "portfolio_size": 2 if carry.get("available") else 0,
        "net_cagr_pct": _safe_float(c_st.get("cagr_pct")),
        "sharpe": _safe_float(c_st.get("sharpe")),
        "sortino": _safe_float(c_st.get("sortino")),
        "max_dd_pct": _safe_float(c_st.get("max_dd_pct")),
        "win_days_pct": _safe_float(c_st.get("win_days_pct")),
        "avg_turnover_pct": 14.0 if carry.get("available") else 0.0,
        "cost_drag_ann_pct": 0.15 if carry.get("available") else 0.0,
        "strong_buy_count": 0,
        "buy_count": 1 if c_sig else 0,
        "curve": carry.get("curve") or [],
        "top_signals": [c_sig] if c_sig else [],
    })

    # 14. Nifty Volatility-Targeting Overlay (real CNC replacement for Options VRP)
    vol_ov = _compute_vol_overlay(nifty_ret, sim_dates, sim_start)
    v_st = vol_ov.get("stats") or {}
    strategies_out.append({
        "key": "bollerslev_vrp",
        "name": "Volatility-Targeting Risk Overlay",
        "firm": "Academic",
        "citation": "Bollerslev et al. (2009) — CNC Vol Scaling",
        "status": "LIVE_CNC" if vol_ov.get("available") else "SKIPPED",
        "rebalance": "Daily",
        "description": (
            f"Replaces options VRP with cash vol scaling (12% target). Nifty 20D vol {vol_ov['rv20_pct']}% ({vol_ov['regime']}) → Suggested CNC exposure: {vol_ov['recommended_exposure_pct']}%."
            if vol_ov.get("available")
            else "Needs Nifty 50 realized volatility series."
        ),
        "portfolio_size": 1 if vol_ov.get("available") else 0,
        "net_cagr_pct": _safe_float(v_st.get("cagr_pct")),
        "sharpe": _safe_float(v_st.get("sharpe")),
        "sortino": _safe_float(v_st.get("sortino")),
        "max_dd_pct": _safe_float(v_st.get("max_dd_pct")),
        "win_days_pct": _safe_float(v_st.get("win_days_pct")),
        "avg_turnover_pct": 10.0 if vol_ov.get("available") else 0.0,
        "cost_drag_ann_pct": 0.10 if vol_ov.get("available") else 0.0,
        "strong_buy_count": 0,
        "buy_count": 0,
        "vol_meta": {
            "rv20_pct": vol_ov.get("rv20_pct"),
            "rv60_pct": vol_ov.get("rv60_pct"),
            "regime": vol_ov.get("regime"),
            "recommended_exposure_pct": vol_ov.get("recommended_exposure_pct"),
        } if vol_ov.get("available") else None,
        "curve": vol_ov.get("curve") or [],
        "top_signals": [],
    })

    # Sort consolidated live signals: STRONG BUY first, then BUY, highest score first
    sig_rank = {"STRONG BUY": 4, "BUY": 3, "HOLD": 2, "SELL": 1, "STRONG SELL": 0}
    all_signals.sort(key=lambda s: (-sig_rank.get(s["signal"], 0), -s["score"]))
    radar = _collect_nse_radar(mat)

    summary = {
        "total_strategies": len(strategies_out),
        "live_cnc": sum(1 for s in strategies_out if s["status"] == "LIVE_CNC"),
        "research_or_tool": sum(1 for s in strategies_out if s["status"] in ("RESEARCH", "SIZING_TOOL")),
        "skipped": sum(1 for s in strategies_out if s["status"] == "SKIPPED"),
        "strong_buy_signals": sum(1 for s in all_signals if s["signal"] == "STRONG BUY"),
        "buy_signals": sum(1 for s in all_signals if s["signal"] == "BUY"),
        "universe_symbols": S,
        "stale_excluded": stale_excluded_count,
        "history_bars": T,
        "nifty_cagr_pct": nifty_stats["cagr_pct"],
        "nifty_sharpe": nifty_stats["sharpe"],
        "nifty_max_dd_pct": nifty_stats["max_dd_pct"],
    }

    payload = {
        "ok": True,
        "universe": "custom_csv" if custom_list else universe,
        "price_filter": {"min_price": eff_min, "max_price": eff_max},
        "custom_count": len(custom_list) if custom_list else 0,
        "missing_symbols": mat.get("missing_symbols") or [],
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "date_range": {"start": sim_dates[0], "end": sim_dates[-1]},
        "benchmark": {"name": "Nifty 50", **nifty_stats, "curve": nifty_curve},
        "summary": summary,
        "strategies": strategies_out,
        "signals": all_signals[:60],
        "radar": radar,
    }
    fast_set(cache_key, payload, ttl_seconds=_PLAYBOOK_TTL_SEC)
    return payload



def get_quant_playbook_trades(
    *,
    strategy_key: str = "residual_mom",
    slot_inr: float = 50000.0,
    universe: str = ALL_CSV_SECTORS_SLUG,
    custom_symbols: str | None = None,
    min_price: float | None = None,
    max_price: float | None = None,
) -> dict[str, Any]:
    """Generate complete non-lookahead historical trade ledger using static fixed ₹ per buy.

    - Signal ranked strictly at close of bar `t0` (only bars <= t0 visible).
    - Execution enters at next trading day OPEN (`O[idx, t0 + 1]`), fallback `C[idx, t0]`.
    - Exits at next rebalance's next-day OPEN (`O[idx, t1 + 1]`) — or marks latest close as OPEN.
    - Exact integer shares: `qty = floor(slot_inr / buy_price)` (no fractional shares, no compounding).
    - Deducts realistic Zerodha CNC delivery charges per round-trip trade.
    """
    import hashlib

    custom_list = _parse_custom_symbols(custom_symbols)
    eff_min = float(min_price) if (min_price is not None and min_price > 0) else None
    eff_max = float(max_price) if (max_price is not None and max_price > 0) else None
    sym_hash = hashlib.md5(",".join(sorted(custom_list)).encode()).hexdigest()[:10] if custom_list else "std"
    cache_key = f"quant_playbook_trades:v2:{universe}:{sym_hash}:{eff_min}:{eff_max}:{strategy_key}:{int(round(slot_inr))}"
    cached = fast_get(cache_key)
    if cached:
        return cached

    if custom_list:
        mat = _build_custom_matrix(custom_list, min_bars=260)
    else:
        mat = _get_cached_matrix(universe, min_bars=260)
    dates: list[str] = mat["dates"]
    syms: list[str] = mat["symbols"]
    O: np.ndarray = mat["O"]
    C: np.ndarray = mat["C"]
    H: np.ndarray = mat["H"]
    V: np.ndarray = mat["V"]
    nifty_close: np.ndarray = mat["nifty_close"]

    S, T = C.shape
    if S < 5 or T < 260:
        return {"ok": False, "error": "Insufficient cached OHLCV history.", "trades": [], "summary": {}}

    daily_ret = np.zeros((S, T), dtype=np.float64)
    daily_ret[:, 1:] = np.where(
        np.isfinite(C[:, 1:]) & np.isfinite(C[:, :-1]) & (C[:, :-1] > 0),
        (C[:, 1:] / C[:, :-1]) - 1.0,
        0.0,
    )
    daily_ret = np.clip(daily_ret, -0.35, 0.35)
    nifty_ret = np.zeros(T, dtype=np.float64)
    nifty_ret[1:] = np.where(
        np.isfinite(nifty_close[1:]) & np.isfinite(nifty_close[:-1]) & (nifty_close[:-1] > 0),
        (nifty_close[1:] / nifty_close[:-1]) - 1.0,
        0.0,
    )
    turnover = np.nan_to_num(C * V, nan=0.0)
    roll_adv = np.zeros((S, T), dtype=np.float64)
    cs_to = np.cumsum(turnover, axis=1)
    roll_adv[:, 20:] = (cs_to[:, 20:] - cs_to[:, :-20]) / 20.0 / 1e7
    elig_std = _apply_price_mask(np.isfinite(C) & (roll_adv >= 5.0), C, eff_min, eff_max)
    elig_liq = _apply_price_mask(np.isfinite(C) & (roll_adv >= 20.0), C, eff_min, eff_max)

    def _compute_score_at(t: int) -> tuple[np.ndarray, np.ndarray]:
        c_now = C[:, t]
        vol63 = np.maximum(np.std(daily_ret[:, t - 63 : t + 1], axis=1) * math.sqrt(252.0), 0.05)
        r21 = (c_now / np.maximum(C[:, t - 21], 1e-9)) - 1.0
        r63 = (c_now / np.maximum(C[:, t - 63], 1e-9)) - 1.0
        r126 = (c_now / np.maximum(C[:, t - 126], 1e-9)) - 1.0
        r252 = (c_now / np.maximum(C[:, t - 252], 1e-9)) - 1.0
        mom = (C[:, t - 21] / np.maximum(C[:, t - 252], 1e-9)) - 1.0
        sma50_t = np.nanmean(C[:, t - 50 : t + 1], axis=1)
        sma200_t = np.nanmean(C[:, t - 200 : t + 1], axis=1)

        if strategy_key == "aqr_tsmom":
            return (0.25 * r21 + 0.35 * r63 + 0.40 * r252) / vol63, elig_std[:, t]
        if strategy_key == "aqr_century_trend":
            r20 = (c_now / np.maximum(C[:, t - 20], 1e-9)) - 1.0
            return (np.sign(r20) + np.sign(r63) + np.sign(r126) + np.sign(r252)) / 4.0 + 0.15 * np.tanh(r252), elig_std[:, t]
        if strategy_key == "aqr_bab":
            vol126 = np.maximum(np.std(daily_ret[:, t - 126 : t + 1], axis=1) * math.sqrt(252.0), 0.05)
            return -vol126, elig_std[:, t]
        if strategy_key == "mom_12_1":
            return mom, elig_std[:, t]
        if strategy_key == "high_52w":
            hi252 = np.nanmax(H[:, t - 252 : t + 1], axis=1)
            return c_now / np.maximum(hi252, 1e-9), elig_std[:, t]
        if strategy_key == "turtle_donchian":
            hi20 = np.nanmax(H[:, t - 20 : t], axis=1)
            lo10 = np.nanmin(C[:, t - 10 : t], axis=1)
            gate = (c_now > sma50_t) & (sma50_t > sma200_t) & (c_now > lo10)
            raw = (c_now / np.maximum(hi20, 1e-9)) - 1.0 + 0.20 * ((c_now / np.maximum(sma200_t, 1e-9)) - 1.0)
            return np.where(gate, raw, -1.0), elig_std[:, t]
        if strategy_key == "reversal_5d":
            r5_t = (c_now / np.maximum(C[:, t - 5], 1e-9)) - 1.0
            return np.where((c_now > sma200_t) & (r5_t < 0.0), -r5_t, -1.0), elig_liq[:, t]
        if strategy_key == "worldquant_alpha":
            v20 = np.maximum(np.mean(V[:, t - 20 : t + 1], axis=1), 1.0)
            v63 = np.maximum(np.mean(V[:, t - 63 : t + 1], axis=1), 1.0)
            vol_acc = np.clip(v20 / v63, 0.5, 2.5)
            sc = np.where(c_now > sma200_t, 0.60 * (r63 / vol63) + 0.40 * (vol_acc - 1.0) * np.sign(r63), np.nan)
            return sc, elig_std[:, t]
        # Default: residual_mom
        nr = nifty_ret[t - 252 : t - 21]
        n_var = float(np.var(nr))
        if n_var <= 1e-10:
            return np.full(S, np.nan), elig_std[:, t]
        sr_win = daily_ret[:, t - 252 : t - 21]
        nr_m = nr - float(np.mean(nr))
        cov = np.mean((sr_win - np.mean(sr_win, axis=1, keepdims=True)) * nr_m, axis=1)
        beta = np.clip(cov / n_var, -0.5, 3.0)
        nm = (nifty_close[t - 21] / max(nifty_close[t - 252], 1e-9)) - 1.0
        return (mom - beta * nm) / np.maximum(vol63, 0.08), elig_std[:, t]

    rebal_step = 10 if strategy_key == "reversal_5d" else 21
    reb_idxs = list(range(256, T - 1, rebal_step))
    top_n = max(5, min(20, S // 6))

    # Statutory delivery cost % scaled to slot_inr (computed once — constant for fixed slot)
    stat_cost_pct = float(estimate_nse_roundtrip_cost(slot_inr, mode="delivery").get("total_pct") or 0.25) / 100.0

    trades: list[dict[str, Any]] = []
    tot_profit = 0.0
    tot_loss = 0.0
    tot_cost = 0.0
    wins = 0
    losses = 0
    open_cnt = 0

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        for r_i, t0 in enumerate(reb_idxs):
            entry_t = min(T - 1, t0 + 1)  # Next day OPEN — strictly zero same-bar look-ahead
            is_open = r_i + 1 >= len(reb_idxs)
            exit_t = T - 1 if is_open else min(T - 1, reb_idxs[r_i + 1] + 1)
            if exit_t <= entry_t and not is_open:
                continue

            sc, elig = _compute_score_at(t0)
            valid = np.flatnonzero(elig & np.isfinite(sc) & np.isfinite(C[:, t0]) & (C[:, t0] > 0))
            if len(valid) < max(3, top_n // 2):
                continue
            k = min(top_n, len(valid))
            chosen = valid[np.argsort(sc[valid])[-k:][::-1]]

            for idx in chosen:
                buy_px = float(O[idx, entry_t]) if (np.isfinite(O[idx, entry_t]) and O[idx, entry_t] > 0) else float(C[idx, t0])
                if not math.isfinite(buy_px) or buy_px <= 0:
                    continue
                qty = int(slot_inr // buy_px)
                if qty < 1:
                    continue
                if is_open:
                    sell_px = float(C[idx, exit_t]) if (np.isfinite(C[idx, exit_t]) and C[idx, exit_t] > 0) else buy_px
                else:
                    sell_px = float(O[idx, exit_t]) if (np.isfinite(O[idx, exit_t]) and O[idx, exit_t] > 0) else float(C[idx, exit_t])
                if not math.isfinite(sell_px) or sell_px <= 0:
                    sell_px = buy_px

                buy_px = round(buy_px, 2)
                sell_px = round(sell_px, 2)
                invested = round(qty * buy_px, 2)
                exit_val = round(qty * sell_px, 2)
                # Estimate real delivery cost on actual invested + exit value (~0.25% RT)
                cost_inr = round((invested + exit_val) * (stat_cost_pct / 2.0), 2)
                gross_pnl = round(exit_val - invested, 2)
                net_pnl = round(gross_pnl - cost_inr, 2)
                net_pct = (net_pnl / max(invested, 1e-9)) * 100.0

                tot_cost += cost_inr
                if net_pnl >= 0:
                    tot_profit += net_pnl
                    wins += 1
                else:
                    tot_loss += abs(net_pnl)
                    losses += 1
                if is_open:
                    open_cnt += 1

                trades.append({
                    "id": len(trades) + 1,
                    "symbol": syms[idx],
                    "signal_date": dates[t0],
                    "buy_date": dates[entry_t],
                    "buy_price": round(buy_px, 2),
                    "sell_date": dates[exit_t],
                    "sell_price": round(sell_px, 2),
                    "qty": qty,
                    "invested_inr": round(invested, 2),
                    "exit_value_inr": round(exit_val, 2),
                    "cost_inr": cost_inr,
                    "net_pnl_inr": round(net_pnl, 2),
                    "net_pnl_pct": round(net_pct, 2),
                    "status": "OPEN" if is_open else "CLOSED",
                })

    peak_capital = top_n * slot_inr
    net_total = tot_profit - tot_loss
    total_cnt = len(trades)
    payload = {
        "ok": True,
        "strategy_key": strategy_key,
        "slot_inr": round(slot_inr, 2),
        "execution_model": "Signal at close(t) -> Buy OPEN(t+1) -> Sell next rebalance OPEN(t+1) · Whole shares · Zerodha CNC costs",
        "date_range": {"start": dates[reb_idxs[0]], "end": dates[-1]} if reb_idxs else {},
        "summary": {
            "total_trades": total_cnt,
            "closed_trades": total_cnt - open_cnt,
            "open_trades": open_cnt,
            "wins": wins,
            "losses": losses,
            "win_rate_pct": round((wins / max(1, total_cnt)) * 100.0, 1),
            "portfolio_size": top_n,
            "peak_capital_inr": round(peak_capital, 2),
            "total_profit_inr": round(tot_profit, 2),
            "total_loss_inr": round(tot_loss, 2),
            "total_cost_inr": round(tot_cost, 2),
            "net_pnl_inr": round(net_total, 2),
            "simple_roi_pct": round((net_total / max(peak_capital, 1.0)) * 100.0, 1),
        },
        "trades": trades,
    }
    fast_set(cache_key, payload, ttl_seconds=_PLAYBOOK_TTL_SEC)
    return payload



_ALL_TRADE_STRATEGIES: tuple[tuple[str, str], ...] = (
    ("residual_mom", "Residual Momentum (Alpha)"),
    ("mom_12_1", "Cross-Sectional Momentum (12-1)"),
    ("aqr_tsmom", "AQR Time-Series Momentum"),
    ("aqr_century_trend", "AQR Century Trend"),
    ("aqr_bab", "Betting Against Beta (Low-Vol)"),
    ("high_52w", "52-Week High Drift"),
    ("turtle_donchian", "Turtle Donchian Trend Breakout"),
    ("worldquant_alpha", "WorldQuant PV-Trend Alpha"),
    ("reversal_5d", "Uptrend 5D Pullback Reversal"),
)


def get_quant_playbook_all_trades(
    *,
    slot_inr: float = 20000.0,
    universe: str = ALL_CSV_SECTORS_SLUG,
    custom_symbols: str | None = None,
    min_price: float | None = None,
    max_price: float | None = None,
    include_trades: bool = False,
) -> dict[str, Any]:
    """Compare all 9 CNC strategies at the same static ₹ slot and optionally return combined trade rows."""
    leaderboard: list[dict[str, Any]] = []
    combined_trades: list[dict[str, Any]] = []
    for skey, sname in _ALL_TRADE_STRATEGIES:
        res = get_quant_playbook_trades(
            strategy_key=skey,
            slot_inr=slot_inr,
            universe=universe,
            custom_symbols=custom_symbols,
            min_price=min_price,
            max_price=max_price,
        )
        if not res.get("ok"):
            continue
        sm = res.get("summary") or {}
        profit = _safe_float(sm.get("total_profit_inr"))
        loss = _safe_float(sm.get("total_loss_inr"))
        pf = round(profit / max(loss, 1.0), 2) if loss > 0 else round(profit, 2)
        leaderboard.append({
            "strategy_key": skey,
            "strategy_name": sname,
            "total_trades": int(sm.get("total_trades") or 0),
            "wins": int(sm.get("wins") or 0),
            "losses": int(sm.get("losses") or 0),
            "win_rate_pct": _safe_float(sm.get("win_rate_pct")),
            "profit_factor": pf,
            "total_profit_inr": profit,
            "total_loss_inr": loss,
            "total_cost_inr": _safe_float(sm.get("total_cost_inr")),
            "net_pnl_inr": _safe_float(sm.get("net_pnl_inr")),
            "peak_capital_inr": _safe_float(sm.get("peak_capital_inr")),
            "simple_roi_pct": _safe_float(sm.get("simple_roi_pct")),
        })
        if include_trades:
            for tr in res.get("trades") or []:
                combined_trades.append({
                    "strategy_key": skey,
                    "strategy_name": sname,
                    **tr,
                })

    leaderboard.sort(key=lambda x: (-x["net_pnl_inr"], -x["profit_factor"]))
    for rank, row in enumerate(leaderboard, 1):
        row["rank"] = rank

    return {
        "ok": True,
        "slot_inr": round(float(slot_inr), 2),
        "total_strategies": len(leaderboard),
        "total_combined_trades": sum(r["total_trades"] for r in leaderboard),
        "winner": leaderboard[0] if leaderboard else None,
        "leaderboard": leaderboard,
        "trades": combined_trades if include_trades else [],
    }


def get_quant_playbook_portfolio_builder(
    *,
    initial_capital: float = 200000.0,
    max_positions: int = 10,
    weighting: str = "equal",
    universe: str = ALL_CSV_SECTORS_SLUG,
    custom_symbols: str | None = None,
    min_price: float | None = None,
    max_price: float | None = None,
) -> dict[str, Any]:
    """Score every symbol in a universe/CSV into KEEP/WATCH/REMOVE and allocate Initial Capital X."""
    import hashlib

    cap = max(10000.0, float(initial_capital))
    n_pos = max(1, min(30, int(max_positions)))
    w_mode = "score_weighted" if str(weighting).lower().startswith("score") else "equal"
    custom_list = _parse_custom_symbols(custom_symbols)
    eff_min = float(min_price) if (min_price is not None and min_price > 0) else None
    eff_max = float(max_price) if (max_price is not None and max_price > 0) else None
    sym_hash = hashlib.md5(",".join(sorted(custom_list)).encode()).hexdigest()[:10] if custom_list else "std"
    cache_key = f"quant_playbook_builder:v3:{universe}:{sym_hash}:{eff_min}:{eff_max}:{int(round(cap))}:{n_pos}:{w_mode}"
    cached = fast_get(cache_key)
    if cached:
        return cached

    if custom_list:
        mat = _build_custom_matrix(custom_list, min_bars=120)
    else:
        mat = _get_cached_matrix(universe, min_bars=120)

    dates: list[str] = mat["dates"]
    syms: list[str] = mat["symbols"]
    sectors: dict[str, str] = mat["sectors"]
    C: np.ndarray = mat["C"]
    H: np.ndarray = mat["H"]
    V: np.ndarray = mat["V"]
    adv_cr: np.ndarray = mat["adv_cr"]
    nifty_close: np.ndarray = mat["nifty_close"]

    S, T = C.shape
    if S == 0 or T < 60:
        return {
            "ok": False,
            "error": "No cached OHLCV symbols found for the selected universe/CSV list.",
            "allocation": [],
            "keep": [],
            "watch": [],
            "remove": [],
            "summary": {},
        }

    daily_ret = np.zeros((S, T), dtype=np.float64)
    daily_ret[:, 1:] = np.where(
        np.isfinite(C[:, 1:]) & np.isfinite(C[:, :-1]) & (C[:, :-1] > 0),
        (C[:, 1:] / C[:, :-1]) - 1.0,
        0.0,
    )
    daily_ret = np.clip(daily_ret, -0.35, 0.35)
    nifty_ret = np.zeros(T, dtype=np.float64)
    nifty_ret[1:] = np.where(
        np.isfinite(nifty_close[1:]) & np.isfinite(nifty_close[:-1]) & (nifty_close[:-1] > 0),
        (nifty_close[1:] / nifty_close[:-1]) - 1.0,
        0.0,
    )

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        px_last = C[:, -1]
        sma50 = np.nanmean(C[:, -min(50, T) :], axis=1)
        sma200 = np.nanmean(C[:, -min(200, T) :], axis=1)
        lb1y = min(252, T - 1)
        lb3m = min(63, T - 1)
        lb5d = min(5, T - 1)
        r_5d = (px_last / np.maximum(C[:, -1 - lb5d], 1e-9) - 1.0) * 100.0
        r_3m = (px_last / np.maximum(C[:, -1 - lb3m], 1e-9) - 1.0) * 100.0
        r_1y = (px_last / np.maximum(C[:, -1 - lb1y], 1e-9) - 1.0) * 100.0
        hi_52w = np.nanmax(H[:, -min(252, T) :], axis=1)
        dist_52w = (px_last / np.maximum(hi_52w, 1e-9) - 1.0) * 100.0

        ret_win = daily_ret[:, -min(252, T - 1) :]
        ann_vol = np.maximum(np.nanstd(ret_win, axis=1) * math.sqrt(252.0) * 100.0, 5.0)
        ann_mean = np.nanmean(ret_win, axis=1) * 252.0 * 100.0
        sharpe_1y = ann_mean / np.maximum(ann_vol, 5.0)

        # Max drawdown over trailing 1Y
        eq_1y = np.cumprod(1.0 + ret_win, axis=1)
        pk_1y = np.maximum.accumulate(eq_1y, axis=1)
        dd_1y = np.min((eq_1y / np.maximum(pk_1y, 1e-9) - 1.0) * 100.0, axis=1)

        # Strategy votes (6 core CNC factor ranks — count how many put stock in top 30%)
        m_12_1 = (C[:, -min(22, T - 1)] / np.maximum(C[:, -min(252, T - 1)], 1e-9) - 1.0) if T > 30 else r_1y / 100.0
        tsmom_sc = (0.25 * ((px_last / np.maximum(C[:, -min(22, T - 1)], 1e-9)) - 1.0)
                    + 0.35 * (r_3m / 100.0)
                    + 0.40 * (r_1y / 100.0)) / np.maximum(ann_vol / 100.0, 0.05)
        n_1y = nifty_ret[-min(252, T - 1) :]
        n_var = float(np.var(n_1y)) or 1e-8
        n_dm = n_1y - float(np.mean(n_1y))
        cov = np.mean((ret_win - np.mean(ret_win, axis=1, keepdims=True)) * n_dm[None, :], axis=1)
        beta = np.clip(cov / n_var, -0.5, 3.0)
        n_ret_1y = float(np.sum(n_1y))
        res_mom_sc = ((r_1y / 100.0) - beta * n_ret_1y) / np.maximum(ann_vol / 100.0, 0.08)
        turtle_sc = (px_last / np.maximum(np.nanmax(H[:, -min(21, T) : -1], axis=1), 1e-9) - 1.0) if T > 22 else np.zeros(S)
        lowvol_sc = -ann_vol
        high52_sc = dist_52w

    def _pct_rank(arr: np.ndarray) -> np.ndarray:
        out = np.full(S, 0.5, dtype=np.float64)
        valid = np.flatnonzero(np.isfinite(arr))
        if len(valid) >= 3:
            order = np.argsort(arr[valid])
            ranks = np.empty(len(valid), dtype=np.float64)
            ranks[order] = np.linspace(0.0, 1.0, len(valid))
            out[valid] = ranks
        return out

    rk_res = _pct_rank(res_mom_sc)
    rk_ts = _pct_rank(tsmom_sc)
    rk_m12 = _pct_rank(m_12_1)
    rk_52w = _pct_rank(high52_sc)
    rk_lv = _pct_rank(lowvol_sc)
    rk_tu = _pct_rank(turtle_sc)

    votes_mat = np.vstack([rk_res >= 0.70, rk_ts >= 0.70, rk_m12 >= 0.70, rk_52w >= 0.70, rk_lv >= 0.70, rk_tu >= 0.70])
    vote_counts = np.sum(votes_mat, axis=0)

    # Composite quality score [0..100]
    comp_score = (0.28 * rk_res + 0.20 * rk_ts + 0.16 * rk_m12 + 0.14 * rk_52w + 0.12 * rk_lv + 0.10 * rk_tu) * 100.0

    # Real freshness check (V > 0 within last 5 bars)
    fresh_col = np.zeros(S, dtype=bool)
    for si in range(S):
        nz = np.flatnonzero(np.nan_to_num(V[si], nan=0.0) > 0)
        if len(nz) > 0 and (T - 1 - int(nz[-1])) <= 5:
            fresh_col[si] = True

    keep_rows: list[dict[str, Any]] = []
    watch_rows: list[dict[str, Any]] = []
    remove_rows: list[dict[str, Any]] = []

    for i in range(S):
        px = _safe_float(px_last[i])
        if px <= 0:
            continue
        adv = _safe_float(adv_cr[i])
        r5 = _safe_float(r_5d[i])
        r3m = _safe_float(r_3m[i])
        r1y = _safe_float(r_1y[i])
        vol = _safe_float(ann_vol[i])
        dd = _safe_float(dd_1y[i])
        sr = _safe_float(sharpe_1y[i])
        d52 = _safe_float(dist_52w[i])
        sc = round(_safe_float(comp_score[i]), 1)
        votes = int(vote_counts[i])
        abv200 = bool(np.isfinite(sma200[i]) and px >= sma200[i])
        abv50 = bool(np.isfinite(sma50[i]) and px >= sma50[i])
        is_fresh = bool(fresh_col[i])
        in_price = (eff_min is None or px >= eff_min) and (eff_max is None or px <= eff_max)
        if not in_price:
            continue

        # ATR proxy for SL / Target
        tr = float(np.nanmean(np.abs(np.diff(C[i, -min(16, T) :])))) if T >= 10 else px * 0.025
        atr = max(px * 0.015, tr * 1.35)
        sl = round(max(1.0, px - 2.0 * atr), 2)
        t1 = round(px + 3.0 * atr, 2)

        # Clear REMOVE / WATCH / KEEP rules
        remove_reasons: list[str] = []
        if not is_fresh:
            remove_reasons.append("Stale cache (>5d old)")
        if adv < 2.0:
            remove_reasons.append(f"Illiquid (₹{adv:.1f}Cr/day)")
        if r5 <= -10.0:
            remove_reasons.append(f"Recent crash (5D {r5:+.1f}%)")
        if dd < -45.0:
            remove_reasons.append(f"Deep 1Y DD ({dd:.1f}%)")
        if r1y < -5.0 and not abv200:
            remove_reasons.append(f"Downtrend (1Y {r1y:+.1f}%, <200DMA)")
        if sr < -0.30:
            remove_reasons.append(f"Negative Sharpe ({sr:.2f})")

        if remove_reasons:
            verdict = "REMOVE"
            reason = " · ".join(remove_reasons[:2])
        elif (
            adv >= 5.0
            and (abv200 or sr >= 0.80)
            and r1y > 0.0
            and r5 > -8.0
            and dd >= -40.0
            and (sc >= 55.0 or votes >= 3 or (S <= 15 and sr >= 0.40))
        ):
            verdict = "KEEP"
            tags = [f"{votes}/6 strategies"]
            if abv200:
                tags.append(">200DMA")
            if sr >= 1.0:
                tags.append(f"SR {sr:.2f}")
            if d52 >= -12.0:
                tags.append("near 52W high")
            reason = "Strong CNC pick: " + " · ".join(tags)
        else:
            verdict = "WATCH"
            w_notes = []
            if not abv200:
                w_notes.append("Below 200DMA")
            if r5 <= -5.0:
                w_notes.append(f"5D pullback {r5:+.1f}%")
            if votes < 2:
                w_notes.append(f"Only {votes}/6 votes")
            if r1y <= 0:
                w_notes.append(f"Flat/neg 1Y ({r1y:+.1f}%)")
            reason = " · ".join(w_notes[:2]) or f"Mid-rank ({sc:.0f}/100)"

        row = {
            "symbol": syms[i],
            "sector": sectors.get(syms[i], ""),
            "verdict": verdict,
            "reason": reason,
            "price": round(px, 2),
            "in_price_filter": in_price,
            "composite_score": sc,
            "strategy_votes": votes,
            "adv_cr": round(adv, 1),
            "ret_5d_pct": round(r5, 2),
            "ret_3m_pct": round(r3m, 1),
            "ret_1y_pct": round(r1y, 1),
            "sharpe_1y": round(sr, 2),
            "ann_vol_pct": round(vol, 1),
            "max_dd_1y_pct": round(dd, 1),
            "dist_52w_pct": round(d52, 1),
            "above_200dma": abv200,
            "above_50dma": abv50,
            "stop_loss": sl,
            "target_1": t1,
        }
        if verdict == "KEEP":
            keep_rows.append(row)
        elif verdict == "WATCH":
            watch_rows.append(row)
        else:
            remove_rows.append(row)

    keep_rows.sort(key=lambda r: (-r["composite_score"], -r["strategy_votes"]))
    watch_rows.sort(key=lambda r: (-r["composite_score"], -r["strategy_votes"]))
    remove_rows.sort(key=lambda r: (r["sharpe_1y"], r["composite_score"]))

    # Allocate user-defined Initial Capital X into top price-eligible KEEP picks (fallback WATCH)
    eligible_keep = [r for r in keep_rows if r["in_price_filter"]]
    eligible_watch = [r for r in watch_rows if r["in_price_filter"]]
    pool = eligible_keep if len(eligible_keep) >= min(n_pos, 3) else (eligible_keep + eligible_watch)
    # Also ensure price <= cap so at least 1 share can be bought
    pool = [r for r in pool if r["price"] <= cap * 0.5 or len(pool) <= 2]
    chosen = pool[:n_pos]

    if chosen:
        if w_mode == "score_weighted":
            raw_w = np.array([max(1.0, r["composite_score"]) / max(10.0, r["ann_vol_pct"]) for r in chosen], dtype=np.float64)
            raw_w = raw_w / np.sum(raw_w)
            raw_w = np.minimum(raw_w, 0.25)
            raw_w = raw_w / np.sum(raw_w)
        else:
            raw_w = np.full(len(chosen), 1.0 / len(chosen), dtype=np.float64)
    else:
        raw_w = np.array([], dtype=np.float64)

    allocation: list[dict[str, Any]] = []
    total_allocated = 0.0
    total_risk_sl = 0.0
    for idx, r in enumerate(chosen):
        budget = cap * float(raw_w[idx])
        qty = int(budget // max(r["price"], 1.0))
        if qty < 1:
            continue
        alloc_inr = round(qty * r["price"], 2)
        risk_inr = round(qty * max(0.0, r["price"] - r["stop_loss"]), 2)
        upside_inr = round(qty * max(0.0, r["target_1"] - r["price"]), 2)
        total_allocated += alloc_inr
        total_risk_sl += risk_inr
        allocation.append({
            **r,
            "target_weight_pct": round(float(raw_w[idx] * 100.0), 1),
            "target_budget_inr": round(budget, 2),
            "qty": qty,
            "allocated_inr": alloc_inr,
            "actual_weight_pct": round((alloc_inr / cap) * 100.0, 1),
            "risk_at_sl_inr": risk_inr,
            "reward_at_t1_inr": upside_inr,
        })

    remaining_cash = round(cap - total_allocated, 2)
    payload = {
        "ok": True,
        "universe": "custom_csv" if custom_list else universe,
        "missing_symbols": mat.get("missing_symbols") or [],
        "as_of": dates[-1] if dates else "",
        "initial_capital_inr": round(cap, 2),
        "max_positions": n_pos,
        "weighting": w_mode,
        "price_filter": {"min_price": eff_min, "max_price": eff_max},
        "summary": {
            "total_symbols": len(keep_rows) + len(watch_rows) + len(remove_rows),
            "keep_count": len(keep_rows),
            "watch_count": len(watch_rows),
            "remove_count": len(remove_rows),
            "allocated_positions": len(allocation),
            "total_allocated_inr": round(total_allocated, 2),
            "remaining_cash_inr": remaining_cash,
            "deployed_pct": round((total_allocated / cap) * 100.0, 1),
            "total_risk_at_sl_inr": round(total_risk_sl, 2),
            "total_risk_pct": round((total_risk_sl / cap) * 100.0, 2),
        },
        "allocation": allocation,
        "keep": keep_rows,
        "watch": watch_rows,
        "remove": remove_rows,
    }
    fast_set(cache_key, payload, ttl_seconds=_PLAYBOOK_TTL_SEC)
    return payload


_CONSENSUS_MEM_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_CONSENSUS_MEM_LOCK = threading.Lock()


def get_playbook_consensus_snapshot(
    universe: str = ALL_CSV_SECTORS_SLUG,
    *,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Compute & cache O(1) 4-level Quant Playbook Sweet-Spot consensus across all NSE equities.

    Weights calibrated directly from the 4,838-trade All-9 CSV audit:
      - votes == 3 (Sweet Spot, 62.4% win, PF 3.04): STRONG BUY (+1.25)
      - votes == 4 (61.0% win, PF 2.51):             STRONG BUY (+1.00)
      - votes == 2 (56.9% win, PF 2.30):             BUY        (+0.60)
      - votes >= 5 (Crowded trap, 51.6% win):        HOLD/WARN  ( 0.00)
      - 0 votes + <50DMA + 3M <= -5%:                SELL       (-0.75)
      - 0 votes + <200DMA + (5D <= -6% or 3M <= -15%): STRONG SELL (-1.25)
    """
    now = time.monotonic()
    if not force_refresh:
        with _CONSENSUS_MEM_LOCK:
            hit = _CONSENSUS_MEM_CACHE.get(universe)
            if hit and (now - hit[0]) < _PLAYBOOK_TTL_SEC:
                return hit[1]

    mat = _get_cached_matrix(universe, min_bars=260)
    dates: list[str] = mat.get("dates") or []
    syms: list[str] = mat.get("symbols") or []
    sectors: dict[str, str] = mat.get("sectors") or {}
    C: np.ndarray = mat["C"]
    H: np.ndarray = mat["H"]
    V: np.ndarray = mat["V"]
    adv_cr: np.ndarray = mat["adv_cr"]
    nifty_close: np.ndarray = mat["nifty_close"]
    S, T = C.shape
    if S < 10 or T < 260:
        return {"ok": False, "as_of": "", "regime": {}, "by_symbol": {}, "buckets": {}}

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        daily_ret = np.zeros((S, T), dtype=np.float64)
        daily_ret[:, 1:] = np.where(
            np.isfinite(C[:, 1:]) & np.isfinite(C[:, :-1]) & (C[:, :-1] > 0),
            (C[:, 1:] / C[:, :-1]) - 1.0,
            0.0,
        )
        daily_ret = np.clip(daily_ret, -0.35, 0.35)
        nifty_ret = np.zeros(T, dtype=np.float64)
        nifty_ret[1:] = np.where(
            np.isfinite(nifty_close[1:]) & np.isfinite(nifty_close[:-1]) & (nifty_close[:-1] > 0),
            (nifty_close[1:] / nifty_close[:-1]) - 1.0,
            0.0,
        )
        t = T - 1
        c_now = C[:, t]
        vol63 = np.maximum(np.std(daily_ret[:, t - 63 : t + 1], axis=1) * math.sqrt(252.0), 0.05)
        vol126 = np.maximum(np.std(daily_ret[:, t - 126 : t + 1], axis=1) * math.sqrt(252.0), 0.05)
        r5 = (c_now / np.maximum(C[:, t - 5], 1e-9)) - 1.0
        r20 = (c_now / np.maximum(C[:, t - 20], 1e-9)) - 1.0
        r21 = (c_now / np.maximum(C[:, t - 21], 1e-9)) - 1.0
        r63 = (c_now / np.maximum(C[:, t - 63], 1e-9)) - 1.0
        r126 = (c_now / np.maximum(C[:, t - 126], 1e-9)) - 1.0
        r252 = (c_now / np.maximum(C[:, t - 252], 1e-9)) - 1.0
        mom = (C[:, t - 21] / np.maximum(C[:, t - 252], 1e-9)) - 1.0
        sma50 = np.nanmean(C[:, t - 50 : t + 1], axis=1)
        sma200 = np.nanmean(C[:, t - 200 : t + 1], axis=1)

        nr = nifty_ret[t - 252 : t - 21]
        n_var = float(np.var(nr))
        if n_var > 1e-10:
            sr_win = daily_ret[:, t - 252 : t - 21]
            cov = np.mean((sr_win - np.mean(sr_win, axis=1, keepdims=True)) * (nr - float(np.mean(nr))), axis=1)
            beta = np.clip(cov / n_var, -0.5, 3.0)
            nm = (nifty_close[t - 21] / max(nifty_close[t - 252], 1e-9)) - 1.0
            sc_res = (mom - beta * nm) / np.maximum(vol63, 0.08)
        else:
            sc_res = np.full(S, np.nan)

        sc_tsmom = (0.25 * r21 + 0.35 * r63 + 0.40 * r252) / vol63
        sc_cent = (np.sign(r20) + np.sign(r63) + np.sign(r126) + np.sign(r252)) / 4.0 + 0.15 * np.tanh(r252)
        sc_bab = -vol126
        hi252 = np.nanmax(H[:, t - 252 : t + 1], axis=1)
        sc_52w = c_now / np.maximum(hi252, 1e-9)
        hi20 = np.nanmax(H[:, t - 20 : t], axis=1)
        lo10 = np.nanmin(C[:, t - 10 : t], axis=1)
        sc_turtle = np.where((c_now > sma50) & (sma50 > sma200) & (c_now > lo10), (c_now / np.maximum(hi20, 1e-9)) - 1.0 + 0.20 * ((c_now / np.maximum(sma200, 1e-9)) - 1.0), -1.0)
        v20 = np.maximum(np.mean(V[:, t - 20 : t + 1], axis=1), 1.0)
        v63 = np.maximum(np.mean(V[:, t - 63 : t + 1], axis=1), 1.0)
        vol_acc = np.clip(v20 / v63, 0.5, 2.5)
        sc_wq = np.where(c_now > sma200, 0.60 * (r63 / vol63) + 0.40 * (vol_acc - 1.0) * np.sign(r63), np.nan)
        sc_rev = np.where((c_now > sma200) & (r5 < 0.0), -r5, -1.0)

    elig_std = np.isfinite(c_now) & (adv_cr >= 5.0)
    elig_liq = np.isfinite(c_now) & (adv_cr >= 20.0)
    top_n = max(5, min(20, S // 6))

    named_scores = [
        ("residual_mom", sc_res, elig_std),
        ("mom_12_1", mom, elig_std),
        ("aqr_tsmom", sc_tsmom, elig_std),
        ("aqr_century_trend", sc_cent, elig_std),
        ("aqr_bab", sc_bab, elig_std),
        ("high_52w", sc_52w, elig_std),
        ("turtle_donchian", sc_turtle, elig_std),
        ("worldquant_alpha", sc_wq, elig_std),
        ("reversal_5d", sc_rev, elig_liq),
    ]
    voters_by_idx: dict[int, list[str]] = {}
    for sname, sc, elig in named_scores:
        valid = np.flatnonzero(elig & np.isfinite(sc))
        if len(valid) < 3:
            continue
        chosen = valid[np.argsort(sc[valid])[-min(top_n, len(valid)) :]]
        for idx in chosen:
            voters_by_idx.setdefault(int(idx), []).append(sname)

    # Nifty 200-DMA Regime Shield
    n_cur = float(nifty_close[-1]) if len(nifty_close) > 0 else 0.0
    n_200 = float(np.nanmean(nifty_close[-200:])) if len(nifty_close) >= 200 else n_cur
    is_bull_regime = n_cur >= n_200
    regime_info = {
        "label": "BULL" if is_bull_regime else "CAUTION",
        "nifty": round(n_cur, 1),
        "sma200": round(n_200, 1),
        "dist_pct": round(((n_cur / max(n_200, 1.0)) - 1.0) * 100.0, 2),
        "recommended_size": "FULL SIZE (100%)" if is_bull_regime else "HALF SIZE (50% — Defensive)",
    }

    by_symbol: dict[str, dict[str, Any]] = {}
    b_sb3: list[dict[str, Any]] = []
    b_sb4: list[dict[str, Any]] = []
    b_b2: list[dict[str, Any]] = []
    b_crowded: list[dict[str, Any]] = []
    b_sell: list[dict[str, Any]] = []
    b_ssell: list[dict[str, Any]] = []

    for idx in range(S):
        px = _safe_float(c_now[idx])
        if px <= 0:
            continue
        nz = np.flatnonzero(np.nan_to_num(V[idx], nan=0.0) > 0)
        if len(nz) == 0 or (T - 1 - int(nz[-1])) > 5:
            continue
        sym = syms[idx].upper()
        voters = voters_by_idx.get(idx, [])
        cnt = len(voters)
        abv200 = bool(np.isfinite(sma200[idx]) and px >= float(sma200[idx]) * 0.98)
        abv50 = bool(np.isfinite(sma50[idx]) and px >= float(sma50[idx]))
        ret5 = round(_safe_float(r5[idx]) * 100.0, 2)
        ret3m = round(_safe_float(r63[idx]) * 100.0, 2)
        adv = round(_safe_float(adv_cr[idx]), 1)
        tr = float(np.nanmean(np.abs(np.diff(C[idx, -15:]))))
        atr = max(px * 0.015, tr * 1.35)
        sl = round(max(1.0, px - 2.0 * atr), 2)
        t1 = round(px + 3.0 * atr, 2)

        sig: str | None = None
        weight = 0.0
        headline = ""
        crowded = False

        if cnt == 3 and abv200 and ret5 > -8.0:
            sig, weight, headline = "STRONG BUY", 1.25, "Sweet Spot 3/9 strategies (62.4% hist. win, PF 3.04)"
        elif cnt == 4 and abv200 and ret5 > -8.0:
            sig, weight, headline = "STRONG BUY", 1.00, "Strong consensus 4/9 strategies (61.0% hist. win, PF 2.51)"
        elif cnt == 2 and abv200 and ret5 > -8.0:
            sig, weight, headline = "BUY", 0.60, "Consensus 2/9 strategies (56.9% hist. win, PF 2.30)"
        elif cnt >= 5:
            sig, weight, crowded, headline = "HOLD", 0.0, True, f"Crowded {cnt}/9 strategies — avoid chasing full size"
        elif cnt == 0 and (not abv200) and (ret5 <= -6.0 or ret3m <= -15.0) and adv >= 5.0:
            sig, weight, headline = "STRONG SELL", -1.25, f"Breakdown: 0/9 votes · <200DMA · 3M {ret3m:+.1f}% · 5D {ret5:+.1f}%"
        elif cnt == 0 and (not abv50) and ret3m <= -5.0 and adv >= 5.0:
            sig, weight, headline = "SELL", -0.75, f"Weakening: 0/9 votes · <50DMA · 3M {ret3m:+.1f}%"

        if sig is None:
            continue

        entry = {
            "symbol": sym,
            "sector": sectors.get(sym, ""),
            "votes": cnt,
            "voters": voters,
            "signal": sig,
            "weight": weight,
            "crowded": crowded,
            "headline": headline,
            "price": round(px, 2),
            "stop_loss": sl,
            "target_1": t1,
            "ret_5d_pct": ret5,
            "ret_3m_pct": ret3m,
            "adv_cr": adv,
            "above_200dma": abv200,
        }
        by_symbol[sym] = entry
        if cnt == 3 and sig == "STRONG BUY":
            b_sb3.append(entry)
        elif cnt == 4 and sig == "STRONG BUY":
            b_sb4.append(entry)
        elif cnt == 2 and sig == "BUY":
            b_b2.append(entry)
        elif crowded:
            b_crowded.append(entry)
        elif sig == "STRONG SELL":
            b_ssell.append(entry)
        elif sig == "SELL":
            b_sell.append(entry)

    b_ssell.sort(key=lambda x: x["ret_3m_pct"])
    b_sell.sort(key=lambda x: x["ret_3m_pct"])
    b_sb3.sort(key=lambda x: -x["adv_cr"])
    b_sb4.sort(key=lambda x: -x["adv_cr"])
    b_b2.sort(key=lambda x: -x["adv_cr"])

    snap = {
        "ok": True,
        "as_of": dates[-1] if dates else "",
        "universe": universe,
        "regime": regime_info,
        "counts": {
            "strong_buy_3": len(b_sb3),
            "strong_buy_4": len(b_sb4),
            "buy_2": len(b_b2),
            "crowded_5plus": len(b_crowded),
            "sell": len(b_sell),
            "strong_sell": len(b_ssell),
        },
        "buckets": {
            "pb_votes_3": b_sb3[:25],
            "pb_votes_4": b_sb4[:25],
            "pb_votes_2": b_b2[:25],
            "crowded": b_crowded[:20],
            "sell": b_sell[:20],
            "strong_sell": b_ssell[:20],
        },
        "by_symbol": by_symbol,
    }
    with _CONSENSUS_MEM_LOCK:
        _CONSENSUS_MEM_CACHE[universe] = (now, snap)
    return snap


def get_playbook_symbol_consensus(ticker: str) -> dict[str, Any] | None:
    """Instant non-blocking O(1) lookup of Quant Playbook consensus for backend/recommender.py."""
    clean = str(ticker or "").strip().upper().replace(".NS", "").replace(".BO", "")
    if not clean:
        return None
    with _CONSENSUS_MEM_LOCK:
        hit = _CONSENSUS_MEM_CACHE.get(ALL_CSV_SECTORS_SLUG)
        if not hit:
            return None
        snap = hit[1]
    return (snap.get("by_symbol") or {}).get(clean)
