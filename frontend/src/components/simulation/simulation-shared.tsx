"use client";

import { Suspense, useCallback, useEffect, useState } from "react";
import dynamic from "next/dynamic";
import { useSearchParams } from "next/navigation";
import {
  openPaperTrade,
  listPaperTrades,
  refreshPaperTrades,
  getPaperTradingStats,
  deletePaperTrade,
  closePaperTrade,
  runRecommenderBacktest,
  compareObVsAtrBacktest,
  listRecommenderBacktests,
  getRecommenderBacktestResult,
  getSimulationDecisionSummary,
} from "@/lib/api";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { HelpSection } from "@/components/HelpSection";
import { GlobalUniverseBar } from "@/components/GlobalUniverseBar";
import { TickerSearch } from "@/components/TickerSearch";
import { useRecommendationWorkflowStore } from "@/lib/store";
import {
  CanonicalSignalBadge,
  StrategyTagPills,
  inferStrategyTags,
} from "@/components/signals/UnifiedSignalView";
import { ForwardTestingPanel } from "@/components/simulation/ForwardTestingPanel";
import {
  type PerformanceAllResponse,
} from "@/components/simulation/StrategyPerformancePanel";
import {
  SimulationAdvisorDeck,
  type SimulationDecisionSummary,
  type StopRecoveryStats,
} from "@/components/simulation/SimulationAdvisorDeck";

const StockChartDialog = dynamic(
  () => import("@/components/charts/StockChartDialog").then((m) => m.StockChartDialog),
  { ssr: false, loading: () => <div className="h-[400px] animate-pulse rounded-md bg-muted" /> },
);
import {
  FlaskConical,
  Loader2,
  RefreshCw,
  Trash2,
  X,
  Play,
  BarChart3,
  ChevronDown,
  ChevronRight,
  Sparkles,
  Radar,
  Target,
  Brain,
  Calendar,
  Download,
  Search,
  Rocket,
  ShieldAlert,
  PlusCircle,
  CandlestickChart,
  ArrowUp,
  ArrowDown,
  ArrowUpDown,
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import { toast } from "sonner";
import { statusColors, directionBg } from "@/lib/status-colors";
import { errorMessage, formatISTDateTime, getISTDateInputValue } from "@/lib/utils";

// --- Paper trades (backend/routers/simulation.py + backend/simulation.py) ---

// One recommender signal, as built by _analyze_stock() in backend/recommender.py
// and stored JSON-encoded in paper_trades.triggered_signals.
export interface TriggeredSignal {
  type: string;
  direction: string; // "BULLISH" | "BEARISH" | "FADE" | "NEUTRAL"
  value?: string;
  weight: number;
}

// A paper_trades row from list_paper_trades() in backend/db.py
export interface PaperTrade {
  id: number;
  ticker: string;
  source: string; // "recommendation" | "scanner" | "ai_analysis" | "manual" | ...
  strategy: string | null;
  direction: "LONG" | "SHORT";
  signal: string | null;
  timeframe?: "1d" | "2h" | "4h" | string | null;
  score: number | null;
  confidence: string | null;
  success_probability: number | null;
  // Decoded from JSON by list_paper_trades(); if decoding fails the raw string is
  // left in place, so check Array.isArray before reading it as a list.
  triggered_signals: TriggeredSignal[] | string | null;
  entry_price: number;
  quantity?: number | null;
  capital_inr?: number | null;
  current_price?: number | null;
  close_price?: number | null;
  closed_pnl_pct?: number | null;
  closed_at?: string | null;
  live_pnl_pct?: number | null;
  live_pnl_inr?: number | null;
  split_suspect?: boolean;
  stop_loss?: number | null;
  target_1?: number | null;
  target_2?: number | null;
  entry_date: string;
  entry_datetime: string;
  price_1d: number | null;
  price_3d: number | null;
  price_5d: number | null;
  price_10d: number | null;
  price_15d?: number | null;
  price_30d?: number | null;
  pnl_1d_pct: number | null;
  pnl_3d_pct: number | null;
  pnl_5d_pct: number | null;
  pnl_10d_pct: number | null;
  pnl_15d_pct?: number | null;
  pnl_30d_pct?: number | null;
  status: "active" | "stop_hit" | "target_hit" | "time_exit" | "quarantined" | "expired" | "manually_closed";
  notes: string | null;
  regime_at_entry: string | null;
  updated_at: string;
}

// GET /api/simulation/paper-trades
export interface PaperTradesResponse {
  trades: PaperTrade[];
  count: number;
}

// compute_stats() inside paper_trading_stats()
export interface HorizonStats {
  count: number;
  win_rate: number;
  avg_return: number;
  best: number;
  worst: number;
}

export type Horizon = "1d" | "3d" | "5d" | "10d" | "15d" | "30d";

// GET /api/simulation/paper-trades/stats → paper_trading_stats()
export interface PaperLiveSummary {
  active_count: number;
  closed_count: number;
  capital_deployed_inr: number;
  unrealized_pnl_inr: number;
  unrealized_pnl_pct: number;
  realized_pnl_inr: number;
  net_pnl_inr: number;
  closed_win_rate: number;
}

export type PaperTradingStats = {
  total_trades: number;
  active: number;
  expired: number;
  live_summary?: PaperLiveSummary;
} & Record<`horizon_${Horizon}`, HorizonStats>;

// POST /api/simulation/paper-trades/refresh → refresh_paper_trade_prices()
export interface RefreshPaperTradesResponse {
  ok: true;
  updated: number;
  total_active: number;
  shadow: unknown;
}

// PUT /api/simulation/paper-trades/{id}/close → close_paper_trade()
export type ClosePaperTradeResponse =
  | {
      ok: true;
      trade_id: number;
      ticker: string;
      entry_price: number;
      close_price: number;
      pnl_pct: number;
      direction: string;
    }
  | { ok: false; error: string };

// --- Historical recommender backtest ---

// _evaluate_stock_at_index() only emits these four
export type RecommenderSignal = "STRONG BUY" | "BUY" | "SELL" | "STRONG SELL";

// A recommender_backtests row from get_recommender_backtest() / run_recommender_backtest()
export interface RecommenderBacktestRow {
  id?: number;
  run_id: string;
  trade_date: string;
  interval?: "1d" | "2h" | "4h";
  ticker: string;
  signal: RecommenderSignal;
  score: number;
  confidence: "HIGH" | "MEDIUM" | "LOW";
  success_probability: number;
  entry_price: number;
  stop_loss?: number | null;
  target_1?: number | null;
  target_2?: number | null;
  trade_outcome?: "T2_HIT" | "T1_HIT" | "STOP_HIT" | "EXPIRED" | null;
  bars_to_outcome?: number | null;
  max_favorable_pct?: number | null;
  max_adverse_pct?: number | null;
  peak_pct?: number | null;
  peak_bar?: number | null;
  trough_pct?: number | null;
  trough_bar?: number | null;
  recovery_bar?: number | null;
  triggered_signals?: TriggeredSignal[] | null;
  return_1d: number | null;
  return_3d: number | null;
  return_5d: number | null;
  return_10d: number | null;
  return_15d?: number | null;
  return_30d?: number | null;
  outcome_1d: "win" | "loss" | null;
  outcome_5d: "win" | "loss" | null;
  outcome_15d?: "win" | "loss" | null;
  outcome_30d?: "win" | "loss" | null;
  sl_mode?: "atr" | "ob_anchored" | string | null;
  sl_source?: "ATR" | "OB_0.5ATR" | string | null;
  ob_bot?: number | null;
  ob_top?: number | null;
  ob_status?: string | null;
  ob_quality?: number | null;
  created_at?: string;
}

export interface BacktestObStats {
  ob_matched: number;
  ob_used_count: number;
  in_zone_count: number;
  in_zone_win_15d?: number | null;
  in_zone_stop_hit_rate?: number | null;
}

export interface BacktestTargetStats {
  total_with_plan: number;
  t1_hits: number;
  t2_hits: number;
  stop_hits: number;
  expired: number;
  t1_hit_rate: number;
  t2_hit_rate: number;
  stop_hit_rate: number;
  avg_mfe_pct: number;
  avg_mae_pct: number;
  avg_bars_to_outcome?: number | null;
}

export interface BacktestHorizonSummary {
  count: number;
  wins: number;
  losses: number;
  win_rate: number;
  avg_return: number;
  median_return: number;
  best: number;
  worst: number;
}

export interface SignalHorizonBreakdown {
  count: number;
  win_rate: number;
  avg_return: number;
}

export interface SignalBreakdown {
  count: number;
  win_rate: number;
  avg_return: number;
  horizons?: Record<string, SignalHorizonBreakdown>;
}

export interface BacktestTickerHoldRow {
  ticker: string;
  signals: number;
  bullish: number;
  bearish: number;
  stop_hits: number;
  recovered_after_stop: number;
  best_horizon: string | null;
  best_win_rate: number | null;
  best_avg_return: number | null;
  avg_1d?: number | null;
  avg_3d?: number | null;
  avg_5d?: number | null;
  avg_10d?: number | null;
  avg_15d?: number | null;
  avg_30d?: number | null;
  avg_dip_pct?: number | null;
  avg_dip_bar?: number | null;
  avg_peak_pct?: number | null;
  avg_peak_bar?: number | null;
  avg_recovery_bar?: number | null;
  suggested_sl_pct?: number | null;
  top_reasons?: string[];
}

export interface BacktestStrategyRow {
  strategy: string;
  signals: number;
  bullish: number;
  bearish: number;
  stop_hits: number;
  stop_hit_rate: number;
  recovered_after_stop: number;
  stop_recovery_rate: number;
  avg_dip_pct?: number | null;
  avg_peak_pct?: number | null;
  count_5d: number;
  win_rate_5d: number | null;
  avg_return_5d: number | null;
  count_10d: number;
  win_rate_10d: number | null;
  avg_return_10d: number | null;
  count_15d: number;
  win_rate_15d: number | null;
  avg_return_15d: number | null;
  count_30d: number;
  win_rate_30d: number | null;
  avg_return_30d: number | null;
}

export interface BacktestDateSummary {
  trade_date: string;
  signals: number;
  bullish: number;
  bearish: number;
  count_5d: number;
  wins_5d: number;
  win_rate_5d: number | null;
  avg_return_5d: number | null;
  count_10d: number;
  wins_10d: number;
  win_rate_10d: number | null;
  avg_return_10d: number | null;
  count_15d: number;
  wins_15d: number;
  win_rate_15d: number | null;
  avg_return_15d: number | null;
  count_30d: number;
  wins_30d: number;
  win_rate_30d: number | null;
  avg_return_30d: number | null;
}

// POST /api/simulation/recommender-backtest & GET /api/simulation/recommender-backtest/{run_id}
export interface RecommenderBacktestResult {
  run_id: string;
  universe?: string;
  interval?: "1d" | "2h" | "4h";
  sl_mode?: "atr" | "ob_anchored" | string;
  start_date?: string | null;
  end_date?: string | null;
  interval_days?: number;
  dates_tested?: number;
  total_signals: number;
  wins_5d: number;
  losses_5d: number;
  win_rate_5d: number;
  avg_return_5d: number;
  wins_15d?: number;
  losses_15d?: number;
  win_rate_15d?: number;
  avg_return_15d?: number;
  wins_30d?: number;
  losses_30d?: number;
  win_rate_30d?: number;
  avg_return_30d?: number;
  target_stats?: BacktestTargetStats;
  stop_recovery?: StopRecoveryStats;
  ob_stats?: BacktestObStats;
  horizons?: Record<string, BacktestHorizonSummary>;
  by_signal: Record<string, SignalBreakdown>;
  by_ticker?: BacktestTickerHoldRow[];
  by_strategy?: BacktestStrategyRow[];
  by_date?: BacktestDateSummary[];
  rows?: RecommenderBacktestRow[];
}

export interface ObCompareSide {
  run_id: string;
  sl_mode: string;
  total_signals: number;
  dates_tested: number;
  start_date?: string | null;
  end_date?: string | null;
  target_stats?: BacktestTargetStats;
  stop_recovery?: StopRecoveryStats;
  ob_stats?: BacktestObStats;
  win_rate_5d?: number;
  win_rate_15d?: number;
  win_rate_30d?: number;
  avg_return_5d?: number;
  avg_return_15d?: number;
  avg_return_30d?: number;
}

export interface ObCompareResult {
  universe: string;
  interval: string;
  atr: ObCompareSide;
  ob_anchored: ObCompareSide;
  delta: {
    stop_hit_rate_diff: number;
    recovered_30d_pct_diff: number;
    t1_hit_rate_diff: number;
    avg_return_15d_diff: number;
    avg_return_30d_diff: number;
    ob_used_count: number;
    verdict: string;
  };
}

// GET /api/simulation/recommender-backtest-history → list_recommender_backtest_runs() in backend/db.py
export interface RecommenderBacktestRun {
  run_id: string;
  interval?: "1d" | "2h" | "4h";
  sl_mode?: string;
  trade_date: string;
  start_date?: string | null;
  end_date?: string | null;
  signals: number;
  wins: number;
  losses: number;
  avg_return_5d: number | null; // SQL AVG(): null when no row in the run has a 5d return
  wins_15d?: number | null;
  losses_15d?: number | null;
  avg_return_15d?: number | null;
  wins_30d?: number | null;
  losses_30d?: number | null;
  avg_return_30d?: number | null;
  t1_hits?: number | null;
  t2_hits?: number | null;
  stop_hits?: number | null;
  plan_total?: number | null;
  created_at: string;
}

export const simulationHelp = [
  {
    question: "What is paper trading?",
    answer: "Paper trading is simulated trading \u2014 you open \"virtual\" positions at real market prices without using real money. You can place trades on 4H or 1D (or 2H) timeframes and automatically track what happened +1, +3, +5, +10, +15, and +30 trading days later.\n\nThis lets you validate the recommendation engine (or your own picks) without risking capital before sizing up.",
  },
  {
    question: "How to open a paper trade?",
    answer: "Three ways:\n\n1. From Top Picks (/recommendations) \u2014 inspect 2H/4H/1D bars and click \"Track\" on any recommendation.\n2. From Dashboard Top Picks \u2014 same \"Track\" button on each pick.\n3. Manually from this page \u2014 enter any ticker, preview 2H/4H/1D candles with the Bars button, choose 4H or 1D timeframe, and click Launch.\n\nEntry price = current bar close when you click. The trade stays active for 30 trading days and prices refresh each day.",
  },
  {
    question: "What's a \"historical backtest\"?",
    answer: "Different from paper trading \u2014 this looks BACKWARD, not forward.\n\nThe system replays the recommendation engine over your chosen date range and timeframe (2H, 4H, or 1D). For every entry signal (even 4H or 2H intraday signals), forward returns are measured +1, +3, +5, +10, +15, and +30 trading days later, alongside bar-by-bar Stop-Loss / T1 / T2 hits. Completely FREE (cached DhanHQ/yfinance market data, ₹0 AI cost).",
  },
  {
    question: "Which horizon should I trust?",
    answer: "Look at the win rate across +1d/+3d/+5d/+10d/+15d/+30d columns:\n  \u2022 Consistent >55% across horizons = reliable signal\n  \u2022 Only works at 1d = pure momentum (noisy)\n  \u2022 Strongest at 15d-30d = positional/swing follow-through\n  \u2022 Negative across all = fade the signals (do opposite)\n\nRecent signal dates where 15 or 30 trading days haven't elapsed yet will show \"\u2014\" for those horizons.",
  },
  {
    question: "How do I use this for real decisions?",
    answer: "Workflow:\n  1. Run a historical backtest on 4H and 1D \u2014 compare win rates at +5d/+10d/+15d/+30d\n  2. Inspect 2H/4H/1D bars on top picks before entering\n  3. Open paper trades on 4H/1D setups and track over 5-30 days\n  4. If consistent (>55%), scale into tiny real positions slowly.",
  },
];

export const sourceConfig: Record<string, { label: string; icon: LucideIcon; color: string }> = {
  recommendation: { label: "Recommendations", icon: Sparkles, color: statusColors.caution },
  scanner: { label: "Scanner", icon: Radar, color: statusColors.orange },
  ai_analysis: { label: "AI Analysis", icon: Brain, color: statusColors.purple },
  manual: { label: "Manual", icon: Target, color: statusColors.neutral },
  test: { label: "Test", icon: Target, color: statusColors.info },
};

export function PnLCell({ value }: { value: number | null | undefined }) {
  if (value == null) return <span className="text-muted-foreground text-xs">—</span>;
  const color = value > 0 ? "text-green-600" : value < 0 ? "text-red-600" : "text-muted-foreground";
  return (
    <span className={`font-semibold ${color}`}>
      {value >= 0 ? "+" : ""}{value}%
    </span>
  );
}

export type SortDir = "asc" | "desc";
export interface SortState<K extends string = string> {
  key: K;
  dir: SortDir;
}

export const SIGNAL_RANK: Record<string, number> = {
  "STRONG BUY": 4,
  BUY: 3,
  SELL: 2,
  "STRONG SELL": 1,
};

export const OUTCOME_RANK: Record<string, number> = {
  T2_HIT: 4,
  T1_HIT: 3,
  EXPIRED: 2,
  STOP_HIT: 1,
};

export function toggleSort<K extends string>(
  prev: SortState<K> | null,
  key: K,
  defaultDir: SortDir = "asc"
): SortState<K> | null {
  if (!prev || prev.key !== key) return { key, dir: defaultDir };
  if (prev.dir === defaultDir) return { key, dir: defaultDir === "asc" ? "desc" : "asc" };
  return null;
}

function compareValues(
  a: string | number | null | undefined,
  b: string | number | null | undefined,
  dir: SortDir
): number {
  const aMissing = a === null || a === undefined || a === "" || (typeof a === "number" && Number.isNaN(a));
  const bMissing = b === null || b === undefined || b === "" || (typeof b === "number" && Number.isNaN(b));
  if (aMissing && bMissing) return 0;
  if (aMissing) return 1; // NULLS LAST like DBeaver/PyCharm
  if (bMissing) return -1;
  let cmp = 0;
  if (typeof a === "number" && typeof b === "number") {
    cmp = a - b;
  } else {
    cmp = String(a).localeCompare(String(b), undefined, { numeric: true, sensitivity: "base" });
  }
  return dir === "asc" ? cmp : -cmp;
}

export function sortRows<T, K extends string>(
  rows: T[],
  sort: SortState<K> | null,
  getValue: (row: T, key: K) => string | number | null | undefined
): T[] {
  if (!sort) return rows;
  return [...rows].sort((a, b) => compareValues(getValue(a, sort.key), getValue(b, sort.key), sort.dir));
}

export function SortableHead<K extends string>({
  label,
  sortKey,
  sort,
  onSort,
  align = "left",
  defaultDir = "asc",
  className = "",
}: {
  label: string;
  sortKey: K;
  sort: SortState<K> | null;
  onSort: (key: K, defaultDir: SortDir) => void;
  align?: "left" | "right" | "center";
  defaultDir?: SortDir;
  className?: string;
}) {
  const active = sort?.key === sortKey;
  const dir = active ? sort.dir : null;
  return (
    <TableHead
      aria-sort={active ? (dir === "asc" ? "ascending" : "descending") : "none"}
      className={`select-none ${align === "right" ? "text-right" : align === "center" ? "text-center" : "text-left"} ${className}`}
    >
      <button
        type="button"
        onClick={() => onSort(sortKey, defaultDir)}
        title={`Sort by ${label} (click to cycle asc / desc / clear)`}
        className={`group inline-flex items-center gap-1 rounded px-1.5 py-0.5 -mx-1.5 transition-colors hover:bg-muted/80 hover:text-foreground cursor-pointer ${
          active ? "text-primary font-semibold bg-primary/10" : ""
        } ${align === "right" ? "flex-row-reverse" : ""}`}
      >
        <span>{label}</span>
        {dir === "asc" ? (
          <ArrowUp className="h-3 w-3 shrink-0 text-primary" />
        ) : dir === "desc" ? (
          <ArrowDown className="h-3 w-3 shrink-0 text-primary" />
        ) : (
          <ArrowUpDown className="h-3 w-3 shrink-0 opacity-30 group-hover:opacity-80 transition-opacity" />
        )}
      </button>
    </TableHead>
  );
}

export function PaperTradeRow({
  t,
  selected = false,
  onToggleSelect,
  showAllHorizons,
  closing = false,
  onClose,
  onDelete,
  onInspectChart,
}: {
  t: PaperTrade;
  selected?: boolean;
  onToggleSelect?: (id: number) => void;
  showAllHorizons: boolean;
  closing?: boolean;
  onClose: (id: number) => void;
  onDelete: (id: number) => void;
  onInspectChart: (trade: PaperTrade) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const src = sourceConfig[t.source] || sourceConfig.manual;
  const tf = (t.timeframe || "1d").toUpperCase();
  const sigList = Array.isArray(t.triggered_signals) ? t.triggered_signals : [];
  const tags = inferStrategyTags(sigList);
  const effectiveSignal = t.signal || (t.direction === "SHORT" ? "SELL" : "BUY");
  const hasDetails = sigList.length > 0 || t.notes || t.strategy || t.stop_loss != null;
  const colCount = showAllHorizons ? 15 : 9;

  const qty = Math.max(1, Number(t.quantity || 1));
  const curPx = t.status === "active"
    ? (t.current_price ?? t.entry_price)
    : (t.close_price ?? t.current_price ?? t.entry_price);
  const cap = Number(t.capital_inr || qty * t.entry_price);
  const livePct = t.live_pnl_pct ?? t.closed_pnl_pct ?? t.pnl_5d_pct ?? 0;
  const liveInr = t.live_pnl_inr ?? (curPx - t.entry_price) * qty * (t.direction === "SHORT" ? -1 : 1);
  const isPositive = livePct > 0;
  const isNegative = livePct < 0;

  // Compute progress between SL (0%) -> Target 1 (100%)
  let bracketPct: number | null = null;
  let bracketState: "AT TARGET" | "AT STOP" | "IN RANGE" | null = null;
  if (t.stop_loss != null && t.target_1 != null && t.target_1 !== t.stop_loss) {
    if (t.direction === "SHORT") {
      bracketPct = Math.max(0, Math.min(100, ((t.stop_loss - curPx) / (t.stop_loss - t.target_1)) * 100));
      if (curPx <= t.target_1) bracketState = "AT TARGET";
      else if (curPx >= t.stop_loss) bracketState = "AT STOP";
      else bracketState = "IN RANGE";
    } else {
      bracketPct = Math.max(0, Math.min(100, ((curPx - t.stop_loss) / (t.target_1 - t.stop_loss)) * 100));
      if (curPx >= t.target_1) bracketState = "AT TARGET";
      else if (curPx <= t.stop_loss) bracketState = "AT STOP";
      else bracketState = "IN RANGE";
    }
  }

  return (
    <>
      <TableRow className={`hover:bg-muted/35 transition-colors ${selected ? "bg-primary/5" : ""}`}>
        <TableCell className="w-8 pr-1">
          <div className="flex items-center gap-1">
            {onToggleSelect && (
              <input
                type="checkbox"
                checked={selected}
                onChange={() => onToggleSelect(t.id)}
                aria-label={`Select ${t.ticker}`}
                className="h-3.5 w-3.5 rounded border-border accent-primary cursor-pointer"
              />
            )}
            {hasDetails && (
              <button
                type="button"
                onClick={() => setExpanded(!expanded)}
                aria-label={`Toggle details for ${t.ticker}`}
                aria-expanded={expanded}
                className="text-muted-foreground hover:text-foreground"
              >
                {expanded ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
              </button>
            )}
          </div>
        </TableCell>
        <TableCell className="text-[11px] whitespace-nowrap text-muted-foreground font-mono">
          {t.entry_date}
        </TableCell>
        <TableCell>
          <div className="flex items-center gap-1.5">
            <span className="font-semibold text-xs sm:text-sm">{t.ticker}</span>
            <Badge variant="outline" className="text-[10px] font-mono uppercase px-1 py-0">
              {tf}
            </Badge>
            <CanonicalSignalBadge direction={effectiveSignal} size="xs" />
          </div>
          <div className="text-[11px] text-muted-foreground truncate max-w-[180px] mt-0.5">
            {tags.length > 0 ? tags.slice(0, 2).join(" · ") : (t.strategy || src.label)}
          </div>
        </TableCell>
        <TableCell className="text-right text-xs font-mono tabular-nums whitespace-nowrap">
          <div className="font-medium text-foreground">{qty} sh</div>
          <div className="text-[10px] text-muted-foreground">₹{Math.round(cap).toLocaleString("en-IN")}</div>
        </TableCell>
        <TableCell className="text-right text-xs font-mono tabular-nums whitespace-nowrap">
          <div className="text-muted-foreground">₹{t.entry_price.toLocaleString("en-IN", { maximumFractionDigits: 2 })}</div>
          <div className={`font-semibold ${isPositive ? "text-emerald-600 dark:text-emerald-400" : isNegative ? "text-rose-600 dark:text-rose-400" : "text-foreground"}`}>
            → ₹{curPx.toLocaleString("en-IN", { maximumFractionDigits: 2 })}
          </div>
        </TableCell>
        <TableCell className="text-right whitespace-nowrap tabular-nums">
          {t.split_suspect ? (
            <div className="text-[11px] font-mono text-amber-600 dark:text-amber-400">
              Split adj.
            </div>
          ) : (
            <>
              <div className={`text-xs sm:text-sm font-bold font-mono ${isPositive ? "text-emerald-600 dark:text-emerald-400" : isNegative ? "text-rose-600 dark:text-rose-400" : "text-muted-foreground"}`}>
                {liveInr >= 0 ? "+" : "−"}₹{Math.abs(Math.round(liveInr)).toLocaleString("en-IN")}
              </div>
              <div className={`text-[11px] font-mono ${isPositive ? "text-emerald-600/90 dark:text-emerald-400/90" : isNegative ? "text-rose-600/90 dark:text-rose-400/90" : "text-muted-foreground"}`}>
                {livePct >= 0 ? "+" : ""}{livePct.toFixed(2)}%
              </div>
            </>
          )}
        </TableCell>
        <TableCell className="min-w-[135px]">
          {t.stop_loss != null && t.target_1 != null && bracketPct != null ? (
            <div className="space-y-1">
              <div className="flex items-center justify-between text-[10px] font-mono text-muted-foreground">
                <span className="text-rose-500">SL ₹{t.stop_loss}</span>
                {bracketState && bracketState !== "IN RANGE" ? (
                  <span className={bracketState === "AT TARGET" ? "text-emerald-500 font-semibold" : "text-rose-500 font-semibold"}>
                    {bracketState}
                  </span>
                ) : null}
                <span className="text-emerald-500">T1 ₹{t.target_1}</span>
              </div>
              <div className="h-1.5 w-full rounded-full bg-muted overflow-hidden">
                <div
                  className={`h-full rounded-full transition-all ${
                    bracketPct >= 75 ? "bg-emerald-500" : bracketPct <= 25 ? "bg-rose-500" : "bg-sky-500"
                  }`}
                  style={{ width: `${bracketPct}%` }}
                />
              </div>
            </div>
          ) : (
            <span className="text-[11px] text-muted-foreground font-mono">No bracket</span>
          )}
        </TableCell>
        {showAllHorizons && (
          <>
            <TableCell className="text-right text-xs tabular-nums"><PnLCell value={t.pnl_1d_pct} /></TableCell>
            <TableCell className="text-right text-xs tabular-nums"><PnLCell value={t.pnl_3d_pct} /></TableCell>
            <TableCell className="text-right text-xs tabular-nums"><PnLCell value={t.pnl_5d_pct} /></TableCell>
            <TableCell className="text-right text-xs tabular-nums"><PnLCell value={t.pnl_10d_pct} /></TableCell>
            <TableCell className="text-right text-xs tabular-nums"><PnLCell value={t.pnl_15d_pct} /></TableCell>
            <TableCell className="text-right text-xs tabular-nums"><PnLCell value={t.pnl_30d_pct} /></TableCell>
          </>
        )}
        <TableCell>
          <Badge
            variant="outline"
            className={`text-[10px] uppercase font-mono ${
              t.status === "active"
                ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                : t.status === "target_hit"
                  ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                  : t.status === "stop_hit"
                    ? "border-rose-500/40 bg-rose-500/10 text-rose-700 dark:text-rose-300"
                    : t.status === "quarantined"
                      ? "border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300"
                      : t.status === "manually_closed" || t.status === "time_exit"
                        ? "border-sky-500/35 bg-sky-500/10 text-sky-700 dark:text-sky-300"
                        : "text-muted-foreground"
            }`}
          >
            {t.status === "manually_closed"
              ? "closed"
              : t.status === "target_hit"
                ? "target hit"
                : t.status === "stop_hit"
                  ? "stop hit"
                  : t.status === "time_exit"
                    ? "time exit"
                    : t.status === "quarantined"
                      ? "split adj"
                      : t.status}
          </Badge>
        </TableCell>
        <TableCell>
          <div className="flex gap-1 justify-end items-center">
            <Button
              type="button"
              size="sm"
              variant="ghost"
              className="h-7 w-7 p-0"
              onClick={() => onInspectChart(t)}
              title="Inspect candlestick chart + SL/T1 lines"
            >
              <CandlestickChart className="h-3.5 w-3.5" />
            </Button>
            {t.status === "active" && (
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={closing}
                className="h-7 px-2 text-[11px] font-mono hover:border-amber-500/50 hover:text-amber-600"
                onClick={() => onClose(t.id)}
                title="Close paper trade at current market price"
              >
                {closing ? "Closing…" : "Exit"}
              </Button>
            )}
            {confirmDelete ? (
              <Button
                type="button"
                size="sm"
                variant="destructive"
                className="h-7 px-2 text-[11px]"
                onClick={() => {
                  setConfirmDelete(false);
                  onDelete(t.id);
                }}
                onMouseLeave={() => setConfirmDelete(false)}
              >
                Confirm?
              </Button>
            ) : (
              <Button
                type="button"
                size="sm"
                variant="ghost"
                className="h-7 w-7 p-0 text-muted-foreground hover:text-rose-500"
                onClick={() => setConfirmDelete(true)}
                title="Delete trade"
              >
                <Trash2 className="h-3.5 w-3.5" />
              </Button>
            )}
          </div>
        </TableCell>
      </TableRow>

      {expanded && hasDetails && (
        <TableRow className="bg-muted/30">
          <TableCell colSpan={colCount} className="py-3">
            <div className="space-y-2 text-sm pl-6">
              {(t.strategy || t.stop_loss != null) && (
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                  {t.strategy && (
                    <span>
                      <span className="text-muted-foreground">Strategy: </span>
                      <span className="font-medium">{t.strategy}</span>
                    </span>
                  )}
                  {t.score != null && (
                    <span className="text-muted-foreground">
                      Score: <span className="font-mono font-medium text-foreground">{t.score >= 0 ? "+" : ""}{t.score}</span>
                    </span>
                  )}
                  {t.confidence && (
                    <Badge variant="outline" className="text-xs">{t.confidence}</Badge>
                  )}
                  {t.success_probability != null && (
                    <span className="text-muted-foreground">Est. success: <span className="font-semibold text-foreground">{t.success_probability}%</span></span>
                  )}
                  {t.stop_loss != null && (
                    <span className="text-xs font-mono text-rose-500">SL: ₹{t.stop_loss}</span>
                  )}
                  {t.target_1 != null && (
                    <span className="text-xs font-mono text-emerald-500">T1: ₹{t.target_1}</span>
                  )}
                  {t.target_2 != null && (
                    <span className="text-xs font-mono text-emerald-500">T2: ₹{t.target_2}</span>
                  )}
                </div>
              )}
              {Array.isArray(t.triggered_signals) && t.triggered_signals.length > 0 && (
                <div>
                  <p className="text-xs font-medium text-muted-foreground mb-1">Why this trade was picked:</p>
                  <div className="space-y-1">
                    {t.triggered_signals.map((s, i) => (
                      <div
                        key={i}
                        className={`flex items-center justify-between p-2 rounded text-xs ${
                          directionBg(s.direction)
                        }`}
                      >
                        <div className="flex items-center gap-2">
                          <Badge variant="outline" className="text-[10px]">{s.direction}</Badge>
                          <span className="font-medium">{s.type}</span>
                          {s.value && <span className="text-muted-foreground">({s.value})</span>}
                        </div>
                        <span className="font-mono text-[10px]">
                          {s.weight >= 0 ? "+" : ""}{s.weight} pts
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              )}
              {t.notes && (
                <div>
                  <span className="text-muted-foreground">Notes: </span>
                  <span>{t.notes}</span>
                </div>
              )}
            </div>
          </TableCell>
        </TableRow>
      )}
    </>
  );
}

export function isoDaysAgo(days: number): string {
  return getISTDateInputValue(new Date(Date.now() - days * 86400_000));
}

export function isoToday(): string {
  return getISTDateInputValue();
}

export type SimTab = "paper" | "backtest" | "forward";

