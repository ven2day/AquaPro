"""AquaPro Technical Engine — 20+ Pure-Python/DataFrame Indicators, Reversal Score & ATR Trade Plan.

Synthesizes and optimizes DEV_14 v4's 20+ indicators with AquaPro's shared
TTL market data cache (`backend.market_cache`).
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
import math
import os
import threading
import time
from typing import Any, Sequence

import pandas as pd

from backend.market_cache import get_history, get_history_meta as _cache_get_history_meta

_ORIG_GET_HISTORY = get_history
_MAX_RESULT_CACHE_ENTRIES = 4096
_CACHE_LOCK = threading.Lock()
_RESULT_CACHE: OrderedDict[tuple[str, str, int], tuple[float, dict[str, Any]]] = OrderedDict()


def clear_indicator_cache() -> None:
    """Clear the module-level analyze_symbol_technicals TTL cache (for tests)."""
    with _CACHE_LOCK:
        _RESULT_CACHE.clear()


def _indicator_ttl_seconds() -> float:
    try:
        return max(0.0, float(os.environ.get("AQUAPRO_INDICATOR_TTL", "60") or "60"))
    except (TypeError, ValueError):
        return 60.0


def _ts_to_epoch_s(ts: Any) -> int:
    if isinstance(ts, pd.Timestamp):
        val = getattr(ts, "value", None)
        if isinstance(val, int):
            return val // 1_000_000_000
        return int((ts.tz_localize("UTC") if ts.tzinfo is None else ts).timestamp())
    if hasattr(ts, "timestamp"):
        return int(ts.timestamp())
    parsed = pd.Timestamp(str(ts))
    return int(parsed.value // 1_000_000_000) if isinstance(getattr(parsed, "value", None), int) else int(parsed.timestamp())


def _last_bar_epoch_s(df: Any) -> int:
    """Derive Unix epoch seconds from the last row's index timestamp."""
    if df is None or getattr(df, "empty", True):
        return 0
    try:
        idx = df.index
        asi8 = getattr(idx, "asi8", None)
        if asi8 is not None and len(asi8) > 0:
            val = int(asi8[-1])
            if val > 0:
                return val // 1_000_000_000
        return _ts_to_epoch_s(idx[-1])
    except Exception:
        return 0


def _df_to_bars(df: pd.DataFrame) -> list[dict[str, float]]:
    if df is None or df.empty:
        return []
    closes = df["Close"].fillna(0).astype(float).tolist() if "Close" in df.columns else [0.0] * len(df)
    opens = df["Open"].fillna(0).astype(float).tolist() if "Open" in df.columns else closes
    highs = df["High"].fillna(0).astype(float).tolist() if "High" in df.columns else closes
    lows = df["Low"].fillna(0).astype(float).tolist() if "Low" in df.columns else closes
    vols = df["Volume"].fillna(0).astype(float).tolist() if "Volume" in df.columns else [0.0] * len(df)
    dates = [idx.isoformat() if hasattr(idx, "isoformat") else str(idx) for idx in df.index]

    bars: list[dict[str, float]] = []
    for d, o, h, l, c, v in zip(dates, opens, highs, lows, closes, vols):
        if c <= 0:
            continue
        bars.append(
            {
                "date": d,
                "open": o or c,
                "high": h or c,
                "low": l or c,
                "close": c,
                "volume": v,
            }
        )
    return bars


@dataclass
class _Context:
    """Per-compute() memoized intermediate price series."""

    tr: list[float]
    typical: list[float]
    emas: dict[int, list[float]] = field(default_factory=dict)


class TechnicalEngine:
    """Computes 20+ indicators, signal consensus, reversal probability, and ATR targets."""

    def compute(self, history: pd.DataFrame | Sequence[dict[str, Any]], symbol: str = "") -> dict[str, Any]:
        if isinstance(history, pd.DataFrame):
            if history.empty or "Close" not in history.columns:
                return self._empty(symbol)
            raw_c = history["Close"].fillna(0).astype(float).tolist()
            raw_h = history["High"].fillna(0).astype(float).tolist() if "High" in history.columns else raw_c
            raw_l = history["Low"].fillna(0).astype(float).tolist() if "Low" in history.columns else raw_c
            raw_v = history["Volume"].fillna(0).astype(float).tolist() if "Volume" in history.columns else [0.0] * len(raw_c)
            cl: list[float] = []
            hi: list[float] = []
            lo: list[float] = []
            vl: list[float] = []
            for c, h, l, v in zip(raw_c, raw_h, raw_l, raw_v):
                if c > 0:
                    cl.append(c)
                    hi.append(h or c)
                    lo.append(l or c)
                    vl.append(v)
        else:
            bars = [h for h in (history or []) if (h.get("close") or 0) > 0]
            cl = [float(h["close"]) for h in bars]
            hi = [float(h.get("high", h["close"])) for h in bars]
            lo = [float(h.get("low", h["close"])) for h in bars]
            vl = [float(h.get("volume", 0) or 0) for h in bars]

        if len(cl) < 14:
            return self._empty(symbol)
        p = cl[-1]
        ctx = _Context(
            tr=[
                max(hi[i] - lo[i], abs(hi[i] - cl[i - 1]), abs(lo[i] - cl[i - 1]))
                for i in range(1, len(cl))
            ],
            typical=[(h + l + c) / 3.0 for h, l, c in zip(hi, lo, cl)],
        )

        # Trend
        sma20 = self._sma(cl, 20)
        sma50 = self._sma(cl, 50)
        sma200 = self._sma(cl, 200)
        ema9 = self._ema(cl, 9, ctx=ctx)
        ema21 = self._ema(cl, 21, ctx=ctx)
        ema50 = self._ema(cl, 50, ctx=ctx)
        ema200 = self._ema(cl, 200, ctx=ctx)
        macd = self._macd(cl, ctx=ctx)
        psar = self._psar(hi, lo, cl)
        adx = self._adx(hi, lo, cl, ctx=ctx)

        # Momentum
        rsi = self._rsi(cl, 14)
        stoch = self._stoch(hi, lo, cl)
        cci = self._cci(hi, lo, cl, ctx=ctx)
        willr = self._willr(hi, lo, cl)

        # Volatility
        bb = self._bb(cl)
        atr = self._atr(hi, lo, cl, ctx=ctx)
        kelt = self._keltner(hi, lo, cl, ctx=ctx)
        supert = self._supertrend(hi, lo, cl, ctx=ctx)

        # Volume
        obv = self._obv(cl, vl)
        vwap = self._vwap(hi, lo, cl, vl, ctx=ctx)
        vsma = self._vsma(vl)

        # Advanced / Key Levels
        fib = self._fib(hi, lo, cl)
        pivots = self._pivots(hi, lo, cl)
        ichi = self._ichimoku(hi, lo, cl)
        sr = self._sr(hi, lo, cl)

        # Composite score, consensus, reversal & ATR trade plan
        score = self._score(rsi, macd, ema50, bb, adx, obv, supert, stoch, p, sma50)
        sigs = self._count_signals(
            p, rsi, macd, bb, psar, supert, sma20, sma50, ema50, stoch, obv, ichi, vwap, pivots
        )
        trend = self._trend_bias(p, sma20, sma50, ema50, macd)
        rev = self._reversal(rsi, macd, sr, cl)
        rec = self._recommend(score, sigs)
        trade_plan = self._trade_plan(p, atr["value"], rec)

        return {
            "symbol": symbol,
            "bars": len(cl),
            "price": round(p, 2),
            "score": score,
            "signals": sigs,
            "trend_bias": trend,
            "reversal_prob": rev,
            "recommendation": rec,
            "trade_plan": trade_plan,
            # Trend
            "sma20": round(sma20, 2),
            "sma50": round(sma50, 2),
            "sma200": round(sma200, 2),
            "ema9": round(ema9, 2),
            "ema21": round(ema21, 2),
            "ema50": round(ema50, 2),
            "ema200": round(ema200, 2),
            "macd": macd,
            "psar": psar,
            "adx": adx,
            # Momentum
            "rsi": rsi,
            "stoch": stoch,
            "cci": cci,
            "willr": willr,
            # Volatility
            "bb": bb,
            "atr": atr,
            "keltner": kelt,
            "supertrend": supert,
            # Volume
            "obv": obv,
            "vwap": vwap,
            "vol_sma": vsma,
            # Advanced
            "fibonacci": fib,
            "pivots": pivots,
            "ichimoku": ichi,
            "sr": sr,
        }

    # --- Moving Averages ---
    def _sma(self, cl: list[float], p: int) -> float:
        if len(cl) < p:
            return cl[-1] if cl else 0.0
        return round(sum(cl[-p:]) / p, 2)

    def _ema(
        self,
        cl: list[float],
        p: int,
        ctx: _Context | None = None,
        *,
        series: bool = False,
    ) -> Any:
        if ctx is not None and p in ctx.emas:
            vals = ctx.emas[p]
        else:
            if len(cl) < p:
                vals = cl[:]
            else:
                k = 2.0 / (p + 1)
                e = [sum(cl[:p]) / p]
                for x in cl[p:]:
                    e.append(x * k + e[-1] * (1 - k))
                vals = e
            if ctx is not None:
                ctx.emas[p] = vals
        if series:
            return vals
        if len(cl) < p:
            return vals[-1] if vals else 0.0
        return round(vals[-1], 2)

    # --- MACD ---
    def _macd(self, cl: list[float], ctx: _Context | None = None) -> dict[str, Any]:
        if len(cl) < 35:
            return {
                "value": 0.0,
                "signal_line": 0.0,
                "hist": 0.0,
                "signal": "NEUTRAL",
                "crossover": False,
                "crossover_down": False,
                "above_zero": False,
            }
        e12 = self._ema(cl, 12, ctx=ctx, series=True)
        e26 = self._ema(cl, 26, ctx=ctx, series=True)
        offset = len(e12) - len(e26)
        ml = [e12[i + offset] - e26[i] for i in range(len(e26))]
        sl = self._ema(ml, 9, series=True)
        if len(sl) < 2:
            return {
                "value": 0.0,
                "signal_line": 0.0,
                "hist": 0.0,
                "signal": "NEUTRAL",
                "crossover": False,
                "crossover_down": False,
                "above_zero": False,
            }
        ml_aligned = ml[len(ml) - len(sl):]
        mc, sc = ml_aligned[-1], sl[-1]
        mp, sp = ml_aligned[-2], sl[-2]
        h = mc - sc
        cu = mp < sp and mc > sc
        cd = mp > sp and mc < sc
        sig = "BUY" if cu or (mc > sc and h > 0) else "SELL" if cd or (mc < sc and h < 0) else "NEUTRAL"
        return {
            "value": round(mc, 4),
            "signal_line": round(sc, 4),
            "hist": round(h, 4),
            "signal": sig,
            "crossover": cu,
            "crossover_down": cd,
            "above_zero": mc > 0,
        }

    # --- Parabolic SAR ---
    def _psar(self, hi: list[float], lo: list[float], cl: list[float], af: float = 0.02, afm: float = 0.2) -> dict[str, Any]:
        if len(cl) < 5:
            return {"value": 0.0, "signal": "NEUTRAL", "above_price": False, "trend": "SIDEWAYS"}
        sar, ep, af_, tr = lo[0], hi[0], af, 1
        for i in range(1, len(cl)):
            if tr == 1:
                sar = sar + af_ * (ep - sar)
                sar = min(sar, lo[max(0, i - 1)], lo[max(0, i - 2)])
                if lo[i] < sar:
                    tr, sar, ep, af_ = -1, ep, lo[i], af
                elif hi[i] > ep:
                    ep = hi[i]
                    af_ = min(af_ + af, afm)
            else:
                sar = sar + af_ * (ep - sar)
                sar = max(sar, hi[max(0, i - 1)], hi[max(0, i - 2)])
                if hi[i] > sar:
                    tr, sar, ep, af_ = 1, ep, hi[i], af
                elif lo[i] < ep:
                    ep = lo[i]
                    af_ = min(af_ + af, afm)
        ab = sar > cl[-1]
        return {
            "value": round(sar, 2),
            "signal": "SELL" if ab else "BUY",
            "above_price": ab,
            "trend": "DOWN" if ab else "UP",
        }

    # --- ADX ---
    def _adx(self, hi: list[float], lo: list[float], cl: list[float], p: int = 14, ctx: _Context | None = None) -> dict[str, Any]:
        if len(cl) < p + 2:
            return {"value": 20.0, "plus_di": 20.0, "minus_di": 20.0, "signal": "WEAK", "trending": False}
        dmp, dmm = [], []
        for i in range(1, len(cl)):
            u = hi[i] - hi[i - 1]
            d = lo[i - 1] - lo[i]
            dmp.append(max(u, 0.0) if u > d else 0.0)
            dmm.append(max(d, 0.0) if d > u else 0.0)
        tr = ctx.tr if ctx is not None else [
            max(hi[i] - lo[i], abs(hi[i] - cl[i - 1]), abs(lo[i] - cl[i - 1]))
            for i in range(1, len(cl))
        ]

        def wilder_smooth(x: list[float], n: int) -> list[float]:
            s = sum(x[:n])
            r = [s]
            for v in x[n:]:
                s = s - s / n + v
                r.append(s)
            return r

        at = wilder_smooth(tr, p)
        dp = wilder_smooth(dmp, p)
        dm = wilder_smooth(dmm, p)
        dip = [100.0 * dp[i] / at[i] if at[i] else 0.0 for i in range(len(at))]
        dim = [100.0 * dm[i] / at[i] if at[i] else 0.0 for i in range(len(at))]
        dx = [100.0 * abs(dip[i] - dim[i]) / (dip[i] + dim[i]) if (dip[i] + dim[i]) else 0.0 for i in range(len(dip))]
        v = sum(dx[-p:]) / min(p, len(dx)) if dx else 20.0
        return {
            "value": round(v, 1),
            "plus_di": round(dip[-1], 1) if dip else 20.0,
            "minus_di": round(dim[-1], 1) if dim else 20.0,
            "signal": "STRONG" if v > 25 else "WEAK",
            "trending": v > 25,
        }

    # --- RSI (Wilder's smoothed) ---
    def _rsi(self, cl: list[float], p: int = 14) -> dict[str, Any]:
        from backend.signal_primitives import wilder_rsi

        if len(cl) < p + 1:
            return {"value": 50.0, "signal": "NEUTRAL", "oversold": False, "overbought": False, "near_oversold": False, "turning_up": False}
        v_opt = wilder_rsi(cl, period=p)
        v = float(v_opt) if v_opt is not None else 50.0
        pv_opt = wilder_rsi(cl[:-1], period=p) if len(cl) > p + 1 else v
        pv = float(pv_opt) if pv_opt is not None else v
        return {
            "value": round(v, 1),
            "signal": "BUY" if v < 30 else "SELL" if v > 70 else "NEUTRAL",
            "oversold": v < 30,
            "overbought": v > 70,
            "near_oversold": v < 40,
            "turning_up": v > pv,
        }

    # --- Stochastic ---
    def _stoch(self, hi: list[float], lo: list[float], cl: list[float], k: int = 14, d: int = 3) -> dict[str, Any]:
        if len(cl) < k:
            return {"k": 50.0, "d": 50.0, "signal": "NEUTRAL", "oversold": False, "overbought": False}
        kv = []
        for i in range(k - 1, len(cl)):
            h = max(hi[i - k + 1: i + 1])
            l = min(lo[i - k + 1: i + 1])
            kv.append((cl[i] - l) / (h - l) * 100.0 if h != l else 50.0)
        kc = kv[-1]
        dc = sum(kv[-d:]) / d if len(kv) >= d else kc
        return {
            "k": round(kc, 1),
            "d": round(dc, 1),
            "signal": "BUY" if kc < 20 else "SELL" if kc > 80 else "NEUTRAL",
            "oversold": kc < 20,
            "overbought": kc > 80,
        }

    # --- CCI ---
    def _cci(self, hi: list[float], lo: list[float], cl: list[float], p: int = 20, ctx: _Context | None = None) -> dict[str, Any]:
        if len(cl) < p:
            return {"value": 0.0, "signal": "NEUTRAL"}
        tp = ctx.typical if ctx is not None else [(hi[i] + lo[i] + cl[i]) / 3.0 for i in range(len(cl))]
        avg = sum(tp[-p:]) / p
        md = sum(abs(t - avg) for t in tp[-p:]) / p
        v = (tp[-1] - avg) / (0.015 * md) if md else 0.0
        return {"value": round(v, 1), "signal": "BUY" if v < -100 else "SELL" if v > 100 else "NEUTRAL"}

    # --- Williams %R ---
    def _willr(self, hi: list[float], lo: list[float], cl: list[float], p: int = 14) -> dict[str, Any]:
        if len(cl) < p:
            return {"value": -50.0, "signal": "NEUTRAL", "oversold": False}
        h, l = max(hi[-p:]), min(lo[-p:])
        wr = ((h - cl[-1]) / (h - l) * -100.0) if h != l else -50.0
        return {"value": round(wr, 1), "signal": "BUY" if wr < -80 else "SELL" if wr > -20 else "NEUTRAL", "oversold": wr < -80}

    # --- Bollinger Bands ---
    def _bb(self, cl: list[float], p: int = 20, sd: float = 2.0) -> dict[str, Any]:
        if len(cl) < p:
            x = cl[-1] if cl else 0.0
            return {"upper": x, "middle": x, "lower": x, "signal": "NEUTRAL", "squeeze": False, "width": 0.0, "position": 50.0, "near_lower": False, "near_upper": False}
        r = cl[-p:]
        avg = sum(r) / p
        std = math.sqrt(sum((x - avg) ** 2 for x in r) / p)
        u, l = avg + sd * std, avg - sd * std
        pr = cl[-1]
        w = (u - l) / avg * 100.0 if avg else 0.0
        pos = ((pr - l) / (u - l) * 100.0) if u != l else 50.0
        return {
            "upper": round(u, 2),
            "middle": round(avg, 2),
            "lower": round(l, 2),
            "signal": "BUY" if pr < l else "SELL" if pr > u else "NEUTRAL",
            "squeeze": w < 3.0,
            "width": round(w, 2),
            "position": round(pos, 1),
            "near_lower": pos < 15.0,
            "near_upper": pos > 85.0,
        }

    # --- ATR ---
    def _atr(self, hi: list[float], lo: list[float], cl: list[float], p: int = 14, ctx: _Context | None = None) -> dict[str, Any]:
        if len(cl) < p + 1:
            return {"value": 1.0, "atr_pct": 1.5, "level": "NORMAL", "sl_1x": 0.0, "sl_2x": 0.0, "sl_3x": 0.0}
        tr = ctx.tr if ctx is not None else [max(hi[i] - lo[i], abs(hi[i] - cl[i - 1]), abs(lo[i] - cl[i - 1])) for i in range(1, len(cl))]
        v = sum(tr[-p:]) / p
        pr = cl[-1]
        pct = v / pr * 100.0 if pr else 1.5
        return {
            "value": round(v, 2),
            "atr_pct": round(pct, 2),
            "level": "HIGH" if pct > 3 else "LOW" if pct < 1 else "NORMAL",
            "sl_1x": round(pr - v, 2),
            "sl_2x": round(pr - 2 * v, 2),
            "sl_3x": round(pr - 3 * v, 2),
        }

    # --- Keltner Channel ---
    def _keltner(self, hi: list[float], lo: list[float], cl: list[float], p: int = 20, m: float = 2.0, ctx: _Context | None = None) -> dict[str, Any]:
        if len(cl) < p:
            x = cl[-1] if cl else 0.0
            return {"upper": x, "middle": x, "lower": x, "signal": "NEUTRAL"}
        ev = self._ema(cl, p, ctx=ctx)
        at = self._atr(hi, lo, cl, min(p, len(cl) - 1), ctx=ctx)["value"]
        u, l, pr = ev + m * at, ev - m * at, cl[-1]
        return {"upper": round(u, 2), "middle": round(ev, 2), "lower": round(l, 2), "signal": "BUY" if pr < l else "SELL" if pr > u else "NEUTRAL"}

    # --- Supertrend (full trailing state) ---
    def _supertrend(self, hi: list[float], lo: list[float], cl: list[float], p: int = 10, m: float = 3.0, ctx: _Context | None = None) -> dict[str, Any]:
        if len(cl) < p + 2:
            return {"value": 0.0, "signal": "NEUTRAL", "uptrend": False}
        tr_base = ctx.tr if ctx is not None else [max(hi[i] - lo[i], abs(hi[i] - cl[i - 1]), abs(lo[i] - cl[i - 1])) for i in range(1, len(cl))]
        tr = [0.0, *tr_base]
        direction = 1
        st_val = cl[0]
        prev_upper = float("inf")
        prev_lower = float("-inf")
        for i in range(p, len(cl)):
            atr = sum(tr[i - p + 1: i + 1]) / p
            mid = (hi[i] + lo[i]) / 2.0
            upper = mid + m * atr
            lower = mid - m * atr
            if i > p:
                if lower > prev_lower or cl[i - 1] < prev_lower:
                    pass
                else:
                    lower = prev_lower
                if upper < prev_upper or cl[i - 1] > prev_upper:
                    pass
                else:
                    upper = prev_upper
            if cl[i] > prev_upper:
                direction = 1
            elif cl[i] < prev_lower:
                direction = -1
            st_val = lower if direction == 1 else upper
            prev_upper, prev_lower = upper, lower
        up = direction == 1
        return {"value": round(st_val, 2), "signal": "BUY" if up else "SELL", "uptrend": up}

    # --- OBV ---
    def _obv(self, cl: list[float], vl: list[float]) -> dict[str, Any]:
        if len(cl) < 2:
            return {"value": 0.0, "signal": "NEUTRAL", "divergence": False, "bullish_div": False, "trend": "SIDEWAYS"}
        o = [0.0]
        for i in range(1, len(cl)):
            if cl[i] > cl[i - 1]:
                o.append(o[-1] + vl[i])
            elif cl[i] < cl[i - 1]:
                o.append(o[-1] - vl[i])
            else:
                o.append(o[-1])
        on = o[-1]
        o5 = o[-6] if len(o) > 5 else o[0]
        pn = cl[-1]
        p5 = cl[-6] if len(cl) > 5 else cl[0]
        ou, pu = on > o5, pn > p5
        bd = not pu and ou
        return {
            "value": round(on, 2),
            "signal": "BUY" if ou and pu else "SELL" if not ou and not pu else "NEUTRAL",
            "divergence": bd,
            "bullish_div": bd,
            "trend": "UP" if ou else "DOWN",
        }

    # --- VWAP ---
    def _vwap(self, hi: list[float], lo: list[float], cl: list[float], vl: list[float], ctx: _Context | None = None) -> dict[str, Any]:
        if not vl or not cl:
            return {"value": 0.0, "signal": "NEUTRAL", "above": False, "diff_pct": 0.0}
        n = min(20, len(cl))
        tp = ctx.typical[-n:] if ctx is not None else [(hi[i] + lo[i] + cl[i]) / 3.0 for i in range(-n, 0)]
        vol = vl[-n:]
        tv = sum(tp[i] * vol[i] for i in range(n))
        tv2 = sum(vol)
        v = tv / tv2 if tv2 else cl[-1]
        pr = cl[-1]
        return {
            "value": round(v, 2),
            "signal": "BUY" if pr > v else "SELL",
            "above": pr > v,
            "diff_pct": round((pr - v) / v * 100.0, 2) if v else 0.0,
        }

    # --- Volume SMA ---
    def _vsma(self, vl: list[float], p: int = 20) -> dict[str, Any]:
        if not vl:
            return {"current": 0, "average": 0, "ratio": 1.0, "high_volume": False}
        avg = sum(vl[-p:]) / min(p, len(vl))
        cur = vl[-1]
        r = cur / avg if avg else 1.0
        return {"current": int(cur), "average": int(avg), "ratio": round(r, 2), "high_volume": r > 1.5}

    # --- Fibonacci Retracement ---
    def _fib(self, hi: list[float], lo: list[float], cl: list[float]) -> dict[str, Any]:
        if len(cl) < 20:
            return {"levels": {}, "golden_ratio": 0.0, "nearest": "50", "near_key": False, "signal": "NEUTRAL"}
        n = min(60, len(cl))
        h, l = max(hi[-n:]), min(lo[-n:])
        d, pr = h - l, cl[-1]
        lvl = {
            "0": round(h, 2),
            "23.6": round(h - 0.236 * d, 2),
            "38.2": round(h - 0.382 * d, 2),
            "50": round(h - 0.5 * d, 2),
            "61.8": round(h - 0.618 * d, 2),
            "78.6": round(h - 0.786 * d, 2),
            "100": round(l, 2),
        }
        nearest = min(lvl.items(), key=lambda x: abs(x[1] - pr))
        nk = abs(pr - nearest[1]) / pr < 0.02 if pr else False
        return {
            "levels": lvl,
            "golden_ratio": lvl["61.8"],
            "nearest": nearest[0],
            "near_key": nk,
            "signal": "BUY" if nk and pr <= lvl["50"] else "SELL" if nk and pr >= lvl["23.6"] else "NEUTRAL",
        }

    # --- Pivot Points ---
    def _pivots(self, hi: list[float], lo: list[float], cl: list[float]) -> dict[str, Any]:
        if len(cl) < 2:
            p = cl[-1] if cl else 0.0
            return {"pivot": p, "r1": p, "r2": p, "s1": p, "s2": p, "above_pivot": True, "signal": "NEUTRAL"}
        h, l, c = hi[-2], lo[-2], cl[-2]
        pv = (h + l + c) / 3.0
        r1, r2 = 2 * pv - l, pv + (h - l)
        s1, s2 = 2 * pv - h, pv - (h - l)
        pr = cl[-1]
        return {
            "pivot": round(pv, 2),
            "r1": round(r1, 2),
            "r2": round(r2, 2),
            "s1": round(s1, 2),
            "s2": round(s2, 2),
            "above_pivot": pr > pv,
            "signal": "BUY" if pr > pv else "SELL",
        }

    # --- Ichimoku Cloud ---
    def _ichimoku(self, hi: list[float], lo: list[float], cl: list[float]) -> dict[str, Any]:
        if len(cl) < 52:
            return {"signal": "NEUTRAL", "above_cloud": False, "below_cloud": False, "in_cloud": False, "cloud_thick": 0.0}

        def hla(h: list[float], l: list[float], n: int) -> float:
            return (max(h[-n:]) + min(l[-n:])) / 2.0

        tk, kj = hla(hi, lo, 9), hla(hi, lo, 26)
        sa, sb = (tk + kj) / 2.0, hla(hi, lo, 52)
        ct, cb = max(sa, sb), min(sa, sb)
        pr = cl[-1]
        a, b, ic = pr > ct, pr < cb, cb <= pr <= ct
        th = round(abs(sa - sb) / pr * 100.0, 2) if pr else 0.0
        return {
            "signal": "BUY" if a else "SELL" if b else "NEUTRAL",
            "above_cloud": a,
            "below_cloud": b,
            "in_cloud": ic,
            "cloud_thick": th,
            "tk_cross_bull": tk > kj,
            "tenkan": round(tk, 2),
            "kijun": round(kj, 2),
            "cloud_top": round(ct, 2),
            "cloud_bottom": round(cb, 2),
        }

    # --- Support & Resistance ---
    def _sr(self, hi: list[float], lo: list[float], cl: list[float], lb: int = 20) -> dict[str, Any]:
        if len(cl) < lb:
            p = cl[-1] if cl else 0.0
            return {"support": p, "resistance": p, "near_support": False, "near_resist": False, "position_pct": 50.0}
        s, r, pr = min(lo[-lb:]), max(hi[-lb:]), cl[-1]
        return {
            "support": round(s, 2),
            "resistance": round(r, 2),
            "near_support": abs(pr - s) / s < 0.03 if s else False,
            "near_resist": abs(pr - r) / r < 0.03 if r else False,
            "position_pct": round((pr - s) / (r - s) * 100.0, 1) if r != s else 50.0,
        }

    # --- Composite Score, Consensus, Reversal & Trade Plan ---
    def _score(self, rsi, macd, ema50, bb, adx, obv, supert, stoch, price, sma50) -> int:
        s = 50
        if rsi["signal"] == "BUY":
            s += 15
        elif rsi["signal"] == "SELL":
            s -= 15
        if macd["signal"] == "BUY":
            s += 20
        elif macd["signal"] == "SELL":
            s -= 20
        if price > ema50:
            s += 10
        elif price < ema50:
            s -= 10
        if bb["signal"] == "BUY":
            s += 10
        elif bb["signal"] == "SELL":
            s -= 10
        if supert["signal"] == "BUY":
            s += 15
        elif supert["signal"] == "SELL":
            s -= 15
        if obv["signal"] == "BUY":
            s += 10
        elif obv["signal"] == "SELL":
            s -= 10
        if adx["trending"]:
            s += int((s - 50) * 0.2)
        if price > sma50:
            s += 5
        else:
            s -= 5
        return max(0, min(100, s))

    def _count_signals(self, price, rsi, macd, bb, psar, supert, sma20, sma50, ema50, stoch, obv, ichi, vwap, pivots) -> dict[str, Any]:
        bull = bear = neu = 0
        for sig in [
            rsi["signal"], macd["signal"], bb["signal"], psar["signal"],
            supert["signal"], obv["signal"], ichi["signal"], stoch["signal"],
            vwap["signal"], pivots["signal"],
        ]:
            if sig == "BUY":
                bull += 1
            elif sig == "SELL":
                bear += 1
            else:
                neu += 1
        for ma in (sma20, sma50, ema50):
            if price > ma:
                bull += 1
            elif price < ma:
                bear += 1
            else:
                neu += 1
        total = bull + bear + neu
        bp = bull / total * 100.0 if total else 50.0
        return {
            "bullish": bull,
            "bearish": bear,
            "neutral": neu,
            "total": total,
            "bull_pct": round(bp, 1),
            "consensus": "BULL" if bp > 60 else "BEAR" if bp < 40 else "NEUTRAL",
        }

    def _trend_bias(self, price, sma20, sma50, ema50, macd) -> str:
        s = 0
        if price > sma20:
            s += 1
        if price > sma50:
            s += 1
        if price > ema50:
            s += 1
        if macd["signal"] == "BUY":
            s += 1
        return "UPTREND" if s >= 3 else "DOWNTREND" if s <= 1 else "SIDEWAYS"

    def _reversal(self, rsi, macd, sr, cl) -> int:
        s = 0
        if rsi["oversold"]:
            s += 30
        if rsi["turning_up"]:
            s += 20
        if macd["crossover"]:
            s += 25
        if sr["near_support"]:
            s += 15
        if len(cl) >= 2 and cl[-1] > cl[-2]:
            s += 10
        return min(100, s)

    def _recommend(self, score: int, sigs: dict[str, Any]) -> str:
        bp = sigs["bull_pct"]
        if score >= 75 and bp >= 70:
            return "STRONG_BUY"
        if score >= 60 and bp >= 55:
            return "BUY"
        if score <= 25 and bp <= 30:
            return "STRONG_SELL"
        if score <= 40 and bp <= 45:
            return "SELL"
        return "HOLD"

    def _trade_plan(self, price: float, atr_val: float, rec: str) -> dict[str, Any]:
        if price <= 0:
            return {"entry": 0.0, "sl_1atr": 0.0, "sl_2atr": 0.0, "target_1": 0.0, "target_2": 0.0, "rr_ratio": 0.0}
        a = max(atr_val, price * 0.01)
        is_sell = str(rec or "").upper() in ("SELL", "STRONG_SELL")
        if is_sell:
            sl_1 = round(price + a, 2)
            sl_2 = round(price + 2 * a, 2)
            t1 = round(max(0.05, price - 3 * a), 2)
            t2 = round(max(0.05, price - 4 * a), 2)
            risk = sl_2 - price
            rr = round((price - t1) / risk, 2) if risk > 0 else 1.5
        else:
            sl_1 = round(price - a, 2)
            sl_2 = round(max(0.05, price - 2 * a), 2)
            t1 = round(price + 3 * a, 2)
            t2 = round(price + 4 * a, 2)
            risk = price - sl_2
            rr = round((t1 - price) / risk, 2) if risk > 0 else 1.5
        return {
            "entry": round(price, 2),
            "sl_1atr": sl_1,
            "sl_2atr": sl_2,
            "target_1": t1,
            "target_2": t2,
            "rr_ratio": rr,
            "bias": rec,
        }

    def _empty(self, symbol: str) -> dict[str, Any]:
        return {
            "symbol": symbol,
            "bars": 0,
            "price": 0.0,
            "score": 50,
            "recommendation": "HOLD",
            "trade_plan": {"entry": 0.0, "sl_1atr": 0.0, "sl_2atr": 0.0, "target_1": 0.0, "target_2": 0.0, "rr_ratio": 0.0},
            "rsi": {"value": 50.0, "signal": "NEUTRAL", "oversold": False, "overbought": False, "turning_up": False},
            "macd": {"value": 0.0, "signal_line": 0.0, "signal": "NEUTRAL", "hist": 0.0, "crossover": False, "above_zero": False},
            "bb": {"upper": 0.0, "middle": 0.0, "lower": 0.0, "signal": "NEUTRAL", "squeeze": False, "position": 50.0},
            "supertrend": {"value": 0.0, "signal": "NEUTRAL", "uptrend": False},
            "obv": {"value": 0.0, "signal": "NEUTRAL", "divergence": False, "trend": "SIDEWAYS"},
            "ichimoku": {"signal": "NEUTRAL", "above_cloud": False, "cloud_thick": 0.0},
            "fibonacci": {"levels": {}, "golden_ratio": 0.0, "signal": "NEUTRAL"},
            "atr": {"value": 1.0, "atr_pct": 1.5, "sl_1x": 0.0, "sl_2x": 0.0, "sl_3x": 0.0},
            "sr": {"support": 0.0, "resistance": 0.0, "near_support": False, "near_resist": False},
            "pivots": {"pivot": 0.0, "r1": 0.0, "r2": 0.0, "s1": 0.0, "s2": 0.0, "signal": "NEUTRAL"},
            "stoch": {"k": 50.0, "d": 50.0, "signal": "NEUTRAL"},
            "cci": {"value": 0.0, "signal": "NEUTRAL"},
            "willr": {"value": -50.0, "signal": "NEUTRAL"},
            "vwap": {"value": 0.0, "signal": "NEUTRAL", "above": False},
            "vol_sma": {"current": 0, "average": 0, "ratio": 1.0, "high_volume": False},
            "psar": {"value": 0.0, "signal": "NEUTRAL"},
            "adx": {"value": 20.0, "trending": False, "signal": "WEAK"},
            "keltner": {"signal": "NEUTRAL"},
            "signals": {"bullish": 0, "bearish": 0, "neutral": 0, "total": 0, "bull_pct": 50.0, "consensus": "NEUTRAL"},
            "trend_bias": "SIDEWAYS",
            "reversal_prob": 0,
        }


_ENGINE = TechnicalEngine()


def analyze_symbol_technicals(
    symbol: str,
    period: str = "1y",
    include_dhan: bool = True,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Fetch cached OHLCV for `symbol` and compute all 20+ DEV_14/AquaPro indicators.

    When DhanHQ v2 is configured and `include_dhan=True`, also attaches Dhan's
    24 server-computed indicators under `dhan_indicators`.
    """
    norm_sym = symbol.upper()
    ttl = _indicator_ttl_seconds()
    now = time.monotonic()

    # Fast L0 check via lightweight peek_history_meta (avoids df.copy() on warm market cache)
    if not force_refresh and ttl > 0 and get_history is _ORIG_GET_HISTORY:
        try:
            from backend.market_cache import peek_history_meta

            peek = peek_history_meta(symbol, period=period)
            if peek and peek.get("within_ttl") and peek.get("latest_bar"):
                peek_epoch = _ts_to_epoch_s(peek["latest_bar"])
                with _CACHE_LOCK:
                    hit = _RESULT_CACHE.get((norm_sym, str(period), peek_epoch))
                    if hit is not None and (now - hit[0]) < ttl:
                        cached = dict(hit[1])
                        if not include_dhan:
                            cached.pop("dhan_indicators", None)
                        return cached
        except Exception:
            pass

    meta: dict[str, Any] = {}
    if get_history is _ORIG_GET_HISTORY:
        df, meta = _cache_get_history_meta(symbol, period=period, force_refresh=force_refresh)
    else:
        df = get_history(symbol, period=period)

    bar_epoch = _last_bar_epoch_s(df)
    cache_key = (norm_sym, str(period), bar_epoch)

    if not force_refresh and ttl > 0:
        with _CACHE_LOCK:
            hit = _RESULT_CACHE.get(cache_key)
            if hit is not None and (now - hit[0]) < ttl:
                cached = dict(hit[1])
                if not include_dhan:
                    cached.pop("dhan_indicators", None)
                return cached

    result = _ENGINE.compute(df, symbol=norm_sym)
    if meta:
        result["latest_bar"] = meta.get("latest_bar")
        result["fetched_at"] = meta.get("fetched_at")
        result["fetched_at_ist"] = meta.get("fetched_at_ist")
        if meta.get("source"):
            result["data_source"] = str(meta["source"])
    if include_dhan:
        try:
            from backend.brokers.dhan import dhan_ready, get_dhan_client
            if dhan_ready():
                from backend.fast_store import fast_get, fast_set
                dhan_cache_key = f"dhan:tech:{norm_sym}:D"
                dhan_ind = None if force_refresh else fast_get(dhan_cache_key)
                if dhan_ind is None:
                    dhan_ind = get_dhan_client().get_technical_indicators(symbol, timeframe="D")
                    if dhan_ind:
                        fast_set(dhan_cache_key, dhan_ind, ttl_seconds=180)
                if dhan_ind:
                    result["dhan_indicators"] = dhan_ind
        except Exception:
            pass
    result.setdefault("data_source", "yfinance")

    with _CACHE_LOCK:
        if cache_key in _RESULT_CACHE:
            _RESULT_CACHE.move_to_end(cache_key)
        _RESULT_CACHE[cache_key] = (now, dict(result))
        while len(_RESULT_CACHE) > _MAX_RESULT_CACHE_ENTRIES:
            _RESULT_CACHE.popitem(last=False)
    return result
