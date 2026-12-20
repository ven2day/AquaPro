"""Canonical Indian NSE Cash-Equity Cost, ADV Liquidity Slippage & ATR Risk Sizing.

Shared across forward testing, backtest estimation, capital protection, and UI sizing
so every strategy evaluates real statutory drag and portfolio heat consistently.
"""

from __future__ import annotations

import math
from typing import Any, Optional

import pandas as pd


# NSE Cash Equity Statutory Rates (fraction of notional unless _INR)
DELIVERY_STT_RATE_BOTH_LEGS = 0.001        # 0.10% on buy + 0.10% on sell
INTRADAY_STT_RATE_SELL = 0.00025           # 0.025% on sell side only
NSE_EXCH_TXN_RATE_LEG = 0.0000297          # 0.00297% per leg
SEBI_TURNOVER_RATE_LEG = 0.000001          # Rs 10/crore = 0.0001% per leg
NSE_IPFT_RATE_LEG = 0.000001               # 0.0001% per leg
DELIVERY_STAMP_DUTY_BUY = 0.00015          # 0.015% on buy value
INTRADAY_STAMP_DUTY_BUY = 0.00003          # 0.003% on buy value
DELIVERY_DP_CHARGE_INR = 21.83             # Rs 18.50 + 18% GST on delivery sell
GST_RATE = 0.18


def compute_adv_20d_cr(hist: Optional[pd.DataFrame]) -> Optional[float]:
    """Compute 20-day Average Daily Turnover in INR Crores from OHLCV dataframe."""
    if hist is None or hist.empty or "Close" not in hist.columns or "Volume" not in hist.columns:
        return None
    tail = hist.tail(20)
    try:
        closes = tail["Close"].astype(float)
        vols = tail["Volume"].astype(float)
        turnover = (closes * vols).dropna()
        if turnover.empty:
            return None
        adv_inr = float(turnover.mean())
        return round(adv_inr / 1e7, 2) if adv_inr >= 0 else None
    except Exception:
        return None


def estimate_nse_roundtrip_cost(
    notional_inr: float,
    mode: str = "delivery",
    hist: Optional[pd.DataFrame] = None,
    custom_slippage_pct: float = 0.0,
    brokerage_per_order_inr: float = 0.0,
) -> dict[str, Any]:
    """Estimate itemized NSE round-trip statutory taxes, DP charge, and ADV market impact."""
    notional = max(1.0, float(notional_inr or 0.0))
    m = "intraday" if str(mode).strip().lower() == "intraday" else "delivery"

    if m == "intraday":
        stt = notional * INTRADAY_STT_RATE_SELL
        stamp = notional * INTRADAY_STAMP_DUTY_BUY
        dp_inr = 0.0
        brok = min(float(brokerage_per_order_inr or 20.0), notional * 0.0003) * 2.0
    else:
        stt = notional * DELIVERY_STT_RATE_BOTH_LEGS * 2.0
        stamp = notional * DELIVERY_STAMP_DUTY_BUY
        dp_inr = DELIVERY_DP_CHARGE_INR
        brok = float(brokerage_per_order_inr or 0.0) * 2.0

    exch_txn = notional * NSE_EXCH_TXN_RATE_LEG * 2.0
    sebi_fee = notional * SEBI_TURNOVER_RATE_LEG * 2.0
    ipft_fee = notional * NSE_IPFT_RATE_LEG * 2.0
    gst = (brok + exch_txn + sebi_fee + ipft_fee) * GST_RATE

    statutory_inr = round(stt + stamp + exch_txn + sebi_fee + ipft_fee + gst + dp_inr + brok, 2)
    statutory_pct = round((statutory_inr / notional) * 100.0, 4)

    adv_cr = compute_adv_20d_cr(hist)
    impact_pct = 0.0
    participation_pct: Optional[float] = None
    liquidity_flag = "OK"

    if adv_cr is not None and adv_cr > 0:
        adv_inr = adv_cr * 1e7
        part = notional / adv_inr
        participation_pct = round(part * 100.0, 4)
        # Concave square-root impact model above institutional micro-participation
        impact_pct = round(min(2.0, 0.05 + 0.5 * math.sqrt(part) * 100.0), 4)
        if adv_cr < 2.0:
            liquidity_flag = "ILLIQUID_MICROCAP"
        elif adv_cr < 5.0:
            liquidity_flag = "THIN_LIQUIDITY"
        elif part > 0.01:
            liquidity_flag = "HIGH_IMPACT"
    elif adv_cr is not None and adv_cr == 0:
        liquidity_flag = "ZERO_VOLUME"

    extra_slip_pct = max(0.0, float(custom_slippage_pct or 0.0))
    total_pct = round(statutory_pct + max(extra_slip_pct, impact_pct), 4)
    total_inr = round(notional * total_pct / 100.0, 2)

    return {
        "mode": m,
        "notional_inr": round(notional, 2),
        "statutory_cost_inr": statutory_inr,
        "statutory_cost_pct": statutory_pct,
        "impact_slippage_pct": round(impact_pct, 4),
        "effective_slippage_pct": round(max(extra_slip_pct, impact_pct), 4),
        "total_cost_inr": total_inr,
        "total_cost_pct": total_pct,
        "adv_20d_cr": adv_cr,
        "participation_pct": participation_pct,
        "liquidity_flag": liquidity_flag,
        "breakdown": {
            "stt_inr": round(stt, 2),
            "stamp_duty_inr": round(stamp, 2),
            "exchange_txn_inr": round(exch_txn, 2),
            "sebi_ipft_inr": round(sebi_fee + ipft_fee, 2),
            "gst_inr": round(gst, 2),
            "dp_charge_inr": round(dp_inr, 2),
            "brokerage_inr": round(brok, 2),
        },
    }


def compute_risk_position_size(
    capital_inr: float,
    risk_pct: float,
    entry_price: float,
    stop_loss_price: float,
    target_price: Optional[float] = None,
    direction: str = "long",
    max_position_pct: float = 20.0,
    max_portfolio_heat_pct: float = 6.0,
    open_positions: Optional[list[dict[str, Any]]] = None,
    sector: Optional[str] = None,
    hist: Optional[pd.DataFrame] = None,
) -> dict[str, Any]:
    """Size position by fixed equity-at-risk per ATR stop, capped by single-name and heat limits."""
    cap = max(0.0, float(capital_inr or 0.0))
    rpct = max(0.05, min(10.0, float(risk_pct or 1.0)))
    entry = float(entry_price or 0.0)
    sl = float(stop_loss_price or 0.0)
    is_short = str(direction or "long").strip().lower() in {"short", "sell"}

    stop_dist = (sl - entry) if is_short else (entry - sl)
    if cap <= 0 or entry <= 0 or stop_dist <= 0:
        return {
            "ok": False,
            "error": "Entry, capital, and valid stop-loss distance are required.",
            "shares": 0,
        }

    risk_budget_inr = cap * (rpct / 100.0)
    risk_shares = int(math.floor(risk_budget_inr / stop_dist))
    cap_shares = int(math.floor((cap * (max(1.0, float(max_position_pct)) / 100.0)) / entry))
    shares = max(0, min(risk_shares, cap_shares))
    capped_by_concentration = risk_shares > cap_shares

    pos_val = round(shares * entry, 2)
    pos_pct = round((pos_val / cap) * 100.0, 2) if cap > 0 else 0.0
    actual_risk_inr = round(shares * stop_dist, 2)
    actual_risk_pct = round((actual_risk_inr / cap) * 100.0, 2) if cap > 0 else 0.0

    # Portfolio heat across existing positions
    open_heat_inr = 0.0
    sector_count = 0
    for pos in open_positions or []:
        qty = float(pos.get("quantity") or 0.0)
        avg = float(pos.get("average_price") or pos.get("cur_price") or 0.0)
        if qty <= 0 or avg <= 0:
            continue
        pos_sl = pos.get("stop_loss_price")
        if pos_sl and float(pos_sl) > 0:
            per_share_risk = abs(avg - float(pos_sl))
        else:
            # Conservative fallback stop assumption (8%) when an existing holding lacks an explicit SL
            per_share_risk = avg * 0.08
        open_heat_inr += qty * per_share_risk
        if sector and str(pos.get("sector") or "").lower() == sector.lower():
            sector_count += 1

    open_heat_pct = round((open_heat_inr / cap) * 100.0, 2) if cap > 0 else 0.0
    projected_heat_pct = round(open_heat_pct + actual_risk_pct, 2)
    heat_breached = projected_heat_pct > float(max_portfolio_heat_pct)

    cost_info = estimate_nse_roundtrip_cost(pos_val if pos_val > 0 else cap * 0.05, mode="delivery", hist=hist)

    rr_gross = None
    rr_net = None
    net_profit_inr = None
    if target_price is not None and float(target_price) > 0 and shares > 0:
        tgt = float(target_price)
        tgt_dist = (entry - tgt) if is_short else (tgt - entry)
        if tgt_dist > 0:
            rr_gross = round(tgt_dist / stop_dist, 2)
            gross_profit = shares * tgt_dist
            net_profit_inr = round(gross_profit - cost_info["total_cost_inr"], 2)
            net_risk_inr = actual_risk_inr + cost_info["total_cost_inr"]
            rr_net = round(net_profit_inr / net_risk_inr, 2) if net_risk_inr > 0 else None

    return {
        "ok": True,
        "shares": shares,
        "risk_shares": risk_shares,
        "capped_by_concentration": capped_by_concentration,
        "position_value_inr": pos_val,
        "position_pct": pos_pct,
        "risk_inr": actual_risk_inr,
        "actual_risk_pct": actual_risk_pct,
        "open_heat_pct": open_heat_pct,
        "projected_heat_pct": projected_heat_pct,
        "max_portfolio_heat_pct": float(max_portfolio_heat_pct),
        "heat_breached": heat_breached,
        "sector_holdings_count": sector_count,
        "nse_costs": cost_info,
        "rr_gross": rr_gross,
        "rr_net": rr_net,
        "net_profit_inr": net_profit_inr,
    }
