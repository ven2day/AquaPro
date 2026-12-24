"use client";

import { Badge } from "@/components/ui/badge";

export type DecisionAction =
  | "STRONG_BUY"
  | "BUY"
  | "WAIT_PULLBACK"
  | "CONFLICT"
  | "AVOID"
  | "SELL"
  | "WAIT";

export interface DecisionGate {
  id: string;
  label: string;
  passed: boolean;
  detail: string;
}

export interface DecisionFamilyVote {
  id: string;
  name: string;
  vote: "BULL" | "BEAR" | "WAIT";
  reason: string;
}

export interface DecisionTradePlan {
  entry: number | null;
  stop_loss: number | null;
  target_1: number | null;
  target_2: number | null;
  rr_ratio: number | null;
  qty_for_budget: number;
  max_risk_inr: number | null;
  est_profit_t1_inr: number | null;
}

export interface DecisionHoldingInfo {
  source: string;
  quantity: number;
  average_price: number;
  current_value: number;
  pnl: number | null;
  pnl_pct: number | null;
  holding_action: "EXIT" | "TRIM" | "WATCH" | "ADD" | "HOLD";
  holding_reason: string;
}

export interface DecisionItem {
  ticker: string;
  name: string;
  sector: string;
  price: number;
  change_pct: number | null;
  action: DecisionAction;
  action_label: string;
  conviction_pct: number;
  gates_passed: number;
  gates_total: number;
  gates: DecisionGate[];
  bull_families: number;
  bear_families: number;
  has_conflict: boolean;
  families: DecisionFamilyVote[];
  summary: string;
  trade_plan: DecisionTradePlan;
  ml_10d_up_pct: number | null;
  ml_expected_r: number | null;
  dist_s1_pct: number | null;
  is_bottom_support: boolean;
  sr_buy_score: number;
  holding: DecisionHoldingInfo | null;
}

export interface DecisionBoardPayload {
  universe: string;
  budget_inr: number;
  generated_at_epoch: number;
  market: {
    verdict: "GREEN" | "YELLOW" | "RED" | string;
    action: "TRADE" | "SELECTIVE" | "STAND_DOWN" | string;
    headline: string;
    regime: string;
    fii_bias: string;
    fii_net_cr: number | null;
    high_impact_events: number;
  };
  counts: {
    scanned: number;
    buy_now: number;
    strong_buy: number;
    wait_pullback: number;
    conflict: number;
    avoid_or_sell: number;
    holdings_total: number;
    holdings_attention: number;
  };
  buy_now: DecisionItem[];
  wait_pullback: DecisionItem[];
  holdings_actions: DecisionItem[];
  conflicts: DecisionItem[];
  avoids: DecisionItem[];
  verdicts_map: Record<
    string,
    {
      action: DecisionAction;
      action_label: string;
      conviction_pct: number;
      gates_passed: number;
      summary: string;
    }
  >;
}

const ACTION_STYLE: Record<string, string> = {
  STRONG_BUY:
    "bg-emerald-500/20 text-emerald-700 dark:text-emerald-300 border-emerald-500/50 font-bold",
  BUY: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 border-emerald-500/35 font-semibold",
  WAIT_PULLBACK:
    "bg-amber-500/15 text-amber-700 dark:text-amber-300 border-amber-500/40",
  CONFLICT:
    "bg-orange-500/15 text-orange-700 dark:text-orange-300 border-orange-500/40",
  AVOID: "bg-rose-500/15 text-rose-700 dark:text-rose-300 border-rose-500/40",
  SELL: "bg-rose-500/20 text-rose-700 dark:text-rose-300 border-rose-500/50 font-semibold",
  WAIT: "bg-muted text-muted-foreground border-border",
  EXIT: "bg-rose-500/25 text-rose-700 dark:text-rose-300 border-rose-500/50 font-bold",
  TRIM: "bg-orange-500/15 text-orange-700 dark:text-orange-300 border-orange-500/40 font-semibold",
  WATCH: "bg-amber-500/15 text-amber-700 dark:text-amber-300 border-amber-500/40",
  ADD: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 border-emerald-500/40 font-semibold",
  HOLD: "bg-sky-500/15 text-sky-700 dark:text-sky-300 border-sky-500/35",
};

const LABEL_FALLBACK: Record<string, string> = {
  STRONG_BUY: "STRONG BUY",
  BUY: "BUY NOW",
  WAIT_PULLBACK: "WAIT DIP",
  CONFLICT: "CONFLICT",
  AVOID: "AVOID",
  SELL: "SELL / EXIT",
  WAIT: "WAIT",
};

export function DecisionVerdictBadge({
  action,
  label,
  conviction,
  className = "",
}: {
  action: string;
  label?: string;
  conviction?: number | null;
  className?: string;
}) {
  const key = (action || "WAIT").toUpperCase();
  const text = label || LABEL_FALLBACK[key] || key.replaceAll("_", " ");
  return (
    <Badge
      variant="outline"
      className={`font-mono text-[10px] tracking-wide whitespace-nowrap ${ACTION_STYLE[key] || ACTION_STYLE.WAIT} ${className}`}
    >
      {text}
      {conviction != null && Number.isFinite(conviction) ? ` · ${Math.round(conviction)}%` : ""}
    </Badge>
  );
}
