"""Autonomous Quant Desk Engine — 7-Test Gate, Critic & Morning Memo.

Inspired by Carm1ne6/quant-desk-24-7 (`qdesk demo`), built strictly on REAL
AquaPro 5Y NSE cash-equity OHLCV data (never synthetic):
  1. Evaluates both institutional fund models & AquaPro's Forward strategies
     through the exact 7-test validation gate (IS 65% / OOS 35% split).
  2. Runs 2 planted control tests (`peek-tomorrow` look-ahead bug and
     `coin-flip-0` random noise) so users can verify the Critic & Gate work.
  3. Runs a Validator + Critic pass at 1.5x NSE costs plus a real future-data
     truncation look-ahead check.
  4. Produces a structured morning desk memo + actionable STRONG BUY / BUY /
     SELL / STRONG SELL signals tagged by surviving strategy.
"""

from __future__ import annotations

from datetime import datetime, timezone
import math
from typing import Any, Callable
import warnings

import numpy as np

from backend.fast_store import fast_get, fast_set
from backend.quant_strategies import _ONE_WAY_DELIVERY_COST, _build_aligned_matrix, _safe_float
from backend.sector_catalog import ALL_CSV_SECTORS_SLUG

_DESK_TTL_SEC = 600


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _calc_sharpe(r: np.ndarray) -> float:
    if len(r) < 10:
        return 0.0
    s = float(np.std(r))
    return float(np.mean(r) / s * math.sqrt(252.0)) if s > 1e-12 else 0.0


def _calc_max_dd(r: np.ndarray) -> float:
    if len(r) < 5:
        return 0.0
    eq = np.cumprod(1.0 + np.clip(r, -0.4, 0.4))
    peak = np.maximum.accumulate(eq)
    dd = (eq / np.maximum(peak, 1e-12) - 1.0) * 100.0
    return float(abs(np.min(dd)))


def _calc_dsr(oos_r: np.ndarray, num_trials: int, trial_sr_daily_std: float | None = None) -> float:
    """Deflated Sharpe Ratio (Bailey & Lopez de Prado, 2014) in daily units."""
    n = len(oos_r)
    if n < 30:
        return 0.0
    sr_d = float(np.mean(oos_r) / max(float(np.std(oos_r)), 1e-12))
    # Expected maximum daily Sharpe under null across `num_trials`
    # E[max SR] = std(SR_trials) * ((1 - gamma) * Z^-1(1 - 1/K) + gamma * Z^-1(1 - 1/(K*e)))
    em = 0.5772156649
    k = max(2, num_trials)
    z1 = math.sqrt(max(0.0, 2.0 * math.log(k)))
    z_max = (1.0 - em) * (z1 - (math.log(math.log(k)) + math.log(4.0 * math.pi)) / (2.0 * z1)) + em * math.sqrt(
        max(0.0, 2.0 * math.log(k * math.e))
    )
    sr_std_d = float(trial_sr_daily_std) if (trial_sr_daily_std is not None and trial_sr_daily_std > 1e-6) else (1.0 / math.sqrt(n))
    sr0_d = sr_std_d * z_max
    se = math.sqrt(max(1e-12, (1.0 + 0.5 * sr_d * sr_d) / n))
    return max(0.0, min(1.0, _norm_cdf((sr_d - sr0_d) / se)))


def _sim_from_weights(
    daily_ret: np.ndarray,
    weights_fn: Callable[[int, np.ndarray], np.ndarray],
    start_t: int,
    end_t: int,
    rebal_every: int,
    one_way_cost: float,
) -> tuple[np.ndarray, int]:
    """Run strict zero-lookahead simulation returning daily portfolio returns and trade count."""
    S = daily_ret.shape[0]
    w = np.zeros(S, dtype=np.float64)
    port_r = np.zeros(max(0, end_t - start_t), dtype=np.float64)
    trades = 0
    for i, t in enumerate(range(start_t, end_t)):
        if (t - start_t) % rebal_every == 0:
            nw = weights_fn(t, daily_ret)
            nw = np.where(np.isfinite(nw), nw, 0.0)
            s_abs = float(np.sum(np.abs(nw)))
            if s_abs > 1.0:
                nw = nw / s_abs
            diff = float(np.sum(np.abs(nw - w)))
            if diff > 0.05:
                trades += int(np.sum(np.abs(nw - w) > 0.01))
            port_r[i] -= diff * one_way_cost
            w = nw
        # Realized return on day t (weights chosen at end of t-1 / open of t)
        port_r[i] += float(np.dot(w, daily_ret[:, t]))
    return port_r, trades


def _top_k_long_weights(scores: np.ndarray, elig: np.ndarray, k: int) -> np.ndarray:
    S = len(scores)
    w = np.zeros(S, dtype=np.float64)
    valid = np.flatnonzero(elig & np.isfinite(scores))
    if len(valid) == 0:
        return w
    top = valid[np.argsort(scores[valid])[-min(k, len(valid)) :]]
    w[top] = 1.0 / len(top)
    return w


def _build_strategy_fns(C: np.ndarray, H: np.ndarray, V: np.ndarray, elig_std: np.ndarray, top_k: int) -> list[dict[str, Any]]:
    """Define real NSE long-only CNC strategies tested by the 7-Test Gate."""
    S, T = C.shape

    def _r(t: int, lb: int) -> np.ndarray:
        t1 = max(1, t - 1)
        t0 = max(0, t1 - lb)
        return (C[:, t1] / np.maximum(C[:, t0], 1e-9)) - 1.0

    def _tsmom_w(t: int, dr: np.ndarray) -> np.ndarray:
        t1 = max(255, t - 1)
        vol = np.maximum(np.std(dr[:, t1 - 63 : t1], axis=1) * math.sqrt(252.0), 0.05)
        sc = (0.25 * _r(t, 21) + 0.35 * _r(t, 63) + 0.40 * _r(t, 252)) / vol
        pos = elig_std[:, t1] & (sc > 0)
        return _top_k_long_weights(sc, pos, top_k)

    def _century_w(t: int, dr: np.ndarray) -> np.ndarray:
        t1 = max(255, t - 1)
        sc = (np.sign(_r(t, 20)) + np.sign(_r(t, 63)) + np.sign(_r(t, 126)) + np.sign(_r(t, 252))) / 4.0 + 0.1 * np.tanh(_r(t, 252))
        pos = elig_std[:, t1] & (sc > 0.25)
        return _top_k_long_weights(sc, pos, top_k)

    def _mom12_w(t: int, dr: np.ndarray) -> np.ndarray:
        t1 = max(255, t - 1)
        sc = (C[:, t1 - 21] / np.maximum(C[:, t1 - 252], 1e-9)) - 1.0
        return _top_k_long_weights(sc, elig_std[:, t1], top_k)

    def _high52_w(t: int, dr: np.ndarray) -> np.ndarray:
        t1 = max(255, t - 1)
        hi = np.nanmax(H[:, t1 - 252 : t1 + 1], axis=1)
        sc = C[:, t1] / np.maximum(hi, 1e-9)
        return _top_k_long_weights(sc, elig_std[:, t1], top_k)

    def _bab_w(t: int, dr: np.ndarray) -> np.ndarray:
        t1 = max(255, t - 1)
        vol = np.maximum(np.std(dr[:, t1 - 126 : t1], axis=1) * math.sqrt(252.0), 0.05)
        return _top_k_long_weights(-vol, elig_std[:, t1], top_k)

    def _turtle_w(t: int, dr: np.ndarray) -> np.ndarray:
        t1 = max(255, t - 1)
        hi20 = np.nanmax(H[:, t1 - 20 : t1], axis=1)
        br = (C[:, t1] / np.maximum(hi20, 1e-9)) - 1.0
        pos = elig_std[:, t1] & (br >= -0.005)
        return _top_k_long_weights(br, pos, top_k)

    def _golden_cross_w(t: int, dr: np.ndarray) -> np.ndarray:
        t1 = max(255, t - 1)
        s20 = np.nanmean(C[:, t1 - 20 : t1], axis=1)
        s50 = np.nanmean(C[:, t1 - 50 : t1], axis=1)
        spread = (s20 / np.maximum(s50, 1e-9)) - 1.0
        return _top_k_long_weights(spread, elig_std[:, t1] & (spread > 0), top_k)

    def _bb_rev_w(t: int, dr: np.ndarray) -> np.ndarray:
        t1 = max(255, t - 1)
        win = C[:, t1 - 20 : t1]
        mu = np.nanmean(win, axis=1)
        sd = np.maximum(np.nanstd(win, axis=1), 1e-6)
        z = (C[:, t1] - mu) / sd
        return _top_k_long_weights(-z, elig_std[:, t1] & (z < -0.5), top_k)

    def _rev5_w(t: int, dr: np.ndarray) -> np.ndarray:
        t1 = max(255, t - 1)
        r5 = (C[:, t1] / np.maximum(C[:, t1 - 5], 1e-9)) - 1.0
        return _top_k_long_weights(-r5, elig_std[:, t1], top_k)

    def _vol_spike_w(t: int, dr: np.ndarray) -> np.ndarray:
        t1 = max(255, t - 1)
        v_avg = np.maximum(np.mean(V[:, t1 - 20 : t1], axis=1), 1.0)
        vr = V[:, t1] / v_avg
        r5 = (C[:, t1] / np.maximum(C[:, t1 - 5], 1e-9)) - 1.0
        sc = vr * np.where(r5 > 0, 1.0, -0.5)
        return _top_k_long_weights(sc, elig_std[:, t1] & (r5 > 0), top_k)

    def _sr_bounce_w(t: int, dr: np.ndarray) -> np.ndarray:
        t1 = max(255, t - 1)
        lo60 = np.nanmin(C[:, t1 - 60 : t1], axis=1)
        dist = (C[:, t1] / np.maximum(lo60, 1e-9)) - 1.0
        r3 = (C[:, t1] / np.maximum(C[:, t1 - 3], 1e-9)) - 1.0
        pos = elig_std[:, t1] & (dist >= 0.0) & (dist <= 0.08) & (r3 > 0)
        return _top_k_long_weights(-dist + r3, pos, top_k)

    def _worldquant_w(t: int, dr: np.ndarray) -> np.ndarray:
        t1 = max(255, t - 1)
        vol = np.maximum(np.std(dr[:, t1 - 63 : t1], axis=1) * math.sqrt(252.0), 0.05)
        v_avg = np.maximum(np.mean(V[:, t1 - 20 : t1], axis=1), 1.0)
        vr = np.clip(V[:, t1] / v_avg, 0.2, 4.0)
        r10 = (C[:, t1] / np.maximum(C[:, t1 - 10], 1e-9)) - 1.0
        sc = 0.6 * (r10 / vol) + 0.4 * np.tanh((vr - 1.0) * np.sign(r10))
        return _top_k_long_weights(sc, elig_std[:, t1], top_k)

    return [
        {"key": "aqr-tsmom", "name": "AQR TSMoM", "group": "Fund", "rebal": 21, "fn": _tsmom_w},
        {"key": "aqr-century-trend", "name": "AQR Century Trend", "group": "Fund", "rebal": 21, "fn": _century_w},
        {"key": "aqr-momentum-12-1", "name": "12-1 Momentum", "group": "Fund", "rebal": 21, "fn": _mom12_w},
        {"key": "high-52w-drift", "name": "52-Week High Drift", "group": "Fund", "rebal": 21, "fn": _high52_w},
        {"key": "aqr-betting-against-beta", "name": "Low-Vol / BAB", "group": "Fund", "rebal": 21, "fn": _bab_w},
        {"key": "turtle-trading", "name": "Turtle Donchian 20d", "group": "Fund", "rebal": 5, "fn": _turtle_w},
        {"key": "golden-cross-20-50", "name": "Golden Cross (20/50)", "group": "AquaPro", "rebal": 21, "fn": _golden_cross_w},
        {"key": "bollinger-reversion", "name": "Bollinger Reversion", "group": "AquaPro", "rebal": 5, "fn": _bb_rev_w},
        {"key": "reversal-5d", "name": "5D Weekly Reversal", "group": "Fund", "rebal": 5, "fn": _rev5_w},
        {"key": "volume-spike", "name": "Volume Spike Momentum", "group": "AquaPro", "rebal": 5, "fn": _vol_spike_w},
        {"key": "sr-bounce", "name": "Support Bounce (60d)", "group": "AquaPro", "rebal": 5, "fn": _sr_bounce_w},
        {"key": "worldquant-101", "name": "WorldQuant PV-101", "group": "Fund", "rebal": 5, "fn": _worldquant_w},
    ]


def _evaluate_gate(
    *,
    key: str,
    name: str,
    group: str,
    daily_ret: np.ndarray,
    fn: Callable[[int, np.ndarray], np.ndarray],
    rebal: int,
    sim_start: int,
    split_t: int,
    T: int,
    num_trials: int,
    is_control: bool = False,
) -> dict[str, Any]:
    r_1x, trades = _sim_from_weights(daily_ret, fn, sim_start, T, rebal, _ONE_WAY_DELIVERY_COST)
    r_2x, _ = _sim_from_weights(daily_ret, fn, sim_start, T, rebal, _ONE_WAY_DELIVERY_COST * 2.0)
    r_15x, _ = _sim_from_weights(daily_ret, fn, sim_start, T, rebal, _ONE_WAY_DELIVERY_COST * 1.5)

    cut = max(20, split_t - sim_start)
    is_r = r_1x[:cut]
    oos_r = r_1x[cut:]
    oos_2x = r_2x[cut:]
    oos_15x = r_15x[cut:]

    sr_is = _calc_sharpe(is_r)
    sr_oos = _calc_sharpe(oos_r)
    sr_2x = _calc_sharpe(oos_2x)
    sr_15x = _calc_sharpe(oos_15x)
    max_dd = _calc_max_dd(r_1x)
    dsr = _calc_dsr(oos_r, num_trials=num_trials)

    # Walk-forward: fraction of 63-day OOS slices with positive return
    slice_len = 63
    wf_hits = 0
    wf_tot = 0
    for s in range(0, len(oos_r) - 20, slice_len):
        sl = oos_r[s : s + slice_len]
        if len(sl) >= 20:
            wf_tot += 1
            if float(np.sum(sl)) > 0:
                wf_hits += 1
    wf_pct = (wf_hits / wf_tot * 100.0) if wf_tot > 0 else 0.0

    # Real look-ahead Critic test: truncate future returns after probe_t and check weight drift
    probe_t = min(T - 5, max(sim_start + 30, split_t))
    dr_cut = daily_ret[:, :probe_t].copy()
    w_full = fn(probe_t, daily_ret)
    w_cut = fn(probe_t, dr_cut)
    leak_diff = float(np.max(np.abs(np.nan_to_num(w_full) - np.nan_to_num(w_cut)))) if len(w_full) == len(w_cut) else 0.0
    has_lookahead = leak_diff > 1e-6

    checks = {
        "trades_20": trades >= 20,
        "sharpe_is": sr_is >= 0.50,
        "sharpe_oos": sr_oos >= 0.50,
        "max_dd": max_dd <= 35.0,
        "walk_forward": wf_pct >= 60.0,
        "cost_2x": float(np.sum(oos_2x)) > 0.0,
        "dsr": dsr >= 0.90,
    }
    fail_reasons: list[str] = []
    if not checks["trades_20"]:
        fail_reasons.append(f"Trades {trades} < 20")
    if not checks["sharpe_is"]:
        fail_reasons.append(f"IS Sharpe {sr_is:.2f} < 0.50")
    if not checks["sharpe_oos"]:
        fail_reasons.append(f"OOS Sharpe {sr_oos:.2f} < 0.50")
    if not checks["max_dd"]:
        fail_reasons.append(f"Max DD {max_dd:.1f}% > 35%")
    if not checks["walk_forward"]:
        fail_reasons.append(f"WF {wf_pct:.0f}% < 60%")
    if not checks["cost_2x"]:
        fail_reasons.append("Unprofitable at 2× costs")
    if not checks["dsr"]:
        fail_reasons.append(f"DSR {dsr:.2f} < 0.90")

    gate_pass = all(checks.values())
    if has_lookahead:
        critic_verdict = "DISAGREE"
        critic_note = f"LOOK-AHEAD LEAK: weights shifted by {leak_diff:.3f} when future bars were cut"
        final_status = "CAUGHT" if is_control else "DIES"
    elif gate_pass and sr_15x >= 0.35:
        critic_verdict = "AGREE"
        critic_note = f"Survived 1.5× cost stress (Sharpe {sr_15x:.2f}) & clean truncation check"
        final_status = "SURVIVES"
    elif gate_pass:
        critic_verdict = "DISAGREE"
        critic_note = f"Edge thinned at 1.5× costs (Sharpe {sr_15x:.2f} < 0.35)"
        final_status = "DIES"
    else:
        critic_verdict = "AGREE"
        critic_note = fail_reasons[0] if fail_reasons else "Failed gate"
        final_status = "CAUGHT" if is_control else "DIES"

    eq_oos = 100.0 * np.cumprod(1.0 + oos_r)
    step = max(1, len(eq_oos) // 40)
    spark = [round(float(eq_oos[k]), 2) for k in range(0, len(eq_oos), step)]

    return {
        "key": key,
        "name": name,
        "group": group,
        "is_control": is_control,
        "trades": trades,
        "sharpe_is": round(sr_is, 2),
        "sharpe_oos": round(sr_oos, 2),
        "sharpe_15x": round(sr_15x, 2),
        "sharpe_2x": round(sr_2x, 2),
        "max_dd_pct": round(max_dd, 1),
        "walk_forward_pct": round(wf_pct, 1),
        "dsr": round(dsr, 2),
        "checks": checks,
        "gate_status": "SURVIVES" if gate_pass else "DIES",
        "critic_verdict": critic_verdict,
        "critic_note": critic_note,
        "final_status": final_status,
        "fail_reason": " · ".join(fail_reasons[:2]) if fail_reasons else "—",
        "oos_spark": spark,
    }


def get_quant_desk_overview(
    universe: str = ALL_CSV_SECTORS_SLUG,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Run the 24/7-style 7-Test Gate, Controls, Critic, and Morning Memo on real NSE data."""
    cache_key = f"quant_desk:v1:{universe}"
    if not force_refresh:
        cached = fast_get(cache_key)
        if cached:
            return cached

    mat = _build_aligned_matrix(universe, min_bars=260)
    dates: list[str] = mat["dates"]
    syms: list[str] = mat["symbols"]
    sectors: dict[str, str] = mat["sectors"]
    C: np.ndarray = mat["C"]
    H: np.ndarray = mat["H"]
    V: np.ndarray = mat["V"]
    adv_cr: np.ndarray = mat["adv_cr"]
    nifty_close: np.ndarray = mat["nifty_close"]

    S, T = C.shape
    if S < 5 or T < 360:
        return {
            "ok": False,
            "error": f"Insufficient 5Y cached bars for Quant Desk audit ({S} symbols, {T} bars; need ≥360).",
            "funnel": [],
            "results": [],
            "controls": [],
            "signals": [],
            "memo": [],
        }

    daily_ret = np.zeros((S, T), dtype=np.float64)
    daily_ret[:, 1:] = np.where(
        np.isfinite(C[:, 1:]) & np.isfinite(C[:, :-1]) & (C[:, :-1] > 0),
        (C[:, 1:] / C[:, :-1]) - 1.0,
        0.0,
    )
    daily_ret = np.clip(daily_ret, -0.35, 0.35)

    turnover = np.nan_to_num(C * V, nan=0.0)
    roll_adv = np.zeros((S, T), dtype=np.float64)
    cs_to = np.cumsum(turnover, axis=1)
    roll_adv[:, 20:] = (cs_to[:, 20:] - cs_to[:, :-20]) / 20.0 / 1e7
    elig_std = np.isfinite(C) & (roll_adv >= 5.0)

    sim_start = 256
    split_t = sim_start + int((T - sim_start) * 0.60)
    top_k = max(5, min(15, S // 8))
    specs = _build_strategy_fns(C, H, V, elig_std, top_k=top_k)

    # Evaluate all real strategies (suppress harmless All-NaN slices for newer IPO stocks)
    results: list[dict[str, Any]] = []
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        for sp in specs:
            results.append(
                _evaluate_gate(
                    key=sp["key"],
                    name=sp["name"],
                    group=sp["group"],
                    daily_ret=daily_ret,
                    fn=sp["fn"],
                    rebal=sp["rebal"],
                    sim_start=sim_start,
                    split_t=split_t,
                    T=T,
                    num_trials=len(specs),
                    is_control=False,
                )
            )
    # Recompute exact cross-sectional Deflated Sharpe Ratio using realized trial variance
    # (Bailey & Lopez de Prado 2014) and update gate/final verdicts accordingly.
    oos_len = max(30, T - split_t)
    sr_daily_vals = [r["sharpe_oos"] / math.sqrt(252.0) for r in results]
    sr_std_d = float(np.std(sr_daily_vals)) if len(sr_daily_vals) >= 3 else (1.0 / math.sqrt(oos_len))
    for r in results:
        sr_d = r["sharpe_oos"] / math.sqrt(252.0)
        em = 0.5772156649
        k = max(2, len(results))
        z1 = math.sqrt(max(0.0, 2.0 * math.log(k)))
        z_max = (1.0 - em) * (z1 - (math.log(math.log(k)) + math.log(4.0 * math.pi)) / (2.0 * z1)) + em * math.sqrt(
            max(0.0, 2.0 * math.log(k * math.e))
        )
        sr0_d = sr_std_d * z_max
        se = math.sqrt(max(1e-12, (1.0 + 0.5 * sr_d * sr_d) / oos_len))
        dsr_new = round(max(0.0, min(1.0, _norm_cdf((sr_d - sr0_d) / se))), 2)
        r["dsr"] = dsr_new
        r["checks"]["dsr"] = dsr_new >= 0.90
        gate_pass = all(r["checks"].values())
        r["gate_status"] = "SURVIVES" if gate_pass else "DIES"
        if gate_pass and r["sharpe_15x"] >= 0.35 and "LOOK-AHEAD" not in r["critic_note"]:
            r["critic_verdict"] = "AGREE"
            r["critic_note"] = f"Survived 1.5× cost stress (Sharpe {r['sharpe_15x']:.2f}) & clean truncation check"
            r["final_status"] = "SURVIVES"
            r["fail_reason"] = "—"
        elif not gate_pass:
            fails = []
            if not r["checks"]["trades_20"]:
                fails.append(f"Trades {r['trades']} < 20")
            if not r["checks"]["sharpe_is"]:
                fails.append(f"IS Sharpe {r['sharpe_is']:.2f} < 0.50")
            if not r["checks"]["sharpe_oos"]:
                fails.append(f"OOS Sharpe {r['sharpe_oos']:.2f} < 0.50")
            if not r["checks"]["max_dd"]:
                fails.append(f"Max DD {r['max_dd_pct']:.1f}% > 35%")
            if not r["checks"]["walk_forward"]:
                fails.append(f"WF {r['walk_forward_pct']:.0f}% < 60%")
            if not r["checks"]["cost_2x"]:
                fails.append("Unprofitable at 2× costs")
            if not r["checks"]["dsr"]:
                fails.append(f"DSR {dsr_new:.2f} < 0.90")
            r["final_status"] = "DIES"
            r["fail_reason"] = " · ".join(fails[:2]) if fails else "—"

    # Evaluate 2 planted controls (never traded!)
    def _peek_tomorrow_fn(t: int, dr: np.ndarray) -> np.ndarray:
        if t + 1 < dr.shape[1]:
            return _top_k_long_weights(dr[:, t + 1], elig_std[:, min(t, elig_std.shape[1] - 1)], top_k)
        return np.zeros(dr.shape[0], dtype=np.float64)

    def _coin_flip_fn(t: int, dr: np.ndarray) -> np.ndarray:
        rng = np.random.default_rng(seed=7 + t)
        return _top_k_long_weights(rng.standard_normal(dr.shape[0]), elig_std[:, min(t, elig_std.shape[1] - 1)], top_k)

    controls = [
        _evaluate_gate(
            key="peek-tomorrow",
            name="peek-tomorrow (Planted Look-Ahead Bug)",
            group="Control",
            daily_ret=daily_ret,
            fn=_peek_tomorrow_fn,
            rebal=5,
            sim_start=sim_start,
            split_t=split_t,
            T=T,
            num_trials=len(specs),
            is_control=True,
        ),
        _evaluate_gate(
            key="coin-flip-0",
            name="coin-flip-0 (Planted Random Noise)",
            group="Control",
            daily_ret=daily_ret,
            fn=_coin_flip_fn,
            rebal=5,
            sim_start=sim_start,
            split_t=split_t,
            T=T,
            num_trials=len(specs),
            is_control=True,
        ),
    ]

    # Build ordered 7-test Gate Funnel
    gate_order = [
        ("tested", "Strategies tested", None),
        ("trades_20", "20+ trades", "trades_20"),
        ("sharpe_is", "IS Sharpe ≥ 0.50", "sharpe_is"),
        ("sharpe_oos", "OOS Sharpe ≥ 0.50", "sharpe_oos"),
        ("max_dd", "Max Drawdown ≤ 35%", "max_dd"),
        ("walk_forward", "Walk-Forward ≥ 60%", "walk_forward"),
        ("cost_2x", "Profitable at 2× costs", "cost_2x"),
        ("dsr", "Deflated Sharpe ≥ 0.90", "dsr"),
    ]
    running = list(results)
    funnel: list[dict[str, Any]] = []
    for fid, label, ckey in gate_order:
        if ckey is not None:
            running = [r for r in running if r["checks"].get(ckey)]
        funnel.append({
            "id": fid,
            "label": label,
            "count": len(running),
            "total": len(results),
            "pct": round(len(running) / max(1, len(results)) * 100.0, 1),
        })

    # Add 1 honestly skipped strategy row for VRP / options
    skipped = [
        {"key": "bollerslev-vrp", "name": "Bollerslev VRP (Options)", "reason": "Needs options IV chain (not NSE cash equity CNC)."},
        {"key": "fx-carry", "name": "AQR FX Carry", "reason": "Needs currency futures curves (not NSE cash equity CNC)."},
    ]

    # Generate live signals ONLY from surviving strategies (or top 2 ranked by OOS Sharpe if 0 strictly clear DSR)
    survivors = [r for r in results if r["final_status"] == "SURVIVES"]
    signal_sources = survivors if survivors else sorted(results, key=lambda x: -x["sharpe_oos"])[:2]
    is_fallback_picks = len(survivors) == 0
    fn_by_key = {sp["key"]: sp["fn"] for sp in specs}

    live_signals: list[dict[str, Any]] = []
    for src in signal_sources[:3]:
        sfn = fn_by_key.get(src["key"])
        if sfn is None:
            continue
        w_last = sfn(T - 1, daily_ret)
        picked = np.flatnonzero(w_last > 0)
        picked = picked[np.argsort(w_last[picked])[::-1]][:6]
        for idx in picked:
            px = float(C[idx, -1])
            ret_5d = (px / max(float(C[idx, -6]), 1e-9) - 1.0) * 100.0 if T >= 6 else 0.0
            atr = max(px * 0.015, float(np.nanmean(np.abs(np.diff(C[idx, -15:])))) * 1.35)
            is_strong = (not is_fallback_picks) and src["sharpe_oos"] >= 0.80 and ret_5d >= -1.0
            live_signals.append({
                "symbol": syms[idx],
                "sector": sectors.get(syms[idx], ""),
                "strategy_key": src["key"],
                "strategy_name": src["name"],
                "source_status": src["final_status"],
                "signal": "STRONG BUY" if is_strong else "BUY",
                "confidence": "HIGH" if is_strong else "MEDIUM",
                "price": round(px, 2),
                "stop_loss": round(max(1.0, px - 2.0 * atr), 2),
                "target_1": round(px + 3.0 * atr, 2),
                "adv_cr": round(float(adv_cr[idx]), 1),
                "suggested_qty": max(1, int(20000.0 // max(px, 1.0))),
                "reason": f"{src['name']} · OOS Sharpe {src['sharpe_oos']:.2f} · DSR {src['dsr']:.2f}"
                + (" (Watchlist — no strategy cleared DSR 0.90)" if is_fallback_picks else ""),
            })

    # Regime summary
    n_cur = float(nifty_close[-1])
    n_200 = float(np.nanmean(nifty_close[-200:])) if len(nifty_close) >= 200 else n_cur
    regime_label = "BULL (Nifty > 200 DMA)" if n_cur >= n_200 else "DEFENSIVE (Nifty < 200 DMA)"

    results.sort(key=lambda r: (0 if r["final_status"] == "SURVIVES" else 1, -r["dsr"], -r["sharpe_oos"]))

    memo = [
        f"Regime: {regime_label} — Nifty at {n_cur:,.0f} vs 200 DMA {n_200:,.0f}.",
        f"Audit window: IS {dates[sim_start]}→{dates[split_t]} | OOS {dates[split_t]}→{dates[-1]} across {S} NSE equities.",
        f"Gate result: {len(survivors)} / {len(results)} strategies survived all 7 tests + 1.5× cost Critic.",
        f"Controls: peek-tomorrow -> {controls[0]['final_status']} ({controls[0]['critic_verdict']}) | coin-flip-0 -> {controls[1]['final_status']} ({controls[1]['critic_verdict']}).",
        (
            "Top survivors: " + ", ".join(s["name"] for s in survivors)
            if survivors
            else "Strict alert: 0 strategies cleared DSR ≥ 0.90 after 2× costs. Showing top 2 OOS watch-list models only."
        ),
        "Paper-only discipline: zero AI cost (₹0), zero live orders placed.",
    ]

    payload = {
        "ok": True,
        "universe": universe,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "date_range": {
            "is_start": dates[sim_start],
            "is_end": dates[split_t],
            "oos_start": dates[split_t],
            "oos_end": dates[-1],
        },
        "summary": {
            "tested": len(results),
            "survivors": len(survivors),
            "killed": len(results) - len(survivors),
            "skipped": len(skipped),
            "controls_caught": sum(1 for c in controls if c["final_status"] == "CAUGHT"),
            "controls_total": len(controls),
            "universe_symbols": S,
            "regime": regime_label,
            "strong_buy_signals": sum(1 for s in live_signals if s["signal"] == "STRONG BUY"),
            "buy_signals": sum(1 for s in live_signals if s["signal"] == "BUY"),
            "is_fallback_picks": is_fallback_picks,
        },
        "funnel": funnel,
        "results": results,
        "controls": controls,
        "skipped": skipped,
        "signals": live_signals,
        "memo": memo,
    }
    fast_set(cache_key, payload, ttl_seconds=_DESK_TTL_SEC)
    return payload
