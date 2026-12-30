"""Institutional Quantitative Strategy & Stat-Arb Engine for NSE Cash Equities.

Adapts proven equity, multi-asset, and calendar/microstructure strategies to
Indian NSE equities with strict zero-lookahead construction and real NSE
statutory transaction cost modeling (`backend.quant_risk`):
  1. Factor Rotation: Residual Momentum, 12-1 Cross-Sectional Momentum,
     52-Week High Drift, Cost-Aware 5D Reversal, and Low-Volatility / BAB.
  2. NSE Sector Pairs Trading & Ornstein-Uhlenbeck Half-Life Stat-Arb.
  3. Portfolio Volatility Targeting + 210-DMA Regime Filter + Sector Risk Parity.
  4. Turn-of-Month Inflow Window & Overnight-vs-Intraday Session Decomposition.
"""

from __future__ import annotations

from datetime import datetime, timezone
import math
import warnings
from typing import Any, Optional

import numpy as np
import orjson
import pandas as pd

from backend.db import ensure_db, get_db
from backend.fast_store import fast_db_scope, fast_get, fast_set, get_redis_client
from backend.quant_risk import estimate_nse_roundtrip_cost
from backend.sector_catalog import ALL_CSV_SECTORS_SLUG, NSE_CSV_SECTORS
from tradingagents.utils.ticker import normalize_ticker

# Approximate one-way institutional cash-equity friction (~12.5 bps per side = ~25 bps RT)
_ONE_WAY_DELIVERY_COST = 0.00125
_PAIR_ROUNDTRIP_COST = 0.0024


def _safe_float(v: Any, default: float = 0.0) -> float:
    try:
        f = float(v)
        return f if math.isfinite(f) else default
    except Exception:
        return default


def _build_sector_map() -> dict[str, str]:
    out: dict[str, str] = {}
    for meta in NSE_CSV_SECTORS.values():
        short_name = str(meta.get("short_name") or meta.get("name") or "")
        for sym in meta.get("symbols") or []:
            out[str(sym).strip().upper()] = short_name
    return out


def _load_5y_rows_batch(tickers: list[str], *, allow_network: bool = True) -> dict[str, list]:
    """Load 5Y daily OHLCV rows and overlay fresher 2Y/1Y bars by date (Redis L2 -> SQLite -> market_cache)."""
    ensure_db()
    req_syms = list(dict.fromkeys([normalize_ticker(t) for t in tickers if t] + ["^NSEI"]))
    base_by_sym: dict[str, dict[str, list]] = {}

    def _merge_rows(sym: str, parsed: list, *, overwrite: bool) -> None:
        if not parsed:
            return
        bucket = base_by_sym.setdefault(sym, {})
        for row in parsed:
            if not row or len(row) < 5 or row[4] is None:
                continue
            dt = str(row[0])[:10]
            if overwrite or dt not in bucket:
                bucket[dt] = row

    # Step 1: Load longest history first (5y -> 2y -> 1y), overlaying fresher bars
    loaded_periods: dict[str, set[str]] = {}
    try:
        r = get_redis_client()
        if r is not None:
            scope = fast_db_scope()
            for period, overwrite in (("5y", False), ("2y", True), ("1y", True)):
                for i in range(0, len(req_syms), 400):
                    chunk = req_syms[i : i + 400]
                    rkeys = [f"aquapro:ohlcv:{scope}:{s}|{period}|1d" for s in chunk]
                    raws = r.mget(rkeys)
                    for sym, raw in zip(chunk, raws):
                        if not raw:
                            continue
                        try:
                            parsed = orjson.loads(raw)
                            if parsed and len(parsed) >= 20:
                                _merge_rows(sym, parsed, overwrite=overwrite)
                                loaded_periods.setdefault(sym, set()).add(period)
                        except Exception:
                            continue
    except Exception:
        pass

    with get_db() as conn:
        for period, overwrite in (("5y", False), ("2y", True), ("1y", True)):
            missing = [s for s in req_syms if period not in loaded_periods.get(s, ())]
            if not missing:
                continue
            for i in range(0, len(missing), 400):
                chunk = missing[i : i + 400]
                ph = ",".join("?" for _ in chunk)
                db_rows = conn.execute(
                    f"""SELECT symbol, ohlcv_json FROM market_ohlcv_cache
                        WHERE period = ? AND interval = '1d' AND symbol IN ({ph})""",
                    [period, *chunk],
                ).fetchall()
                for row in db_rows:
                    sym = str(row["symbol"])
                    if not row["ohlcv_json"]:
                        continue
                    try:
                        parsed = orjson.loads(row["ohlcv_json"])
                        if parsed and len(parsed) >= 20:
                            _merge_rows(sym, parsed, overwrite=overwrite)
                            loaded_periods.setdefault(sym, set()).add(period)
                    except Exception:
                        continue

    rows_by_sym: dict[str, list] = {
        sym: [bucket[d] for d in sorted(bucket.keys())]
        for sym, bucket in base_by_sym.items()
        if len(bucket) >= 60
    }
    remaining = [s for s in req_syms if s not in rows_by_sym]
    if allow_network and remaining:
        try:
            from backend.market_cache import get_history

            for sym in remaining[:25]:
                df = get_history(sym, period="5y", interval="1d", force_refresh=False)
                if df is not None and not df.empty:
                    opens = df["Open"].tolist() if "Open" in df.columns else df["Close"].tolist()
                    highs = df["High"].tolist() if "High" in df.columns else df["Close"].tolist()
                    lows = df["Low"].tolist() if "Low" in df.columns else df["Close"].tolist()
                    closes = df["Close"].tolist()
                    vols = df["Volume"].tolist() if "Volume" in df.columns else [0.0] * len(closes)
                    rows_by_sym[sym] = [
                        [str(idx)[:10], float(o or c), float(h or c), float(l or c), float(c), float(v or 0.0)]
                        for idx, o, h, l, c, v in zip(df.index, opens, highs, lows, closes, vols)
                    ]
        except Exception:
            pass

    return rows_by_sym


def _build_aligned_matrix(universe_key: str, *, min_bars: int = 260, allow_network: bool = True) -> dict[str, Any]:
    """Align cached 5Y NSE equity OHLCV bars onto master ^NSEI trading calendar."""
    from backend.scanner import UNIVERSES
    from backend.universe_store import resolve_universe_tickers

    tickers = resolve_universe_tickers(universe_key, base_universes=UNIVERSES, default_key=ALL_CSV_SECTORS_SLUG)
    raw_map = _load_5y_rows_batch(tickers, allow_network=allow_network)

    # Parse clean arrays per stock
    stocks: dict[str, tuple[list[str], np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = {}
    nifty_rows = raw_map.get("^NSEI") or []
    all_dates_set: set[str] = set()

    def _parse(rows: list) -> tuple[list[str], np.ndarray, np.ndarray, np.ndarray, np.ndarray] | None:
        clean = [
            r
            for r in rows
            if len(r) >= 5
            and r[4] is not None
            and float(r[4]) > 0
        ]
        if len(clean) < 60:
            return None
        dates = [str(r[0])[:10] for r in clean]
        o = np.array([float(r[1] if r[1] and float(r[1]) > 0 else r[4]) for r in clean], dtype=np.float64)
        h = np.array([float(r[2] if r[2] and float(r[2]) >= float(r[4]) else r[4]) for r in clean], dtype=np.float64)
        c = np.array([float(r[4]) for r in clean], dtype=np.float64)
        v = np.array([float(r[5] or 0.0) if len(r) > 5 else 0.0 for r in clean], dtype=np.float64)
        return dates, o, h, c, v

    seen: set[str] = set()
    for raw_t in tickers:
        clean_sym = str(raw_t or "").strip().upper().replace(".NS", "").replace(".BO", "")
        if not clean_sym or clean_sym in seen:
            continue
        seen.add(clean_sym)
        rows = raw_map.get(normalize_ticker(clean_sym)) or raw_map.get(clean_sym)
        if not rows:
            continue
        parsed = _parse(rows)
        if parsed and len(parsed[0]) >= min_bars:
            stocks[clean_sym] = parsed
            all_dates_set.update(parsed[0])

    nifty_parsed = _parse(nifty_rows) if nifty_rows else None
    if nifty_parsed:
        master_dates = nifty_parsed[0]
    else:
        master_dates = sorted(all_dates_set)

    date_to_idx = {d: i for i, d in enumerate(master_dates)}
    T = len(master_dates)
    sym_list = sorted(stocks.keys())
    S = len(sym_list)

    O = np.full((S, T), np.nan, dtype=np.float64)
    H = np.full((S, T), np.nan, dtype=np.float64)
    C = np.full((S, T), np.nan, dtype=np.float64)
    V = np.full((S, T), np.nan, dtype=np.float64)

    for si, sym in enumerate(sym_list):
        dates, o_arr, h_arr, c_arr, v_arr = stocks[sym]
        for k, dt in enumerate(dates):
            ti = date_to_idx.get(dt)
            if ti is not None:
                O[si, ti] = o_arr[k]
                H[si, ti] = h_arr[k]
                C[si, ti] = c_arr[k]
                V[si, ti] = v_arr[k]

    # Forward-fill single-day stock holidays onto Nifty trading calendar (never backward fill!)
    for si in range(S):
        last_c = np.nan
        last_o = np.nan
        last_h = np.nan
        for ti in range(T):
            if np.isfinite(C[si, ti]):
                last_c = C[si, ti]
                last_o = O[si, ti]
                last_h = H[si, ti]
            elif np.isfinite(last_c):
                C[si, ti] = last_c
                O[si, ti] = last_o
                H[si, ti] = last_h
                V[si, ti] = 0.0

    # Benchmark series aligned on master_dates
    if nifty_parsed:
        n_open = nifty_parsed[1]
        n_close = nifty_parsed[3]
    else:
        n_close = np.nanmean(C, axis=0)
        n_open = np.nanmean(O, axis=0)

    # Trailing 20d ADV in INR Crores at latest bar
    adv_cr = np.zeros(S, dtype=np.float64)
    if T >= 20:
        tail_val = np.nan_to_num(C[:, -20:] * V[:, -20:], nan=0.0)
        adv_cr = np.mean(tail_val, axis=1) / 1e7

    return {
        "dates": master_dates,
        "symbols": sym_list,
        "sectors": _build_sector_map(),
        "O": O,
        "H": H,
        "C": C,
        "V": V,
        "adv_cr": adv_cr,
        "nifty_open": n_open,
        "nifty_close": n_close,
    }


def _perf_stats(daily_rets: np.ndarray, *, total_turnover_frac: float = 0.0, years: float = 1.0) -> dict[str, float]:
    """Compute CAGR, Sharpe, Sortino, Max Drawdown, and Win Period % from daily portfolio returns."""
    r = np.where(np.isfinite(daily_rets), daily_rets, 0.0)
    n = len(r)
    if n < 5:
        return {"cagr_pct": 0.0, "sharpe": 0.0, "sortino": 0.0, "max_dd_pct": 0.0, "win_days_pct": 0.0}
    eq = np.cumprod(1.0 + r)
    yrs = max(years, n / 252.0)
    tot_mult = float(eq[-1])
    cagr = ((tot_mult ** (1.0 / yrs)) - 1.0) * 100.0 if tot_mult > 0 else -99.0
    std = float(np.std(r))
    sharpe = (float(np.mean(r)) / std * math.sqrt(252.0)) if std > 1e-12 else 0.0
    neg = r[r < 0]
    dn_std = float(np.std(neg)) if len(neg) > 2 else std
    sortino = (float(np.mean(r)) / dn_std * math.sqrt(252.0)) if dn_std > 1e-12 else 0.0
    peak = np.maximum.accumulate(eq)
    dd = (eq / np.maximum(peak, 1e-12) - 1.0) * 100.0
    max_dd = float(np.min(dd))
    win_days = float(np.mean(r > 0) * 100.0)
    return {
        "cagr_pct": round(cagr, 2),
        "sharpe": round(sharpe, 2),
        "sortino": round(sortino, 2),
        "max_dd_pct": round(max_dd, 2),
        "win_days_pct": round(win_days, 1),
    }


def _run_portfolio_sim(
    daily_stock_rets: np.ndarray,
    rebal_indices: list[int],
    score_matrix: np.ndarray,
    *,
    top_n: int,
    eligible_mask: Optional[np.ndarray] = None,
    one_way_cost: float = _ONE_WAY_DELIVERY_COST,
) -> tuple[np.ndarray, np.ndarray, float, float]:
    """Simulate zero-lookahead periodic rebalance long-only top-N portfolio net of NSE costs."""
    S, T = daily_stock_rets.shape
    start_t = rebal_indices[0]
    net_rets = np.zeros(T, dtype=np.float64)
    gross_rets = np.zeros(T, dtype=np.float64)
    w_cur = np.zeros(S, dtype=np.float64)
    turnovers: list[float] = []
    rebal_set = set(rebal_indices)

    for t in range(start_t, T):
        # Portfolio earns yesterday's close -> today's close return before closing rebalance
        if np.any(w_cur > 0):
            r_t = np.where(np.isfinite(daily_stock_rets[:, t]), daily_stock_rets[:, t], 0.0)
            gr = float(np.dot(w_cur, r_t))
            gross_rets[t] = gr
            net_rets[t] = gr
            # Drift weights passively with returns
            drifted = w_cur * (1.0 + r_t)
            tot_w = float(np.sum(drifted))
            if tot_w > 1e-12:
                w_cur = drifted / tot_w

        if t in rebal_set:
            sc = score_matrix[:, t].copy()
            valid = np.isfinite(sc)
            if eligible_mask is not None:
                valid = valid & eligible_mask[:, t]
            valid_idxs = np.flatnonzero(valid)
            w_new = np.zeros(S, dtype=np.float64)
            if len(valid_idxs) >= max(3, top_n // 2):
                k = min(top_n, len(valid_idxs))
                best = valid_idxs[np.argsort(sc[valid_idxs])[-k:]]
                w_new[best] = 1.0 / k
                turnover_one_way = 0.5 * float(np.sum(np.abs(w_new - w_cur)))
                cost = float(np.sum(np.abs(w_new - w_cur))) * one_way_cost
                net_rets[t] -= cost
                turnovers.append(turnover_one_way * 100.0)
                w_cur = w_new

    avg_to = float(np.mean(turnovers)) if turnovers else 0.0
    total_cost_drag = float(np.sum(gross_rets[start_t:] - net_rets[start_t:])) * (
        252.0 / max(1, T - start_t)
    ) * 100.0
    return net_rets[start_t:], gross_rets[start_t:], avg_to, total_cost_drag


def analyze_quant_factors(universe: str = ALL_CSV_SECTORS_SLUG, force_refresh: bool = False) -> dict[str, Any]:
    """Backtest & rank live picks for Residual Mom, 12-1 Mom, 52W High, Low-Vol/BAB, and 5D Reversal."""
    from backend.scanner import UNIVERSES
    from backend.universe_store import canonicalize_universe_slug

    universe_key = canonicalize_universe_slug(
        universe or ALL_CSV_SECTORS_SLUG,
        base_universes=UNIVERSES,
        default_key=ALL_CSV_SECTORS_SLUG,
    )
    cache_key = f"quant_factors:v1:{universe_key}"
    if not force_refresh:
        cached = fast_get(cache_key)
        if isinstance(cached, dict) and cached.get("strategies"):
            return cached

    mat = _build_aligned_matrix(universe_key, min_bars=260)
    dates = mat["dates"]
    syms = mat["symbols"]
    sectors = mat["sectors"]
    C = mat["C"]
    H = mat["H"]
    V = mat["V"]
    adv_cr = mat["adv_cr"]
    nifty_c = mat["nifty_close"]
    S, T = C.shape

    if S < 6 or T < 290:
        return {"error": f"Insufficient multi-year history in {universe_key} ({S} stocks, {T} bars)"}

    daily_ret = np.full((S, T), np.nan, dtype=np.float64)
    daily_ret[:, 1:] = C[:, 1:] / np.maximum(C[:, :-1], 1e-9) - 1.0
    nifty_ret = np.zeros(T, dtype=np.float64)
    nifty_ret[1:] = nifty_c[1:] / np.maximum(nifty_c[:-1], 1e-9) - 1.0

    # Liquidity mask per bar (>= ₹5 Cr/day for monthly factors, >= ₹25 Cr/day for weekly reversal)
    rolling_val = np.nan_to_num(C * V, nan=0.0)
    adv_series = np.zeros((S, T), dtype=np.float64)
    for t in range(20, T):
        adv_series[:, t] = np.mean(rolling_val[:, t - 19 : t + 1], axis=1) / 1e7
    elig_std = adv_series >= 5.0
    elig_rev = adv_series >= 25.0

    # Score matrices [S, T] computed strictly causally up to bar t
    sc_mom = np.full((S, T), np.nan, dtype=np.float64)
    sc_res_mom = np.full((S, T), np.nan, dtype=np.float64)
    sc_52w = np.full((S, T), np.nan, dtype=np.float64)
    sc_low_vol = np.full((S, T), np.nan, dtype=np.float64)
    sc_rev5 = np.full((S, T), np.nan, dtype=np.float64)

    # Extra latest-day snapshot vectors for live leaderboard display
    latest_beta = np.ones(S, dtype=np.float64)
    latest_vol = np.full(S, 30.0, dtype=np.float64)
    latest_52w = np.zeros(S, dtype=np.float64)
    latest_mom = np.zeros(S, dtype=np.float64)

    start_bar = 255
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        for t in range(start_bar, T):
            # 12-1 momentum: t-21 vs t-252
            sc_mom[:, t] = C[:, t - 21] / np.maximum(C[:, t - 252], 1e-9) - 1.0
            # 52W High proximity
            hi_252 = np.nanmax(H[:, t - 251 : t + 1], axis=1)
            sc_52w[:, t] = C[:, t] / np.maximum(hi_252, 1e-9)
            # 5D Reversal
            sc_rev5[:, t] = -(C[:, t] / np.maximum(C[:, t - 5], 1e-9) - 1.0)

            # Volatility & Nifty Beta (trailing 252d) — compute every 10 bars or latest for speed
            if t % 10 == 0 or t == T - 1:
                r_win = daily_ret[:, t - 251 : t + 1]
                obs_cnt = np.sum(np.isfinite(r_win), axis=1)
                enough_obs = obs_cnt >= 120
                m_win = nifty_ret[t - 251 : t + 1]
                m_var = float(np.var(m_win)) or 1e-8
                m_mu = float(np.mean(m_win))
                vol_ann = np.nanstd(r_win, axis=1) * math.sqrt(252.0) * 100.0
                r_dm = r_win - np.nanmean(r_win, axis=1, keepdims=True)
                m_dm = m_win - m_mu
                cov_m = np.nanmean(r_dm * m_dm[None, :], axis=1)
                beta_vec = np.clip(cov_m / m_var, -0.5, 3.0)

                lv_score = np.where(enough_obs, -(0.65 * vol_ann + 0.35 * beta_vec * 20.0), np.nan)
                sc_low_vol[:, t] = lv_score

                res_win = r_win[:, :-21] - beta_vec[:, None] * m_win[:-21][None, :]
                res_sum = np.nansum(res_win, axis=1)
                res_std = np.nanstd(res_win, axis=1) * math.sqrt(max(1, res_win.shape[1])) + 1e-6
                sc_res_mom[:, t] = np.where(enough_obs, res_sum / res_std, np.nan)

                if t == T - 1:
                    latest_beta = np.where(np.isfinite(beta_vec), beta_vec, 1.0)
                    latest_vol = np.where(np.isfinite(vol_ann), vol_ann, 30.0)
                    latest_52w = np.where(np.isfinite(sc_52w[:, t]), sc_52w[:, t] * 100.0, 0.0)
                    latest_mom = np.where(np.isfinite(sc_mom[:, t]), sc_mom[:, t] * 100.0, 0.0)

    # Monthly rebalance indices (first available trading day each month >= start_bar)
    month_rebals: list[int] = []
    prev_ym = ""
    for t in range(start_bar, T - 1):
        ym = dates[t][:7]
        if ym != prev_ym:
            month_rebals.append(t)
            prev_ym = ym

    # Forward-fill sc_low_vol & sc_res_mom cleanly from every 10th bar so monthly dates always have causal scores
    for mat_sc in (sc_low_vol, sc_res_mom):
        last_col = np.full(S, np.nan, dtype=np.float64)
        for t in range(start_bar, T):
            if np.any(np.isfinite(mat_sc[:, t])):
                last_col = mat_sc[:, t]
            else:
                mat_sc[:, t] = last_col

    weekly_rebals = list(range(start_bar, T - 1, 5))
    top_n = max(5, min(25, S // 5))
    sim_start = month_rebals[0]
    sim_dates = dates[sim_start:]
    yrs = len(sim_dates) / 252.0

    configs = [
        {
            "key": "residual_mom",
            "name": "Residual Momentum (Idiosyncratic 12-1)",
            "citation": "Blitz, Huij & Martens (2011)",
            "rebalance": "Monthly",
            "rebals": month_rebals,
            "scores": sc_res_mom,
            "elig": elig_std,
            "desc": "Strips Nifty market beta before ranking 12-1 momentum to cut crash risk.",
        },
        {
            "key": "mom_12_1",
            "name": "12-1 Cross-Sectional Momentum",
            "citation": "Jegadeesh & Titman (1993)",
            "rebalance": "Monthly",
            "rebals": month_rebals,
            "scores": sc_mom,
            "elig": elig_std,
            "desc": "Buys top 20% performers over last 12 months skipping the latest 1 month.",
        },
        {
            "key": "high_52w",
            "name": "52-Week High Drift",
            "citation": "George & Hwang (2004)",
            "rebalance": "Monthly",
            "rebals": month_rebals,
            "scores": sc_52w,
            "elig": elig_std,
            "desc": "Ranks stocks closest to their 52-week high; anchors institutional breakout drift.",
        },
        {
            "key": "low_vol_bab",
            "name": "Low Volatility & Betting Against Beta",
            "citation": "Ang et al. (2006) / Frazzini & Pedersen (2014)",
            "rebalance": "Monthly",
            "rebals": month_rebals,
            "scores": sc_low_vol,
            "elig": elig_std,
            "desc": "Selects lowest-volatility, lowest-Nifty-beta liquid compounders for high Sharpe.",
        },
        {
            "key": "reversal_5d",
            "name": "5-Day Weekly Reversal (Liquid ₹25Cr+)",
            "citation": "Jegadeesh (1990) / Lehmann (1990)",
            "rebalance": "Weekly",
            "rebals": weekly_rebals,
            "scores": sc_rev5,
            "elig": elig_rev,
            "desc": "Buys sharpest 5-day pullbacks in ₹25Cr+ ADV leaders; net of NSE statutory costs.",
        },
    ]

    strategies_out: list[dict[str, Any]] = []
    curve_cols: dict[str, np.ndarray] = {}

    for cfg in configs:
        net_r, gross_r, avg_to, drag = _run_portfolio_sim(
            daily_ret,
            cfg["rebals"],  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            cfg["scores"],  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            top_n=top_n,
            eligible_mask=cfg["elig"],  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            one_way_cost=_ONE_WAY_DELIVERY_COST,
        )
        # Align all curves onto sim_dates cleanly
        offset = sim_start - cfg["rebals"][0]  # type: ignore[index]  # TODO: fix pre-existing mypy error
        if offset > 0:
            net_r = net_r[offset:]
            gross_r = gross_r[offset:]
        st_net = _perf_stats(net_r, years=yrs)
        st_gross = _perf_stats(gross_r, years=yrs)
        curve_cols[cfg["key"]] = 100.0 * np.cumprod(1.0 + net_r)  # type: ignore[index]  # TODO: fix pre-existing mypy error

        # Live top-12 picks at T - 1
        sc_last = cfg["scores"][:, -1]  # type: ignore[index]  # TODO: fix pre-existing mypy error
        elig_last = cfg["elig"][:, -1] & np.isfinite(sc_last)  # type: ignore[index]  # TODO: fix pre-existing mypy error
        v_idx = np.flatnonzero(elig_last)
        if len(v_idx) == 0:
            v_idx = np.flatnonzero(np.isfinite(sc_last))
        best = v_idx[np.argsort(sc_last[v_idx])[-12:][::-1]]
        base_stat_pct = float(estimate_nse_roundtrip_cost(200000.0, mode="delivery").get("statutory_pct") or 0.24)
        picks = []
        for idx in best:
            px = float(C[idx, -1])
            adv_val_cr = max(0.5, float(adv_cr[idx]))
            imp_pct = min(2.0, 0.05 + 0.5 * math.sqrt(200000.0 / (adv_val_cr * 1e7)) * 100.0)
            picks.append(
                {
                    "symbol": syms[idx],
                    "sector": sectors.get(syms[idx], ""),
                    "price": round(px, 2),
                    "score_val": round(float(sc_last[idx]), 3),
                    "mom_12_1_pct": round(float(latest_mom[idx]), 1),
                    "dist_52w_pct": round(float(latest_52w[idx]) - 100.0, 1),
                    "ann_vol_pct": round(float(latest_vol[idx]), 1),
                    "beta_nifty": round(float(latest_beta[idx]), 2),
                    "adv_cr": round(float(adv_cr[idx]), 1),
                    "ret_5d_pct": round(float((C[idx, -1] / max(C[idx, -6], 1e-9) - 1.0) * 100.0), 2),
                    "est_cost_pct": round(base_stat_pct + imp_pct, 2),
                }
            )

        strategies_out.append(
            {
                "key": cfg["key"],
                "name": cfg["name"],
                "citation": cfg["citation"],
                "rebalance": cfg["rebalance"],
                "description": cfg["desc"],
                "portfolio_size": top_n,
                "net_cagr_pct": st_net["cagr_pct"],
                "gross_cagr_pct": st_gross["cagr_pct"],
                "sharpe": st_net["sharpe"],
                "sortino": st_net["sortino"],
                "max_dd_pct": st_net["max_dd_pct"],
                "win_days_pct": st_net["win_days_pct"],
                "avg_turnover_pct": round(avg_to, 1),
                "cost_drag_ann_pct": round(drag, 2),
                "top_picks": picks,
            }
        )

    # Benchmarks: Nifty 50 & Equal-Weight Universe
    nifty_sim_r = nifty_ret[sim_start:]
    nifty_stats = _perf_stats(nifty_sim_r, years=yrs)
    curve_cols["nifty50"] = 100.0 * np.cumprod(1.0 + nifty_sim_r)

    eq_univ_r = np.nanmean(np.where(elig_std[:, sim_start:], daily_ret[:, sim_start:], np.nan), axis=0)
    eq_univ_r = np.where(np.isfinite(eq_univ_r), eq_univ_r, 0.0)
    eq_stats = _perf_stats(eq_univ_r, years=yrs)

    # Composite Multi-Factor Rank (Residual Mom + 52W High + Low-Vol/BAB average percentile)
    def _rank01(arr: np.ndarray) -> np.ndarray:
        out = np.full(S, 0.5, dtype=np.float64)
        m = np.isfinite(arr)
        if np.sum(m) >= 5:
            out[m] = np.argsort(np.argsort(arr[m])) / max(1, int(np.sum(m)) - 1)
        return out

    comp = (
        0.40 * _rank01(sc_res_mom[:, -1])
        + 0.35 * _rank01(sc_52w[:, -1])
        + 0.25 * _rank01(sc_low_vol[:, -1])
    )
    comp_mask = elig_std[:, -1] & np.isfinite(sc_res_mom[:, -1]) & np.isfinite(sc_52w[:, -1])
    c_idxs = np.flatnonzero(comp_mask)
    c_best = c_idxs[np.argsort(comp[c_idxs])[-20:][::-1]]
    composite_picks = [
        {
            "symbol": syms[idx],
            "sector": sectors.get(syms[idx], ""),
            "price": round(float(C[idx, -1]), 2),
            "composite_score": round(float(comp[idx] * 100.0), 1),
            "mom_12_1_pct": round(float(latest_mom[idx]), 1),
            "dist_52w_pct": round(float(latest_52w[idx]) - 100.0, 1),
            "ann_vol_pct": round(float(latest_vol[idx]), 1),
            "beta_nifty": round(float(latest_beta[idx]), 2),
            "adv_cr": round(float(adv_cr[idx]), 1),
        }
        for idx in c_best
    ]

    # Sample ~110 points along equity curves for crisp lightweight SVG charts
    step = max(1, len(sim_dates) // 110)
    s_idxs = list(range(0, len(sim_dates), step))
    if s_idxs[-1] != len(sim_dates) - 1:
        s_idxs.append(len(sim_dates) - 1)
    equity_curve = []
    for k in s_idxs:
        row = {"d": sim_dates[k]}
        for col_k, arr in curve_cols.items():
            row[col_k] = round(float(arr[k]), 2)
        equity_curve.append(row)

    payload = {
        "universe": universe_key,
        "stocks_analyzed": S,
        "start_date": sim_dates[0],
        "end_date": sim_dates[-1],
        "years": round(yrs, 2),
        "benchmarks": {
            "nifty50": nifty_stats,
            "equal_weight": eq_stats,
        },
        "strategies": strategies_out,
        "composite_alpha_picks": composite_picks,
        "equity_curve": equity_curve,
    }
    fast_set(cache_key, payload, ttl_seconds=900)
    return payload


def analyze_vol_target_portfolio(
    universe: str = ALL_CSV_SECTORS_SLUG,
    target_vol_pct: float = 15.0,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Backtest Volatility Targeting + 210-DMA Regime Cash Filter + Sector Risk Parity."""
    from backend.scanner import UNIVERSES
    from backend.universe_store import canonicalize_universe_slug

    universe_key = canonicalize_universe_slug(
        universe or ALL_CSV_SECTORS_SLUG,
        base_universes=UNIVERSES,
        default_key=ALL_CSV_SECTORS_SLUG,
    )
    tv = max(8.0, min(30.0, float(target_vol_pct or 15.0)))
    cache_key = f"quant_voltarget:v1:{universe_key}:{tv:.1f}"
    if not force_refresh:
        cached = fast_get(cache_key)
        if isinstance(cached, dict) and cached.get("modes"):
            return cached

    mat = _build_aligned_matrix(universe_key, min_bars=220)
    dates = mat["dates"]
    syms = mat["symbols"]
    sym_to_i = {s: i for i, s in enumerate(syms)}
    C = mat["C"]
    nc = mat["nifty_close"]
    T = len(dates)

    if T < 240:
        return {"error": "Insufficient history for 210-DMA & volatility targeting"}

    r = np.zeros(T, dtype=np.float64)
    r[1:] = nc[1:] / np.maximum(nc[:-1], 1e-9) - 1.0
    ewma_vol = np.full(T, 0.15, dtype=np.float64)
    var = float(np.var(r[1:22])) or (0.15 / math.sqrt(252.0)) ** 2
    alpha = 2.0 / 21.0
    for t in range(1, T):
        var = alpha * (r[t] ** 2) + (1.0 - alpha) * var
        ewma_vol[t] = math.sqrt(max(var, 1e-10)) * math.sqrt(252.0)

    sma210 = np.full(T, np.nan, dtype=np.float64)
    for t in range(209, T):
        sma210[t] = float(np.mean(nc[t - 209 : t + 1]))

    start_t = 215
    target_v = tv / 100.0
    r_bh = r[start_t:].copy()
    r_vt = np.zeros(T - start_t, dtype=np.float64)
    r_vt_gtaa = np.zeros(T - start_t, dtype=np.float64)
    w_prev_vt, w_prev_g = 0.0, 0.0
    w_hist = []

    for i, t in enumerate(range(start_t, T)):
        # Strictly causal exposure decided at t-1 close
        v_prev = max(ewma_vol[t - 1], 0.06)
        w_vt = min(1.0, target_v / v_prev)
        above_210 = bool(nc[t - 1] >= sma210[t - 1])
        w_gtaa = w_vt if above_210 else 0.0

        c_vt = abs(w_vt - w_prev_vt) * 0.0006
        c_g = abs(w_gtaa - w_prev_g) * 0.0006
        r_vt[i] = w_vt * r[t] - c_vt
        r_vt_gtaa[i] = w_gtaa * r[t] - c_g
        w_prev_vt, w_prev_g = w_vt, w_gtaa
        w_hist.append(w_gtaa * 100.0)

    yrs = len(r_bh) / 252.0
    cur_vol = float(ewma_vol[-1]) * 100.0
    cur_above = bool(nc[-1] >= sma210[-1])
    rec_vt_pct = round(min(100.0, tv / max(cur_vol, 6.0) * 100.0), 1)
    rec_gtaa_pct = rec_vt_pct if cur_above else 0.0

    # Sector Risk Parity across top sectors (1 / 60D realized volatility)
    sec_rows = []
    if T >= 70:
        daily_ret = np.full((len(syms), T), np.nan, dtype=np.float64)
        daily_ret[:, 1:] = C[:, 1:] / np.maximum(C[:, :-1], 1e-9) - 1.0
        inv_vols = []
        for slug, meta in NSE_CSV_SECTORS.items():
            idxs = [sym_to_i[s.upper()] for s in (meta.get("symbols") or []) if s.upper() in sym_to_i]
            if len(idxs) < 3:
                continue
            sec_r = np.nanmean(daily_ret[idxs, -60:], axis=0)
            sec_r = sec_r[np.isfinite(sec_r)]
            if len(sec_r) < 30:
                continue
            sv = float(np.std(sec_r) * math.sqrt(252.0) * 100.0)
            inv_vols.append((str(meta.get("short_name") or slug), len(idxs), sv, 1.0 / max(sv, 5.0)))
        tot_iv = sum(x[3] for x in inv_vols) or 1.0
        for name, cnt, sv, iv in sorted(inv_vols, key=lambda x: x[3], reverse=True):
            sec_rows.append(
                {
                    "sector": name,
                    "stocks_count": cnt,
                    "ann_vol_60d_pct": round(sv, 1),
                    "risk_parity_weight_pct": round(iv / tot_iv * 100.0, 1),
                }
            )

    sim_dates = dates[start_t:]
    step = max(1, len(sim_dates) // 90)
    s_idxs = list(range(0, len(sim_dates), step))
    if s_idxs[-1] != len(sim_dates) - 1:
        s_idxs.append(len(sim_dates) - 1)
    eq_bh = 100.0 * np.cumprod(1.0 + r_bh)
    eq_vt = 100.0 * np.cumprod(1.0 + r_vt)
    eq_gtaa = 100.0 * np.cumprod(1.0 + r_vt_gtaa)

    payload = {
        "target_vol_pct": tv,
        "years": round(yrs, 2),
        "live_signal": {
            "nifty_close": round(float(nc[-1]), 2),
            "nifty_sma210": round(float(sma210[-1]), 2),
            "nifty_above_sma210": cur_above,
            "realized_vol_20d_pct": round(cur_vol, 2),
            "vol_target_equity_pct": rec_vt_pct,
            "regime_filtered_equity_pct": rec_gtaa_pct,
            "recommended_cash_pct": round(100.0 - rec_gtaa_pct, 1),
        },
        "modes": [
            {"key": "nifty_bh", "name": "Nifty 50 Buy & Hold (100% Invested)", **_perf_stats(r_bh, years=yrs)},
            {"key": "vol_target", "name": f"Volatility Targeting ({tv:.0f}% Target Vol)", **_perf_stats(r_vt, years=yrs)},
            {
                "key": "vol_target_gtaa",
                "name": f"Vol Targeting ({tv:.0f}%) + 210-DMA Cash Filter",
                **_perf_stats(r_vt_gtaa, years=yrs),
                "avg_exposure_pct": round(float(np.mean(w_hist)), 1),
            },
        ],
        "sector_risk_parity": sec_rows,
        "curve": [
            {"d": sim_dates[k], "bh": round(float(eq_bh[k]), 2), "vt": round(float(eq_vt[k]), 2), "gtaa": round(float(eq_gtaa[k]), 2)}
            for k in s_idxs
        ],
    }
    fast_set(cache_key, payload, ttl_seconds=900)
    return payload


def analyze_structural_edges(universe: str = ALL_CSV_SECTORS_SLUG, force_refresh: bool = False) -> dict[str, Any]:
    """Measure Turn-of-Month effect and Overnight vs Intraday decomposition across 5Y NSE history."""
    from backend.scanner import UNIVERSES
    from backend.universe_store import canonicalize_universe_slug

    universe_key = canonicalize_universe_slug(
        universe or ALL_CSV_SECTORS_SLUG,
        base_universes=UNIVERSES,
        default_key=ALL_CSV_SECTORS_SLUG,
    )
    cache_key = f"quant_structural:v2:{universe_key}"
    if not force_refresh:
        cached = fast_get(cache_key)
        if isinstance(cached, dict) and cached.get("turn_of_month"):
            return cached

    mat = _build_aligned_matrix(universe_key, min_bars=260)
    dates = mat["dates"]
    syms = mat["symbols"]
    O = mat["O"]
    C = mat["C"]
    adv_cr = mat["adv_cr"]
    no = mat["nifty_open"]
    nc = mat["nifty_close"]
    T = len(dates)

    # 1. Turn-of-Month (last trading day of completed month + first 3 trading days of new month)
    tom_mask = np.zeros(T, dtype=bool)
    by_ym: dict[str, list[int]] = {}
    for t, dt in enumerate(dates):
        by_ym.setdefault(dt[:7], []).append(t)
    last_ym = dates[-1][:7]
    last_day_num = int(dates[-1][8:10]) if len(dates[-1]) >= 10 else 15
    for ym_k, idxs in by_ym.items():
        if idxs:
            if ym_k != last_ym or last_day_num >= 28:
                tom_mask[idxs[-1]] = True
            for d_idx in idxs[:3]:
                tom_mask[d_idx] = True

    n_ret = np.zeros(T, dtype=np.float64)
    n_ret[1:] = nc[1:] / np.maximum(nc[:-1], 1e-9) - 1.0
    yrs = T / 252.0
    tom_only_r = np.where(tom_mask, n_ret, 0.0)
    rest_only_r = np.where(~tom_mask, n_ret, 0.0)
    tom_stats = _perf_stats(tom_only_r, years=yrs)
    rest_stats = _perf_stats(rest_only_r, years=yrs)

    month_tom_rets = []
    for idxs in sorted(by_ym.values()):
        sub = [n_ret[i] for i in idxs if tom_mask[i] and i > 0]
        if sub:
            month_tom_rets.append(float(np.prod(1.0 + np.array(sub)) - 1.0) * 100.0)

    # Check if latest date is inside or approaching Turn-of-Month
    last_ym = dates[-1][:7]
    pos_in_month = len(by_ym.get(last_ym, []))
    in_tom_now = bool(tom_mask[-1])

    # 2. Overnight (Close[t-1] -> Open[t]) vs Intraday (Open[t] -> Close[t])
    on_ret = np.zeros(T, dtype=np.float64)
    id_ret = np.zeros(T, dtype=np.float64)
    on_ret[1:] = no[1:] / np.maximum(C[0, :-1] if len(nc) == 0 else nc[:-1], 1e-9) - 1.0
    id_ret[1:] = nc[1:] / np.maximum(no[1:], 1e-9) - 1.0
    # Guard spurious zero opens
    on_ret = np.clip(on_ret, -0.15, 0.15)
    id_ret = np.clip(id_ret, -0.15, 0.15)

    # Top 12 most liquid stocks overnight vs intraday decomposition
    top_liq = np.argsort(adv_cr)[-12:][::-1]
    stock_decomp = []
    for idx in top_liq:
        sc_arr = C[idx]
        so_arr = O[idx]
        valid = np.isfinite(sc_arr[1:]) & np.isfinite(sc_arr[:-1]) & np.isfinite(so_arr[1:]) & (so_arr[1:] > 0)
        if np.sum(valid) < 200:
            continue
        r_on = np.where(valid, np.clip(so_arr[1:] / sc_arr[:-1] - 1.0, -0.2, 0.2), 0.0)
        r_id = np.where(valid, np.clip(sc_arr[1:] / so_arr[1:] - 1.0, -0.2, 0.2), 0.0)
        r_bh = np.where(valid, np.clip(sc_arr[1:] / sc_arr[:-1] - 1.0, -0.2, 0.2), 0.0)
        stock_decomp.append(
            {
                "symbol": syms[idx],
                "adv_cr": round(float(adv_cr[idx]), 1),
                "overnight_cagr_pct": _perf_stats(r_on, years=yrs)["cagr_pct"],
                "intraday_cagr_pct": _perf_stats(r_id, years=yrs)["cagr_pct"],
                "buy_hold_cagr_pct": _perf_stats(r_bh, years=yrs)["cagr_pct"],
                "overnight_win_pct": round(float(np.mean(r_on[valid] > 0) * 100.0), 1),
            }
        )

    payload = {
        "years": round(yrs, 2),
        "turn_of_month": {
            "window_days_per_month": 4,
            "tom_only_cagr_pct": tom_stats["cagr_pct"],
            "tom_sharpe": tom_stats["sharpe"],
            "tom_win_months_pct": round(float(np.mean(np.array(month_tom_rets) > 0) * 100.0), 1) if month_tom_rets else 0.0,
            "tom_avg_window_ret_pct": round(float(np.mean(month_tom_rets)), 2) if month_tom_rets else 0.0,
            "rest_of_month_cagr_pct": rest_stats["cagr_pct"],
            "rest_sharpe": rest_stats["sharpe"],
            "currently_in_window": in_tom_now,
            "trading_day_of_month": pos_in_month,
        },
        "overnight_vs_intraday": {
            "nifty50_overnight": _perf_stats(on_ret[1:], years=yrs),
            "nifty50_intraday": _perf_stats(id_ret[1:], years=yrs),
            "nifty50_buy_hold": _perf_stats(n_ret[1:], years=yrs),
            "note": "Gross decomposition before 2× daily spreads/STT — useful for entry timing (closing auction vs open), not blind daily flipping.",
            "top_liquid_stocks": stock_decomp,
        },
    }
    fast_set(cache_key, payload, ttl_seconds=900)
    return payload


def _evaluate_single_pair(
    sym_y: str,
    sym_x: str,
    ly: np.ndarray,
    lx: np.ndarray,
    dates: list[str],
    *,
    window: int = 120,
    entry_z: float = 2.0,
    exit_z: float = 0.5,
) -> Optional[dict[str, Any]]:
    """Run strictly causal rolling hedge-ratio Pairs Trading analysis & cost-net backtest."""
    valid = np.isfinite(ly) & np.isfinite(lx)
    if int(np.sum(valid)) < window + 60:
        return None

    # Slice common contiguous segment
    first_ok = int(np.argmax(valid))
    ly = ly[first_ok:]
    lx = lx[first_ok:]
    d_sub = dates[first_ok:]
    n = len(ly)
    if n < window + 40:
        return None

    # Fill any internal NaNs cleanly via forward fill
    for arr in (ly, lx):
        for k in range(1, n):
            if not np.isfinite(arr[k]):
                arr[k] = arr[k - 1]

    # Vectorized rolling 120d beta & causal Z-score (50x faster than Python np.cov loop)
    betas = np.full(n, np.nan, dtype=np.float64)
    z_arr = np.full(n, np.nan, dtype=np.float64)
    wy = np.lib.stride_tricks.sliding_window_view(ly, window)
    wx = np.lib.stride_tricks.sliding_window_view(lx, window)
    dy = wy - np.mean(wy, axis=1, keepdims=True)
    dx = wx - np.mean(wx, axis=1, keepdims=True)
    vx = np.mean(dx * dx, axis=1)
    cov_yx = np.mean(dy * dx, axis=1)
    beta_w = np.where(vx > 1e-10, cov_yx / np.maximum(vx, 1e-10), np.nan)
    sp_w = wy - beta_w[:, None] * wx
    sd_w = np.std(sp_w, axis=1)
    mu_w = np.mean(sp_w, axis=1)
    z_w = np.where((sd_w > 1e-8) & np.isfinite(beta_w), (sp_w[:, -1] - mu_w) / np.maximum(sd_w, 1e-8), np.nan)
    betas[window - 1 :] = beta_w
    z_arr[window - 1 :] = z_w

    z_now = _safe_float(z_arr[-1], 0.0)
    beta_now = _safe_float(betas[-1], 1.0)
    corr_252 = float(np.corrcoef(np.diff(ly[-min(252, n):]), np.diff(lx[-min(252, n):]))[0, 1]) if n >= 60 else 0.0
    if not math.isfinite(corr_252):
        corr_252 = 0.0

    # Ornstein-Uhlenbeck half-life on recent spread
    tail_sp = ly[-min(252, n):] - beta_now * lx[-min(252, n):]
    hl_days = 99.0
    if len(tail_sp) >= 60:
        sp_lag = tail_sp[:-1]
        sp_diff = np.diff(tail_sp)
        denom = float(np.var(sp_lag))
        if denom > 1e-10:
            lam = float(np.cov(sp_diff, sp_lag, ddof=0)[0, 1] / denom)
            if lam < -0.01:
                hl_days = round(min(99.0, max(1.0, -math.log(2.0) / lam)), 1)

    # Walk-forward causal pairs backtest (state decided at close t-1 earns return at t)
    ry = np.zeros(n, dtype=np.float64)
    rx = np.zeros(n, dtype=np.float64)
    ry[1:] = np.exp(ly[1:] - ly[:-1]) - 1.0
    rx[1:] = np.exp(lx[1:] - lx[:-1]) - 1.0

    pos = 0  # +1 = long Y / short X; -1 = short Y / long X
    strat_r = np.zeros(n, dtype=np.float64)
    trades = 0
    wins = 0
    trade_pnl = 0.0
    hold_days = 0
    hold_list: list[int] = []

    for t in range(window, n):
        zt_prev = z_arr[t - 1]
        if pos != 0:
            # 50/50 dollar-neutral leg return
            day_r = 0.5 * pos * (ry[t] - rx[t])
            strat_r[t] = day_r
            trade_pnl += day_r
            hold_days += 1

        if np.isfinite(zt_prev):
            if pos == 0:
                if zt_prev > entry_z:
                    pos = -1
                    trade_pnl = -_PAIR_ROUNDTRIP_COST / 2.0
                    strat_r[t] -= _PAIR_ROUNDTRIP_COST / 2.0
                    hold_days = 0
                elif zt_prev < -entry_z:
                    pos = 1
                    trade_pnl = -_PAIR_ROUNDTRIP_COST / 2.0
                    strat_r[t] -= _PAIR_ROUNDTRIP_COST / 2.0
                    hold_days = 0
            elif (pos == 1 and zt_prev >= -exit_z) or (pos == -1 and zt_prev <= exit_z) or abs(zt_prev) > 4.2:
                strat_r[t] -= _PAIR_ROUNDTRIP_COST / 2.0
                trade_pnl -= _PAIR_ROUNDTRIP_COST / 2.0
                trades += 1
                if trade_pnl > 0:
                    wins += 1
                hold_list.append(hold_days)
                pos = 0

    st = _perf_stats(strat_r[window:], years=max(0.5, (n - window) / 252.0))
    if z_now <= -entry_z:
        signal = f"LONG {sym_y} / SHORT {sym_x}"
    elif z_now >= entry_z:
        signal = f"SHORT {sym_y} / LONG {sym_x}"
    elif abs(z_now) <= exit_z:
        signal = "NEUTRAL (EXIT)"
    else:
        signal = f"WATCH ({'CHEAP ' + sym_y if z_now < 0 else 'RICH ' + sym_y})"

    return {
        "pair": f"{sym_y} / {sym_x}",
        "sym_y": sym_y,
        "sym_x": sym_x,
        "price_y": round(float(math.exp(ly[-1])), 2),
        "price_x": round(float(math.exp(lx[-1])), 2),
        "z_score": round(z_now, 2),
        "hedge_beta": round(beta_now, 3),
        "corr_1y": round(corr_252, 2),
        "half_life_days": hl_days,
        "signal": signal,
        "net_cagr_pct": st["cagr_pct"],
        "sharpe": st["sharpe"],
        "max_dd_pct": st["max_dd_pct"],
        "trades_count": trades,
        "win_rate_pct": round(wins / trades * 100.0, 1) if trades > 0 else 0.0,
        "avg_hold_days": round(float(np.mean(hold_list)), 1) if hold_list else 0.0,
        "z_series": [
            {"d": d_sub[k], "z": round(float(z_arr[k]), 2)}
            for k in range(max(window, n - 120), n, 2)
            if np.isfinite(z_arr[k])
        ],
    }


def analyze_nse_pairs(
    universe: str = ALL_CSV_SECTORS_SLUG,
    sector: Optional[str] = None,
    sym_a: Optional[str] = None,
    sym_b: Optional[str] = None,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Scan correlated NSE same-sector pairs (+ optional custom pair) with cost-adjusted 5Y backtest."""
    from backend.scanner import UNIVERSES
    from backend.universe_store import canonicalize_universe_slug

    universe_key = canonicalize_universe_slug(
        universe or ALL_CSV_SECTORS_SLUG,
        base_universes=UNIVERSES,
        default_key=ALL_CSV_SECTORS_SLUG,
    )
    clean_a = str(sym_a or "").strip().upper().replace(".NS", "").replace(".BO", "")
    clean_b = str(sym_b or "").strip().upper().replace(".NS", "").replace(".BO", "")
    cache_key = f"quant_pairs:v1:{universe_key}:{sector or 'all'}"

    mat = _build_aligned_matrix(universe_key, min_bars=250)
    dates = mat["dates"]
    syms = mat["symbols"]
    sym_to_i = {s: i for i, s in enumerate(syms)}
    C = mat["C"]
    adv_cr = mat["adv_cr"]

    custom_pair = None
    if clean_a and clean_b and clean_a != clean_b:
        if clean_a not in sym_to_i or clean_b not in sym_to_i:
            raw_pair = _load_5y_rows_batch([clean_a, clean_b])
            ra = raw_pair.get(normalize_ticker(clean_a)) or []
            rb = raw_pair.get(normalize_ticker(clean_b)) or []
            map_a = {str(r[0])[:10]: math.log(float(r[4])) for r in ra if len(r) >= 5 and r[4] and float(r[4]) > 0}
            map_b = {str(r[0])[:10]: math.log(float(r[4])) for r in rb if len(r) >= 5 and r[4] and float(r[4]) > 0}
            common_d = sorted(set(map_a.keys()) & set(map_b.keys()))
            if len(common_d) >= 180:
                ly = np.array([map_a[d] for d in common_d], dtype=np.float64)
                lx = np.array([map_b[d] for d in common_d], dtype=np.float64)
                custom_pair = _evaluate_single_pair(clean_a, clean_b, ly, lx, common_d)
        else:
            ia, ib = sym_to_i[clean_a], sym_to_i[clean_b]
            custom_pair = _evaluate_single_pair(
                clean_a,
                clean_b,
                np.log(np.maximum(C[ia], 1e-6)),
                np.log(np.maximum(C[ib], 1e-6)),
                dates,
            )

    cached_scan = None if force_refresh else fast_get(cache_key)
    if isinstance(cached_scan, dict) and cached_scan.get("pairs"):
        out = dict(cached_scan)
        out["custom_pair"] = custom_pair
        return out

    pairs_results: list[dict[str, Any]] = []
    sec_filter = (sector or "").strip().lower()

    for slug, meta in NSE_CSV_SECTORS.items():
        sec_name = str(meta.get("short_name") or meta.get("name") or slug)
        if sec_filter and sec_filter not in slug.lower() and sec_filter not in sec_name.lower():
            continue
        sec_syms = [
            s.upper()
            for s in (meta.get("symbols") or [])
            if s.upper() in sym_to_i and float(adv_cr[sym_to_i[s.upper()]]) >= 15.0
        ]
        # Top 8 most liquid peers per sector to keep pair scan O(N) fast & clean
        sec_syms.sort(key=lambda s: float(adv_cr[sym_to_i[s]]), reverse=True)
        top_peers = sec_syms[:8]
        for i in range(len(top_peers)):
            for j in range(i + 1, len(top_peers)):
                sy, sx = top_peers[i], top_peers[j]
                iy, ix = sym_to_i[sy], sym_to_i[sx]
                cy = C[iy]
                cx = C[ix]
                # Require valid positive log prices
                ok = np.isfinite(cy) & np.isfinite(cx) & (cy > 0) & (cx > 0)
                if int(np.sum(ok)) < 240:
                    continue
                ly = np.where(ok, np.log(np.maximum(cy, 1e-6)), np.nan)
                lx = np.where(ok, np.log(np.maximum(cx, 1e-6)), np.nan)
                res = _evaluate_single_pair(sy, sx, ly, lx, dates)
                if res and res["corr_1y"] >= 0.35 and res["trades_count"] >= 4:
                    res["sector"] = sec_name
                    res.pop("z_series", None)
                    pairs_results.append(res)

    # Sort active extreme Z-scores + high Sharpe to the top
    pairs_results.sort(key=lambda r: (abs(r["z_score"]) >= 2.0, r["sharpe"], abs(r["z_score"])), reverse=True)
    active_triggers = [p for p in pairs_results if abs(p["z_score"]) >= 2.0]

    scan_payload = {
        "universe": universe_key,
        "pairs_evaluated": len(pairs_results),
        "active_triggers_count": len(active_triggers),
        "pairs": pairs_results[:60],
        "sectors": [str(m.get("short_name") or m.get("name")) for m in NSE_CSV_SECTORS.values()],
        "custom_pair": custom_pair,
    }
    fast_set(cache_key, {k: v for k, v in scan_payload.items() if k != "custom_pair"}, ttl_seconds=900)
    return scan_payload


def get_quant_lab_overview(universe: str = ALL_CSV_SECTORS_SLUG, target_vol_pct: float = 15.0, force_refresh: bool = False) -> dict[str, Any]:
    """Unified Quant Lab overview combining Factors, Vol-Targeting/GTAA, and Structural Edges."""
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "factors": analyze_quant_factors(universe=universe, force_refresh=force_refresh),
        "vol_targeting": analyze_vol_target_portfolio(
            universe=universe, target_vol_pct=target_vol_pct, force_refresh=force_refresh
        ),
        "structural": analyze_structural_edges(universe=universe, force_refresh=force_refresh),
    }
