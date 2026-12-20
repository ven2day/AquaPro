"""Backend time-series indicator engine replacing stockstats & frontend @debut/indicators.

Owned canonically by `aquapro.indicators` so both backend agents and the Next.js
charting terminal consume one single source of truth via API.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd


def _ema_arr(vals: np.ndarray, period: int) -> np.ndarray:
    n = len(vals)
    out = np.full(n, np.nan, dtype=float)
    p = max(1, int(period))
    valid_idx = np.flatnonzero(~np.isnan(vals))
    if len(valid_idx) < p:
        return out
    start = int(valid_idx[0])
    if start + p > n:
        return out
    seed_slice = vals[start : start + p]
    if np.isnan(seed_slice).any():
        # Fall back cleanly when leading NaNs exist in derived series
        non_nan = vals[~np.isnan(vals)]
        if len(non_nan) < p:
            return out
        k = 2.0 / (p + 1)
        prev = float(np.mean(non_nan[:p]))
        idx0 = int(np.flatnonzero(~np.isnan(vals))[p - 1])
        out[idx0] = prev
        for i in range(idx0 + 1, n):
            if not np.isnan(vals[i]):
                prev = vals[i] * k + prev * (1.0 - k)
                out[i] = prev
        return out
    k = 2.0 / (p + 1)
    prev = float(np.mean(seed_slice))
    out[start + p - 1] = prev
    for i in range(start + p, n):
        v = vals[i]
        if not np.isnan(v):
            prev = v * k + prev * (1.0 - k)
        out[i] = prev
    return out


def _sma_arr(vals: np.ndarray, period: int) -> np.ndarray:
    p = max(1, int(period))
    s = pd.Series(vals, dtype=float)
    return s.rolling(p, min_periods=p).mean().to_numpy(dtype=float)


def _wma_arr(vals: np.ndarray, period: int) -> np.ndarray:
    p = max(1, int(period))
    w = np.arange(1, p + 1, dtype=float)
    denom = float(w.sum())
    s = pd.Series(vals, dtype=float)
    return s.rolling(p, min_periods=p).apply(lambda x: float(np.dot(x, w) / denom), raw=True).to_numpy(dtype=float)


def _rma_arr(vals: np.ndarray, period: int) -> np.ndarray:
    n = len(vals)
    p = max(1, int(period))
    out = np.full(n, np.nan, dtype=float)
    valid = np.flatnonzero(~np.isnan(vals))
    if len(valid) < p:
        return out
    s = int(valid[0])
    if s + p > n:
        return out
    prev = float(np.mean(vals[s : s + p]))
    out[s + p - 1] = prev
    for i in range(s + p, n):
        v = vals[i]
        if not np.isnan(v):
            prev = (prev * (p - 1) + v) / p
        out[i] = prev
    return out


def _tr_arr(h: np.ndarray, l: np.ndarray, c: np.ndarray) -> np.ndarray:
    n = len(c)
    if n == 0:
        return np.array([], dtype=float)
    tr = np.empty(n, dtype=float)
    tr[0] = h[0] - l[0]
    if n > 1:
        tr[1:] = np.maximum.reduce([h[1:] - l[1:], np.abs(h[1:] - c[:-1]), np.abs(l[1:] - c[:-1])])
    return tr


def _to_line(times: np.ndarray, vals: np.ndarray) -> list[dict[str, float | int]]:
    out: list[dict[str, float | int]] = []
    for t, v in zip(times, vals):
        if v is not None and not (isinstance(v, float) and (math.isnan(v) or math.isinf(v))):
            vf = float(v)
            if math.isfinite(vf):
                out.append({"time": int(t), "value": round(vf, 6)})
    return out


def _apply_smoothing(vals: np.ndarray, smooth_type: str, smooth_len: int) -> np.ndarray:
    st = (smooth_type or "none").lower()
    if st == "sma" and smooth_len >= 2:
        return _sma_arr(vals, smooth_len)
    if st == "ema" and smooth_len >= 2:
        return _ema_arr(vals, smooth_len)
    return vals


def _num(params: dict[str, Any], key: str, default: float) -> float:
    try:
        v = float(params.get(key, default))
        return v if math.isfinite(v) else default
    except Exception:
        return default


def _int(params: dict[str, Any], key: str, default: int) -> int:
    return max(1, int(round(_num(params, key, float(default)))))


def _str(params: dict[str, Any], key: str, default: str) -> str:
    v = params.get(key)
    return v if isinstance(v, str) and v else default


def _dmi_arrays(h: np.ndarray, l: np.ndarray, c: np.ndarray, p: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    n = len(c)
    up = np.zeros(n, dtype=float)
    dn = np.zeros(n, dtype=float)
    if n > 1:
        dh = h[1:] - h[:-1]
        dl = l[:-1] - l[1:]
        up[1:] = np.where((dh > dl) & (dh > 0), dh, 0.0)
        dn[1:] = np.where((dl > dh) & (dl > 0), dl, 0.0)
    tr = _tr_arr(h, l, c)
    atr = _rma_arr(tr, p)
    pdi = 100.0 * _rma_arr(up, p) / np.where(atr > 0, atr, np.nan)
    mdi = 100.0 * _rma_arr(dn, p) / np.where(atr > 0, atr, np.nan)
    denom = pdi + mdi
    dx = 100.0 * np.abs(pdi - mdi) / np.where(denom > 0, denom, np.nan)
    adx = _rma_arr(dx, p)
    return adx, pdi, mdi


def _psar_arr(h: np.ndarray, l: np.ndarray, step: float = 0.02, max_af: float = 0.2) -> np.ndarray:
    n = len(h)
    out = np.full(n, np.nan, dtype=float)
    if n < 2:
        return out
    up = True
    sar = float(l[0])
    ep = float(h[0])
    af = step
    out[0] = sar
    for i in range(1, n):
        sar = sar + af * (ep - sar)
        if up:
            sar = min(sar, float(l[i - 1]), float(l[max(0, i - 2)]))
            if l[i] < sar:
                up, sar, ep, af = False, ep, float(l[i]), step
            elif h[i] > ep:
                ep = float(h[i])
                af = min(af + step, max_af)
        else:
            sar = max(sar, float(h[i - 1]), float(h[max(0, i - 2)]))
            if h[i] > sar:
                up, sar, ep, af = True, ep, float(h[i]), step
            elif l[i] < ep:
                ep = float(l[i])
                af = min(af + step, max_af)
        out[i] = sar
    return out


def _supertrend_arr(h: np.ndarray, l: np.ndarray, c: np.ndarray, p: int = 10, mult: float = 3.0) -> np.ndarray:
    n = len(c)
    out = np.full(n, np.nan, dtype=float)
    if n < p + 2:
        return out
    tr = _tr_arr(h, l, c)
    atr = _rma_arr(tr, p)
    hl2 = (h + l) / 2.0
    upper = hl2 + mult * atr
    lower = hl2 - mult * atr
    direction = 1
    prev_u = np.inf
    prev_l = -np.inf
    for i in range(p - 1, n):
        if np.isnan(atr[i]):
            continue
        u = float(upper[i])
        lo = float(lower[i])
        if np.isfinite(prev_l) and not (lo > prev_l or c[i - 1] < prev_l):
            lo = prev_l
        if np.isfinite(prev_u) and not (u < prev_u or c[i - 1] > prev_u):
            u = prev_u
        if c[i] > prev_u:
            direction = 1
        elif c[i] < prev_l:
            direction = -1
        out[i] = lo if direction == 1 else u
        prev_u, prev_l = u, lo
    return out


def compute_chart_indicators(candles: list[dict[str, Any]], specs: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Compute Lightweight Charts LinePoint series for all requested indicator specs."""
    if not candles or not specs:
        return {}

    times = np.array([int(c["time"]) for c in candles], dtype=np.int64)
    o = np.array([float(c["open"]) for c in candles], dtype=float)
    h = np.array([float(c["high"]) for c in candles], dtype=float)
    l = np.array([float(c["low"]) for c in candles], dtype=float)
    c = np.array([float(c["close"]) for c in candles], dtype=float)
    v = np.array([float(c.get("volume") or 0.0) for c in candles], dtype=float)
    n = len(c)

    def src_arr(p: dict[str, Any]) -> np.ndarray:
        s = _str(p, "source", "close")
        return {"open": o, "high": h, "low": l, "close": c}.get(s, c)

    def line(label: str, color: str, vals: np.ndarray) -> dict[str, Any]:
        return {"label": label, "color": color, "data": _to_line(times, vals)}

    results: dict[str, list[dict[str, Any]]] = {}
    for spec in specs:
        ind_id = str(spec.get("id") or "").strip().lower()
        params = spec.get("params") if isinstance(spec.get("params"), dict) else {}
        if not ind_id:
            continue

        if ind_id == "sma":
            length = _int(params, "length", 20)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            vals = _apply_smoothing(_sma_arr(src_arr(params), length), _str(params, "smoothingType", "none"), _int(params, "smoothingLength", 9))  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            results[ind_id] = [line(f"SMA {length}", _str(params, "color", "#2563eb"), vals)]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        elif ind_id == "ema":
            length = _int(params, "length", 20)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            vals = _apply_smoothing(_ema_arr(src_arr(params), length), _str(params, "smoothingType", "none"), _int(params, "smoothingLength", 9))  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            results[ind_id] = [line(f"EMA {length}", _str(params, "color", "#0891b2"), vals)]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        elif ind_id == "wma":
            length = _int(params, "length", 20)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            results[ind_id] = [line(f"WMA {length}", _str(params, "color", "#7c3aed"), _wma_arr(src_arr(params), length))]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        elif ind_id == "dema":
            length = _int(params, "length", 20)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            e1 = _ema_arr(src_arr(params), length)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            e2 = _ema_arr(e1, length)
            results[ind_id] = [line(f"DEMA {length}", _str(params, "color", "#db2777"), 2.0 * e1 - e2)]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        elif ind_id == "tema":
            length = _int(params, "length", 20)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            e1 = _ema_arr(c, length)
            e2 = _ema_arr(e1, length)
            e3 = _ema_arr(e2, length)
            results[ind_id] = [line(f"TEMA {length}", _str(params, "color", "#0891b2"), 3.0 * e1 - 3.0 * e2 + e3)]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        elif ind_id == "hma":
            length = _int(params, "length", 20)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            half_w = _wma_arr(c, max(1, length // 2))
            full_w = _wma_arr(c, length)
            vals = _wma_arr(2.0 * half_w - full_w, max(1, int(round(math.sqrt(length)))))
            results[ind_id] = [line(f"HMA {length}", _str(params, "color", "#2563eb"), vals)]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        elif ind_id == "alma":
            length = _int(params, "length", 20)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            m = 0.85 * (length - 1)
            s_val = length / 6.0
            weights = np.exp(-((np.arange(length) - m) ** 2) / (2.0 * s_val * s_val))
            weights /= weights.sum()
            vals = pd.Series(c).rolling(length, min_periods=length).apply(lambda x: float(np.dot(x, weights)), raw=True).to_numpy(dtype=float)
            results[ind_id] = [line(f"ALMA {length}", _str(params, "color", "#7c3aed"), vals)]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        elif ind_id == "smma":
            length = _int(params, "length", 20)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            results[ind_id] = [line(f"SMMA {length}", _str(params, "color", "#db2777"), _rma_arr(c, length))]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        elif ind_id == "mcginley":
            length = _int(params, "length", 14)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            out = np.full(n, np.nan, dtype=float)
            if n > 0:
                out[0] = c[0]
                for i in range(1, n):
                    prev = out[i - 1]
                    ratio = max(c[i] / prev, 1e-6) if prev > 0 else 1.0
                    out[i] = prev + (c[i] - prev) / (length * (ratio ** 4))
            results[ind_id] = [line(f"McGinley {length}", _str(params, "color", "#ea580c"), out)]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        elif ind_id == "lsma":
            length = _int(params, "length", 20)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            x_axis = np.arange(length, dtype=float)
            x_mean = x_axis.mean()
            denom = np.sum((x_axis - x_mean) ** 2) or 1.0
            def _lsma_fn(w: np.ndarray) -> float:
                slope = float(np.dot(x_axis - x_mean, w - w.mean()) / denom)
                return float(w.mean() + slope * (length - 1 - x_mean))
            vals = pd.Series(c).rolling(length, min_periods=length).apply(_lsma_fn, raw=True).to_numpy(dtype=float)
            results[ind_id] = [line(f"LSMA {length}", _str(params, "color", "#16a34a"), vals)]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        elif ind_id == "bollinger":
            length = _int(params, "length", 20)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            sd = _num(params, "stdDev", 2.0)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            s = pd.Series(src_arr(params), dtype=float)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            mid = s.rolling(length, min_periods=length).mean().to_numpy(dtype=float)
            std = s.rolling(length, min_periods=length).std(ddof=0).to_numpy(dtype=float)
            results[ind_id] = [
                line("Upper", "#94a3b8", mid + sd * std),
                line("Middle", "#64748b", mid),
                line("Lower", "#94a3b8", mid - sd * std),
            ]
        elif ind_id == "rsi":
            length = _int(params, "length", 14)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            s_c = src_arr(params)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            diff = np.diff(s_c, prepend=np.nan)
            gains = np.where(diff > 0, diff, 0.0)
            losses = np.where(diff < 0, -diff, 0.0)
            gains[0] = np.nan
            losses[0] = np.nan
            avg_g = _rma_arr(gains, length)
            avg_l = _rma_arr(losses, length)
            rs = avg_g / np.where(avg_l > 0, avg_l, np.nan)
            vals = np.where(avg_l == 0, 100.0, 100.0 - 100.0 / (1.0 + rs))
            vals[:length] = np.nan
            results[ind_id] = [line(f"RSI {length}", _str(params, "color", "#9333ea"), vals)]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        elif ind_id == "macd":
            fast, slow, sig_p = _int(params, "fast", 12), _int(params, "slow", 26), _int(params, "signal", 9)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            m_line = _ema_arr(c, fast) - _ema_arr(c, slow)
            s_line = _ema_arr(m_line, sig_p)
            results[ind_id] = [line("MACD", "#2563eb", m_line), line("Signal", "#f59e0b", s_line)]
        elif ind_id == "stochastic":
            k_p, d_p = _int(params, "length", 14), _int(params, "smooth", 3)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            hh = pd.Series(h).rolling(k_p, min_periods=k_p).max().to_numpy(dtype=float)
            ll = pd.Series(l).rolling(k_p, min_periods=k_p).min().to_numpy(dtype=float)
            k_line = np.where((hh - ll) != 0, (c - ll) / np.where((hh - ll) != 0, hh - ll, 1.0) * 100.0, 50.0)
            k_line[: k_p - 1] = np.nan
            d_line = _sma_arr(k_line, d_p)
            results[ind_id] = [line("%K", "#2563eb", k_line), line("%D", "#f59e0b", d_line)]
        elif ind_id == "roc":
            length = _int(params, "length", 12)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            prev = np.roll(c, length)
            vals = np.where(prev > 0, (c - prev) / np.where(prev > 0, prev, 1.0) * 100.0, np.nan)
            vals[:length] = np.nan
            results[ind_id] = [line(f"ROC {length}", _str(params, "color", "#0d9488"), vals)]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        elif ind_id == "adx":
            length = _int(params, "length", 14)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            adx, pdi, mdi = _dmi_arrays(h, l, c, length)
            out_lines = [line(f"ADX {length}", _str(params, "color", "#dc2626"), adx)]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            if bool(params.get("showDI", False)):  # type: ignore[union-attr]  # TODO: fix pre-existing mypy error
                out_lines.extend([line("+DI", "#16a34a", pdi), line("−DI", "#f59e0b", mdi)])
            results[ind_id] = out_lines
        elif ind_id == "dmi":
            length = _int(params, "length", 14)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            _, pdi, mdi = _dmi_arrays(h, l, c, length)
            results[ind_id] = [line("+DI", "#16a34a", pdi), line("−DI", "#dc2626", mdi)]
        elif ind_id == "atr":
            length = _int(params, "length", 14)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            results[ind_id] = [line(f"ATR {length}", _str(params, "color", "#ea580c"), _rma_arr(_tr_arr(h, l, c), length))]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        elif ind_id == "vwma":
            length = _int(params, "length", 20)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            pv = pd.Series(c * v).rolling(length, min_periods=length).sum().to_numpy(dtype=float)
            vs = pd.Series(v).rolling(length, min_periods=length).sum().to_numpy(dtype=float)
            vals = pv / np.where(vs > 0, vs, np.nan)
            results[ind_id] = [line(f"VWMA {length}", _str(params, "color", "#0ea5e9"), vals)]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        elif ind_id == "supertrend":
            length, mult = _int(params, "length", 10), _num(params, "mult", 3.0)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            results[ind_id] = [line("SuperTrend", _str(params, "color", "#9333ea"), _supertrend_arr(h, l, c, length, mult))]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        elif ind_id == "psar":
            results[ind_id] = [line("PSAR", _str(params, "color", "#e11d48"), _psar_arr(h, l))]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        elif ind_id == "keltner":
            length = _int(params, "length", 20)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            mid = _ema_arr(c, length)
            atr = _rma_arr(_tr_arr(h, l, c), length)
            results[ind_id] = [
                line("Upper", "#94a3b8", mid + 2.0 * atr),
                line("Middle", "#64748b", mid),
                line("Lower", "#94a3b8", mid - 2.0 * atr),
            ]
        elif ind_id == "cci":
            length = _int(params, "length", 20)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            tp = (h + l + c) / 3.0
            ma = _sma_arr(tp, length)
            md = pd.Series(tp).rolling(length, min_periods=length).apply(lambda x: float(np.mean(np.abs(x - np.mean(x)))), raw=True).to_numpy(dtype=float)
            vals = (tp - ma) / np.where(md > 0, 0.015 * md, np.nan)
            results[ind_id] = [line(f"CCI {length}", _str(params, "color", "#0d9488"), vals)]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        elif ind_id == "cmo":
            length = _int(params, "length", 14)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            diff = np.diff(c, prepend=np.nan)
            g = pd.Series(np.where(diff > 0, diff, 0.0)).rolling(length).sum().to_numpy(dtype=float)
            lo_s = pd.Series(np.where(diff < 0, -diff, 0.0)).rolling(length).sum().to_numpy(dtype=float)
            vals = 100.0 * (g - lo_s) / np.where((g + lo_s) > 0, g + lo_s, np.nan)
            vals[:length] = np.nan
            results[ind_id] = [line(f"CMO {length}", _str(params, "color", "#7c3aed"), vals)]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        elif ind_id == "trix":
            length = _int(params, "length", 15)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            e3 = _ema_arr(_ema_arr(_ema_arr(c, length), length), length)
            prev = np.roll(e3, 1)
            vals = np.where(prev > 0, (e3 - prev) / np.where(prev > 0, prev, 1.0) * 100.0, np.nan)
            vals[0] = np.nan
            results[ind_id] = [line(f"TRIX {length}", _str(params, "color", "#2563eb"), vals)]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        elif ind_id == "momentum":
            length = _int(params, "length", 10)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            vals = c - np.roll(c, length)
            vals[:length] = np.nan
            results[ind_id] = [line(f"Momentum {length}", _str(params, "color", "#db2777"), vals)]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        elif ind_id == "mfi":
            length = _int(params, "length", 14)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            tp = (h + l + c) / 3.0
            mf = tp * v
            diff_tp = np.diff(tp, prepend=np.nan)
            pos = pd.Series(np.where(diff_tp > 0, mf, 0.0)).rolling(length).sum().to_numpy(dtype=float)
            neg = pd.Series(np.where(diff_tp < 0, mf, 0.0)).rolling(length).sum().to_numpy(dtype=float)
            vals = 100.0 - 100.0 / (1.0 + pos / np.where(neg > 0, neg, np.nan))
            vals[:length] = np.nan
            results[ind_id] = [line(f"MFI {length}", _str(params, "color", "#16a34a"), vals)]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        elif ind_id == "aroon":
            length = _int(params, "length", 14)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            up_v = pd.Series(h).rolling(length + 1).apply(lambda x: 100.0 * float(np.argmax(x)) / length, raw=True).to_numpy(dtype=float)
            dn_v = pd.Series(l).rolling(length + 1).apply(lambda x: 100.0 * float(np.argmin(x)) / length, raw=True).to_numpy(dtype=float)
            results[ind_id] = [line("Aroon Up", "#16a34a", up_v), line("Aroon Down", "#dc2626", dn_v)]
        elif ind_id == "vortex":
            length = _int(params, "length", 14)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            vm_p = np.abs(h - np.roll(l, 1))
            vm_m = np.abs(l - np.roll(h, 1))
            tr = _tr_arr(h, l, c)
            tr[0] = vm_p[0] = vm_m[0] = np.nan
            trs = pd.Series(tr).rolling(length).sum().to_numpy(dtype=float)
            vp = pd.Series(vm_p).rolling(length).sum().to_numpy(dtype=float) / np.where(trs > 0, trs, np.nan)
            vm = pd.Series(vm_m).rolling(length).sum().to_numpy(dtype=float) / np.where(trs > 0, trs, np.nan)
            results[ind_id] = [line("VI +", "#16a34a", vp), line("VI −", "#dc2626", vm)]
        elif ind_id == "obv":
            sign = np.where(np.diff(c, prepend=c[0]) > 0, 1.0, np.where(np.diff(c, prepend=c[0]) < 0, -1.0, 0.0))
            sign[0] = 0.0
            results[ind_id] = [line("OBV", _str(params, "color", "#0891b2"), np.cumsum(sign * v))]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        elif ind_id == "dpo":
            length = _int(params, "length", 20)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            shift = length // 2 + 1
            ma = _sma_arr(c, length)
            vals = c - pd.Series(ma).shift(shift).to_numpy(dtype=float)
            results[ind_id] = [line(f"DPO {length}", _str(params, "color", "#7c3aed"), vals)]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        elif ind_id == "coppock":
            def _roc_n(p: int) -> np.ndarray:
                pr = np.roll(c, p)
                r = np.where(pr > 0, (c - pr) / np.where(pr > 0, pr, 1.0) * 100.0, np.nan)
                r[:p] = np.nan
                return r
            results[ind_id] = [line("Coppock", _str(params, "color", "#2563eb"), _wma_arr(_roc_n(14) + _roc_n(11), 10))]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        elif ind_id == "ultimate":
            pc = np.roll(c, 1)
            bp = c - np.minimum(l, pc)
            tr = np.maximum(h, pc) - np.minimum(l, pc)
            bp[0] = tr[0] = np.nan
            a7 = pd.Series(bp).rolling(7).sum() / pd.Series(tr).rolling(7).sum()
            a14 = pd.Series(bp).rolling(14).sum() / pd.Series(tr).rolling(14).sum()
            a28 = pd.Series(bp).rolling(28).sum() / pd.Series(tr).rolling(28).sum()
            vals = (100.0 * (4.0 * a7 + 2.0 * a14 + a28) / 7.0).to_numpy(dtype=float)
            results[ind_id] = [line("Ultimate", _str(params, "color", "#9333ea"), vals)]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        elif ind_id == "awesome":
            hl2 = (h + l) / 2.0
            vals = _sma_arr(hl2, 5) - _sma_arr(hl2, 34)
            results[ind_id] = [line("AO", _str(params, "color", "#0d9488"), vals)]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        elif ind_id == "accelerator":
            hl2 = (h + l) / 2.0
            ao = _sma_arr(hl2, 5) - _sma_arr(hl2, 34)
            vals = ao - _sma_arr(ao, 5)
            results[ind_id] = [line("AC", _str(params, "color", "#db2777"), vals)]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        elif ind_id == "kst":
            def _roc_sma(r_p: int, s_p: int) -> np.ndarray:
                pr = np.roll(c, r_p)
                r = np.where(pr > 0, (c - pr) / np.where(pr > 0, pr, 1.0) * 100.0, np.nan)
                r[:r_p] = np.nan
                return _sma_arr(r, s_p)
            kst_v = _roc_sma(10, 10) + 2.0 * _roc_sma(15, 10) + 3.0 * _roc_sma(20, 10) + 4.0 * _roc_sma(30, 15)
            results[ind_id] = [line("KST", "#2563eb", kst_v), line("Signal", "#f59e0b", _sma_arr(kst_v, 9))]
        elif ind_id == "tsi":
            mom = np.diff(c, prepend=np.nan)
            num = _ema_arr(_ema_arr(mom, 25), 13)
            den = _ema_arr(_ema_arr(np.abs(mom), 25), 13)
            t = 100.0 * num / np.where(den > 0, den, np.nan)
            results[ind_id] = [line("TSI", "#2563eb", t), line("Signal", "#f59e0b", _ema_arr(t, 13))]
        elif ind_id == "rvi":
            rng = h - l
            r_raw = np.where(rng > 0, (c - o) / np.where(rng > 0, rng, 1.0), 0.0)
            r_v = _sma_arr(r_raw, 10)
            results[ind_id] = [line("RVI", "#2563eb", r_v), line("Signal", "#f59e0b", _sma_arr(r_v, 4))]
        elif ind_id == "fisher":
            hl2 = (h + l) / 2.0
            hh = pd.Series(hl2).rolling(10, min_periods=10).max().to_numpy(dtype=float)
            ll = pd.Series(hl2).rolling(10, min_periods=10).min().to_numpy(dtype=float)
            raw = np.clip(2.0 * ((hl2 - ll) / np.where((hh - ll) > 0, hh - ll, 1.0) - 0.5), -0.999, 0.999)
            f = np.full(n, np.nan, dtype=float)
            sig = np.full(n, np.nan, dtype=float)
            val_s = 0.0
            f_prev = 0.0
            for i in range(9, n):
                if np.isnan(raw[i]):
                    continue
                val_s = 0.33 * raw[i] + 0.67 * val_s
                val_s = max(-0.999, min(0.999, val_s))
                f_cur = 0.5 * math.log((1.0 + val_s) / (1.0 - val_s)) + 0.5 * f_prev
                sig[i] = f_prev
                f[i] = f_cur
                f_prev = f_cur
            results[ind_id] = [line("Fisher", "#9333ea", f), line("Trigger", "#f59e0b", sig)]
        elif ind_id == "smi":
            mom = np.diff(c, prepend=np.nan)
            smi = 100.0 * _ema_arr(_ema_arr(mom, 20), 5) / np.where(_ema_arr(_ema_arr(np.abs(mom), 20), 5) > 0, _ema_arr(_ema_arr(np.abs(mom), 20), 5), np.nan)
            results[ind_id] = [line("SMI", "#2563eb", smi), line("Signal", "#f59e0b", _ema_arr(smi, 5))]
        elif ind_id == "massindex":
            e9 = _ema_arr(h - l, 9)
            ratio = e9 / np.where(_ema_arr(e9, 9) > 0, _ema_arr(e9, 9), np.nan)
            results[ind_id] = [line("Mass Index", _str(params, "color", "#ea580c"), pd.Series(ratio).rolling(25).sum().to_numpy(dtype=float))]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        elif ind_id == "choppiness":
            length = _int(params, "length", 14)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            tr_sum = pd.Series(_tr_arr(h, l, c)).rolling(length).sum().to_numpy(dtype=float)
            hh = pd.Series(h).rolling(length).max().to_numpy(dtype=float)
            ll = pd.Series(l).rolling(length).min().to_numpy(dtype=float)
            vals = 100.0 * np.log10(np.maximum(tr_sum / np.where((hh - ll) > 0, hh - ll, np.nan), 1e-12)) / math.log10(max(2, length))
            results[ind_id] = [line(f"Choppiness {length}", _str(params, "color", "#64748b"), vals)]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        elif ind_id == "elderray":
            e13 = _ema_arr(c, 13)
            results[ind_id] = [line("Bull Power", "#16a34a", h - e13), line("Bear Power", "#dc2626", l - e13)]
        elif ind_id == "bullbear":
            length = _int(params, "length", 13)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            e_p = _ema_arr(c, length)
            results[ind_id] = [line(f"Bull Bear {length}", _str(params, "color", "#0891b2"), (h - e_p) + (l - e_p))]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        elif ind_id == "forceindex":
            fi = _ema_arr(np.diff(c, prepend=c[0]) * v, 13)
            fi[:13] = np.nan
            results[ind_id] = [line("Force Index", _str(params, "color", "#7c3aed"), fi)]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        elif ind_id == "eom":
            dm = ((h + l) / 2.0) - np.roll((h + l) / 2.0, 1)
            br = np.where((h - l) > 0, (v / 1e6) / np.where((h - l) > 0, h - l, 1.0), np.nan)
            raw = dm / np.where(br > 0, br, np.nan)
            raw[0] = np.nan
            results[ind_id] = [line("EOM", _str(params, "color", "#0d9488"), _sma_arr(raw, 14))]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        elif ind_id == "chaikinosc":
            mfm = np.where((h - l) > 0, ((c - l) - (h - c)) / np.where((h - l) > 0, h - l, 1.0), 0.0)
            adl = np.cumsum(mfm * v)
            results[ind_id] = [line("Chaikin Osc", _str(params, "color", "#2563eb"), _ema_arr(adl, 3) - _ema_arr(adl, 10))]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        elif ind_id == "pvt":
            pr = np.roll(c, 1)
            chg = np.where(pr > 0, (c - pr) / np.where(pr > 0, pr, 1.0), 0.0)
            chg[0] = 0.0
            results[ind_id] = [line("PVT", _str(params, "color", "#db2777"), np.cumsum(chg * v))]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        elif ind_id == "donchian":
            length = _int(params, "length", 20)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            up = pd.Series(h).rolling(length).max().to_numpy(dtype=float)
            dn = pd.Series(l).rolling(length).min().to_numpy(dtype=float)
            results[ind_id] = [line("Upper", "#94a3b8", up), line("Middle", "#64748b", (up + dn) / 2.0), line("Lower", "#94a3b8", dn)]
        elif ind_id == "envelopes":
            length = _int(params, "length", 20)  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
            mid = _sma_arr(c, length)
            results[ind_id] = [line("Upper", "#94a3b8", mid * 1.025), line("Middle", "#64748b", mid), line("Lower", "#94a3b8", mid * 0.975)]
        elif ind_id == "histvol":
            lr = np.log(np.maximum(c, 1e-9) / np.maximum(np.roll(c, 1), 1e-9))
            lr[0] = np.nan
            hv = pd.Series(lr).rolling(20).std(ddof=0).to_numpy(dtype=float) * math.sqrt(252.0) * 100.0
            results[ind_id] = [line("Hist Vol", _str(params, "color", "#ea580c"), hv)]  # type: ignore[arg-type]  # TODO: fix pre-existing mypy error
        elif ind_id == "klinger":
            hlc = h + l + c
            prev_hlc = np.roll(hlc, 1)
            trend = np.where(hlc > prev_hlc, 1.0, -1.0)
            dm = h - l
            vf = v * np.abs(2.0 * np.where((h - l) > 0, dm / np.where(dm > 0, dm, 1.0), 0.0) - 1.0) * trend * 100.0
            kvo = _ema_arr(vf, 34) - _ema_arr(vf, 55)
            results[ind_id] = [line("KVO", "#2563eb", kvo), line("Signal", "#f59e0b", _ema_arr(kvo, 13))]
    return results


def compute_stockstats_indicator(data: pd.DataFrame, indicator: str, curr_date_str: str) -> Any:
    """Single-owner implementation for tradingagents StockstatsUtils queries without stockstats lib."""
    if data is None or data.empty or "Close" not in data.columns:
        return "N/A: Not a trading day (weekend or holiday)"

    df = data.copy()
    dates = pd.to_datetime(df["Date"]).dt.strftime("%Y-%m-%d") if "Date" in df.columns else pd.to_datetime(df.index).strftime("%Y-%m-%d")
    matches = dates == curr_date_str
    if not matches.any():
        return "N/A: Not a trading day (weekend or holiday)"

    c = pd.to_numeric(df["Close"], errors="coerce").to_numpy(dtype=float)
    h = pd.to_numeric(df.get("High", df["Close"]), errors="coerce").to_numpy(dtype=float)
    l = pd.to_numeric(df.get("Low", df["Close"]), errors="coerce").to_numpy(dtype=float)
    v = pd.to_numeric(df.get("Volume", 0.0), errors="coerce").fillna(0.0).to_numpy(dtype=float)

    idx = int(np.flatnonzero(matches)[0])
    ind = (indicator or "").strip().lower()
    if ind == "close_50_sma":
        series = _sma_arr(c, 50)
    elif ind == "close_200_sma":
        series = _sma_arr(c, 200)
    elif ind == "close_10_ema":
        series = _ema_arr(c, 10)
    elif ind in {"macd", "macds", "macdh"}:
        m = _ema_arr(c, 12) - _ema_arr(c, 26)
        s = _ema_arr(m, 9)
        series = m if ind == "macd" else (s if ind == "macds" else m - s)
    elif ind == "rsi":
        diff = np.diff(c, prepend=np.nan)
        avg_g = _rma_arr(np.where(diff > 0, diff, 0.0), 14)
        avg_l = _rma_arr(np.where(diff < 0, -diff, 0.0), 14)
        series = 100.0 - 100.0 / (1.0 + avg_g / np.where(avg_l > 0, avg_l, np.nan))
    elif ind in {"boll", "boll_ub", "boll_lb"}:
        s_c = pd.Series(c)
        mid = s_c.rolling(20, min_periods=20).mean().to_numpy(dtype=float)
        sd = s_c.rolling(20, min_periods=20).std(ddof=0).to_numpy(dtype=float)
        series = mid if ind == "boll" else (mid + 2.0 * sd if ind == "boll_ub" else mid - 2.0 * sd)
    elif ind == "atr":
        series = _rma_arr(_tr_arr(h, l, c), 14)
    elif ind == "vwma":
        pv = pd.Series(c * v).rolling(20, min_periods=20).sum().to_numpy(dtype=float)
        vs = pd.Series(v).rolling(20, min_periods=20).sum().to_numpy(dtype=float)
        series = pv / np.where(vs > 0, vs, np.nan)
    elif ind == "mfi":
        tp = (h + l + c) / 3.0
        mf = tp * v
        dtp = np.diff(tp, prepend=np.nan)
        pos = pd.Series(np.where(dtp > 0, mf, 0.0)).rolling(14).sum().to_numpy(dtype=float)
        neg = pd.Series(np.where(dtp < 0, mf, 0.0)).rolling(14).sum().to_numpy(dtype=float)
        series = 100.0 - 100.0 / (1.0 + pos / np.where(neg > 0, neg, np.nan))
    else:
        return np.nan

    val = float(series[idx]) if idx < len(series) else float("nan")
    return val
