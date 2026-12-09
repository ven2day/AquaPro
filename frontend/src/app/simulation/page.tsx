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
  StrategyPerformancePanel,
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
  Activity,
  ShieldCheck,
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
interface TriggeredSignal {
  type: string;
  direction: string; // "BULLISH" | "BEARISH" | "FADE" | "NEUTRAL"
  value?: string;
  weight: number;
}

// A paper_trades row from list_paper_trades() in backend/db.py
interface PaperTrade {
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
  status: "active" | "expired" | "manually_closed";
  notes: string | null;
  regime_at_entry: string | null;
  updated_at: string;
}

// GET /api/simulation/paper-trades
interface PaperTradesResponse {
  trades: PaperTrade[];
  count: number;
}

// compute_stats() inside paper_trading_stats()
interface HorizonStats {
  count: number;
  win_rate: number;
  avg_return: number;
  best: number;
  worst: number;
}

type Horizon = "1d" | "3d" | "5d" | "10d" | "15d" | "30d";

// GET /api/simulation/paper-trades/stats → paper_trading_stats()
type PaperTradingStats = {
  total_trades: number;
  active: number;
  expired: number;
} & Record<`horizon_${Horizon}`, HorizonStats>;

// POST /api/simulation/paper-trades/refresh → refresh_paper_trade_prices()
interface RefreshPaperTradesResponse {
  ok: true;
  updated: number;
  total_active: number;
  shadow: unknown;
}

// PUT /api/simulation/paper-trades/{id}/close → close_paper_trade()
type ClosePaperTradeResponse =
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
type RecommenderSignal = "STRONG BUY" | "BUY" | "SELL" | "STRONG SELL";

// A recommender_backtests row from get_recommender_backtest() / run_recommender_backtest()
interface RecommenderBacktestRow {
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

interface BacktestObStats {
  ob_matched: number;
  ob_used_count: number;
  in_zone_count: number;
  in_zone_win_15d?: number | null;
  in_zone_stop_hit_rate?: number | null;
}

interface BacktestTargetStats {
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

interface BacktestHorizonSummary {
  count: number;
  wins: number;
  losses: number;
  win_rate: number;
  avg_return: number;
  median_return: number;
  best: number;
  worst: number;
}

interface SignalHorizonBreakdown {
  count: number;
  win_rate: number;
  avg_return: number;
}

interface SignalBreakdown {
  count: number;
  win_rate: number;
  avg_return: number;
  horizons?: Record<string, SignalHorizonBreakdown>;
}

interface BacktestTickerHoldRow {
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

interface BacktestStrategyRow {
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

interface BacktestDateSummary {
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
interface RecommenderBacktestResult {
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

interface ObCompareSide {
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

interface ObCompareResult {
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
interface RecommenderBacktestRun {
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

const simulationHelp = [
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

const sourceConfig: Record<string, { label: string; icon: LucideIcon; color: string }> = {
  recommendation: { label: "Recommendations", icon: Sparkles, color: statusColors.caution },
  scanner: { label: "Scanner", icon: Radar, color: statusColors.orange },
  ai_analysis: { label: "AI Analysis", icon: Brain, color: statusColors.purple },
  manual: { label: "Manual", icon: Target, color: statusColors.neutral },
  test: { label: "Test", icon: Target, color: statusColors.info },
};

function PnLCell({ value }: { value: number | null | undefined }) {
  if (value == null) return <span className="text-muted-foreground text-xs">—</span>;
  const color = value > 0 ? "text-green-600" : value < 0 ? "text-red-600" : "text-muted-foreground";
  return (
    <span className={`font-semibold ${color}`}>
      {value >= 0 ? "+" : ""}{value}%
    </span>
  );
}

type SortDir = "asc" | "desc";
interface SortState<K extends string = string> {
  key: K;
  dir: SortDir;
}

const SIGNAL_RANK: Record<string, number> = {
  "STRONG BUY": 4,
  BUY: 3,
  SELL: 2,
  "STRONG SELL": 1,
};

const OUTCOME_RANK: Record<string, number> = {
  T2_HIT: 4,
  T1_HIT: 3,
  EXPIRED: 2,
  STOP_HIT: 1,
};

function toggleSort<K extends string>(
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

function sortRows<T, K extends string>(
  rows: T[],
  sort: SortState<K> | null,
  getValue: (row: T, key: K) => string | number | null | undefined
): T[] {
  if (!sort) return rows;
  return [...rows].sort((a, b) => compareValues(getValue(a, sort.key), getValue(b, sort.key), sort.dir));
}

function SortableHead<K extends string>({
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

function PaperTradeRow({
  t,
  showAllHorizons,
  onClose,
  onDelete,
  onInspectChart,
}: {
  t: PaperTrade;
  showAllHorizons: boolean;
  onClose: (id: number) => void;
  onDelete: (id: number) => void;
  onInspectChart: (trade: PaperTrade) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const src = sourceConfig[t.source] || sourceConfig.manual;
  const tf = (t.timeframe || "1d").toUpperCase();
  const sigList = Array.isArray(t.triggered_signals) ? t.triggered_signals : [];
  const tags = inferStrategyTags(sigList);
  const effectiveSignal = t.signal || (t.direction === "SHORT" ? "SELL" : "BUY");
  const hasDetails = sigList.length > 0 || t.notes || t.strategy || t.stop_loss != null;
  const colCount = showAllHorizons ? 14 : 11;

  return (
    <>
      <TableRow className="hover:bg-muted/30">
        <TableCell>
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
        </TableCell>
        <TableCell className="text-xs whitespace-nowrap text-muted-foreground">{t.entry_date}</TableCell>
        <TableCell>
          <div className="flex items-center gap-1.5">
            <span className="font-semibold text-sm">{t.ticker}</span>
            <Badge variant="outline" className="text-[10px] font-mono uppercase px-1.5 py-0">
              {tf}
            </Badge>
          </div>
        </TableCell>
        <TableCell>
          <CanonicalSignalBadge direction={effectiveSignal} size="xs" />
        </TableCell>
        <TableCell>
          {tags.length > 0 ? (
            <StrategyTagPills tags={tags} max={3} />
          ) : (
            <span className="text-xs text-muted-foreground">{src.label}</span>
          )}
        </TableCell>
        <TableCell className="text-right text-sm font-mono tabular-nums">₹{t.entry_price}</TableCell>
        {showAllHorizons && (
          <>
            <TableCell className="text-right text-sm tabular-nums"><PnLCell value={t.pnl_1d_pct} /></TableCell>
            <TableCell className="text-right text-sm tabular-nums"><PnLCell value={t.pnl_3d_pct} /></TableCell>
          </>
        )}
        <TableCell className="text-right text-sm tabular-nums"><PnLCell value={t.pnl_5d_pct} /></TableCell>
        {showAllHorizons && (
          <TableCell className="text-right text-sm tabular-nums"><PnLCell value={t.pnl_10d_pct} /></TableCell>
        )}
        <TableCell className="text-right text-sm tabular-nums"><PnLCell value={t.pnl_15d_pct} /></TableCell>
        <TableCell className="text-right text-sm tabular-nums"><PnLCell value={t.pnl_30d_pct} /></TableCell>
        <TableCell>
          <Badge variant="outline" className="text-[10px] uppercase">
            {t.status === "manually_closed" ? "closed" : t.status}
          </Badge>
        </TableCell>
        <TableCell>
          <div className="flex gap-1 justify-end">
            <Button
              size="sm"
              variant="ghost"
              className="h-6 w-6 p-0"
              onClick={() => onInspectChart(t)}
              title="View 2H / 4H / 1D bars"
            >
              <CandlestickChart className="h-3.5 w-3.5" />
            </Button>
            {t.status === "active" && (
              <Button size="sm" variant="ghost" className="h-6 w-6 p-0" onClick={() => onClose(t.id)} title="Close trade">
                <X className="h-3.5 w-3.5" />
              </Button>
            )}
            <Button size="sm" variant="ghost" className="h-6 w-6 p-0 text-red-600" onClick={() => onDelete(t.id)} title="Delete">
              <Trash2 className="h-3.5 w-3.5" />
            </Button>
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

function isoDaysAgo(days: number): string {
  return getISTDateInputValue(new Date(Date.now() - days * 86400_000));
}

function isoToday(): string {
  return getISTDateInputValue();
}

type SimTab = "paper" | "backtest" | "forward" | "strategies";

function normalizeSimTab(raw: string | null): SimTab {
  if (raw === "backtest" || raw === "historical") return "backtest";
  if (raw === "forward") return "forward";
  if (raw === "strategies" || raw === "performance") return "strategies";
  return "paper";
}

export default function SimulationPage() {
  return (
    <Suspense fallback={<div className="p-6"><p className="text-muted-foreground">Loading...</p></div>}>
      <SimulationPageInner />
    </Suspense>
  );
}

function SimulationPageInner() {
  const searchParams = useSearchParams();
  const urlTab = searchParams.get("tab");
  const [manualTab, setManualTab] = useState<SimTab | null>(urlTab ? normalizeSimTab(urlTab) : null);
  const [trackedUrlTab, setTrackedUrlTab] = useState(urlTab);
  if (urlTab !== trackedUrlTab) {
    setTrackedUrlTab(urlTab);
    setManualTab(urlTab ? normalizeSimTab(urlTab) : null);
  }
  const tab: SimTab = manualTab ?? normalizeSimTab(urlTab);

  const [trades, setTrades] = useState<PaperTrade[]>([]);
  const [stats, setStats] = useState<PaperTradingStats | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);

  // Quick manual paper-trade launcher
  const [quickTicker, setQuickTicker] = useState("");
  const [quickSignal, setQuickSignal] = useState("BUY");
  const [quickTimeframe, setQuickTimeframe] = useState<"4h" | "1d" | "2h">("4h");
  const [quickNotes, setQuickNotes] = useState("");
  const [launchingQuick, setLaunchingQuick] = useState(false);

  // Embedded 2H/4H/1D bar chart inspection modal
  const [chartModal, setChartModal] = useState<{
    symbol: string;
    interval: string;
    subtitle?: string;
    tradePlan?: {
      entry?: number | null;
      stopLoss?: number | null;
      target1?: number | null;
      target2?: number | null;
    };
  } | null>(null);

  // Shared global stock universe (NIFTY 100 + My CSV by default)
  const workflow = useRecommendationWorkflowStore();
  const activeUniverse = workflow.universe || "nifty100_plus_csv";
  const setActiveUniverse = workflow.setUniverse;
  const strategyUniverse = activeUniverse;
  const bt_universe = activeUniverse;
  const [strategyResults, setStrategyResults] = useState<PerformanceAllResponse | null>(null);

  // Progressive disclosure toggles to keep default Simulation view uncluttered
  const [showAiAdvisor, setShowAiAdvisor] = useState(false);
  const [showAllPaperHorizons, setShowAllPaperHorizons] = useState(false);
  const [showCustomBtDates, setShowCustomBtDates] = useState(false);
  const [showAdvancedBtTables, setShowAdvancedBtTables] = useState(false);

  // Historical backtest state (defaults to 1-year window)
  const [bt_timeframe, setBtTimeframe] = useState<"1d" | "2h" | "4h">("1d");
  const [bt_slMode, setBtSlMode] = useState<"atr" | "ob_anchored">("atr");
  const [bt_start, setBtStart] = useState(() => isoDaysAgo(365));
  const [bt_end, setBtEnd] = useState(() => isoToday());
  const [bt_interval, setBtInterval] = useState(5);
  const [bt_running, setBtRunning] = useState(false);
  const [bt_result, setBtResult] = useState<RecommenderBacktestResult | null>(null);
  const [obCompareLoading, setObCompareLoading] = useState(false);
  const [obCompareResult, setObCompareResult] = useState<ObCompareResult | null>(null);
  const [bt_history, setBtHistory] = useState<RecommenderBacktestRun[]>([]);
  const [bt_selectedDate, setBtSelectedDate] = useState<string>("ALL");
  const [bt_signalFilter, setBtSignalFilter] = useState<string>("ALL");
  const [bt_tickerSearch, setBtTickerSearch] = useState<string>("");
  const [bt_showAllRows, setBtShowAllRows] = useState(false);

  // PyCharm / DBeaver-style column sorting states for all data tables
  const [paperSort, setPaperSort] = useState<SortState<string> | null>(null);
  const [strategyStatsSort, setStrategyStatsSort] = useState<SortState<string> | null>(null);
  const [btSignalTypeSort, setBtSignalTypeSort] = useState<SortState<string> | null>(null);
  const [btTickerSort, setBtTickerSort] = useState<SortState<string> | null>(null);
  const [btStrategySort, setBtStrategySort] = useState<SortState<string> | null>(null);
  const [btDateSort, setBtDateSort] = useState<SortState<string> | null>(null);
  const [btRowsSort, setBtRowsSort] = useState<SortState<string> | null>(null);
  const [btHistorySort, setBtHistorySort] = useState<SortState<string> | null>(null);

  // Cross-engine quant decision summary
  const [decisionSummary, setDecisionSummary] = useState<SimulationDecisionSummary | null>(null);

  const loadDecisionSummary = useCallback(async (universeOverride?: string, runIdOverride?: string | null) => {
    try {
      const data = (await getSimulationDecisionSummary({
        universe: universeOverride ?? bt_universe,
        backtest_run_id: runIdOverride ?? bt_result?.run_id ?? null,
      })) as SimulationDecisionSummary;
      setDecisionSummary(data);
    } catch {}
  }, [bt_universe, bt_result?.run_id]);

  const loadPaperData = async () => {
    setLoading(true);
    try {
      const [tradesRes, statsRes] = (await Promise.all([
        listPaperTrades(),
        getPaperTradingStats(),
      ])) as [PaperTradesResponse, PaperTradingStats];
      setTrades(tradesRes.trades || []);
      setStats(statsRes);
    } catch {
      toast.error("Failed to load paper trades");
    } finally {
      setLoading(false);
    }
  };

  const loadBacktestHistory = async () => {
    try {
      const data = (await listRecommenderBacktests()) as RecommenderBacktestRun[];
      setBtHistory(Array.isArray(data) ? data : []);
    } catch {}
  };

  useEffect(() => {
    void loadPaperData();
    void loadBacktestHistory();
    void loadDecisionSummary();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleRefresh = async () => {
    setRefreshing(true);
    try {
      const r = (await refreshPaperTrades()) as RefreshPaperTradesResponse;
      toast.success(`Refreshed ${r.updated} trades`);
      await loadPaperData();
      void loadDecisionSummary();
    } catch (e) {
      toast.error(errorMessage(e, "Refresh failed"));
    } finally {
      setRefreshing(false);
    }
  };

  const handleQuickLaunchPaper = async () => {
    const ticker = quickTicker.trim().toUpperCase();
    if (!ticker) {
      toast.error("Enter an NSE/BSE ticker symbol first");
      return;
    }
    const todayIst = getISTDateInputValue();
    const duplicate = trades.find(
      (tr) =>
        tr.ticker === ticker &&
        (tr.timeframe || "1d").toLowerCase() === quickTimeframe &&
        tr.entry_date === todayIst &&
        tr.status === "active",
    );
    if (
      duplicate &&
      !confirm(
        `You already have an active ${quickTimeframe.toUpperCase()} paper trade for ${ticker} opened today (${todayIst}). Open another one?`,
      )
    ) {
      return;
    }
    setLaunchingQuick(true);
    try {
      const res = (await openPaperTrade({
        ticker,
        source: "manual",
        strategy: `Manual Launch (${quickTimeframe.toUpperCase()} · ${quickSignal})`,
        signal: quickSignal,
        timeframe: quickTimeframe,
        notes: quickNotes.trim() || undefined,
      })) as { ok?: boolean; error?: string; entry_price?: number; timeframe?: string };
      if (res.ok === false) {
        toast.error(res.error || `Failed to open ${ticker}`);
      } else {
        const tfLabel = (res.timeframe || quickTimeframe).toUpperCase();
        toast.success(`Opened ${ticker} (${tfLabel} · ${quickSignal}) @ ₹${res.entry_price}`);
        setQuickTicker("");
        setQuickNotes("");
        await loadPaperData();
        void loadDecisionSummary();
      }
    } catch (e) {
      toast.error(errorMessage(e, "Failed to open paper trade"));
    } finally {
      setLaunchingQuick(false);
    }
  };

  const handleDelete = async (id: number) => {
    if (!confirm("Delete this paper trade?")) return;
    await deletePaperTrade(id);
    toast.success("Deleted");
    await loadPaperData();
    void loadDecisionSummary();
  };

  const handleClose = async (id: number) => {
    try {
      const result = (await closePaperTrade(id)) as ClosePaperTradeResponse;
      if (result.ok) {
        const pnl = result.pnl_pct;
        toast.success(
          `Closed ${result.ticker} at ₹${result.close_price} — ${pnl >= 0 ? "+" : ""}${pnl}% P&L`
        );
      } else {
        toast.success("Trade closed");
      }
    } catch {
      toast.success("Trade closed");
    }
    await loadPaperData();
    void loadDecisionSummary();
  };

  const applyRangePreset = (preset: "3M" | "6M" | "1Y" | "YTD") => {
    const today = isoToday();
    setBtEnd(today);
    if (preset === "3M") setBtStart(isoDaysAgo(90));
    else if (preset === "6M") setBtStart(isoDaysAgo(180));
    else if (preset === "1Y") setBtStart(isoDaysAgo(365));
    else setBtStart(`${today.slice(0, 4)}-01-01`);
  };

  const handleTimeframeChange = (tf: "1d" | "2h" | "4h") => {
    setBtTimeframe(tf);
    if (tf !== "1d") {
      if (bt_interval > 3) setBtInterval(1);
      if (bt_start < isoDaysAgo(200)) setBtStart(isoDaysAgo(90));
    } else if (bt_interval < 3) {
      setBtInterval(5);
    }
  };

  const handleRunBacktest = async () => {
    if (bt_start && bt_end && bt_end < bt_start) {
      toast.error("End date must be on or after start date");
      return;
    }
    setBtRunning(true);
    setBtResult(null);
    setBtSelectedDate("ALL");
    setBtSignalFilter("ALL");
    setBtTickerSearch("");
    setBtShowAllRows(false);
    try {
      const result = (await runRecommenderBacktest({
        universe: bt_universe,
        start_date: bt_start || undefined,
        end_date: bt_end || undefined,
        interval_days: bt_interval,
        interval: bt_timeframe,
        sl_mode: bt_slMode,
      })) as RecommenderBacktestResult;
      setBtResult(result);
      const isIntraday = (result.interval || bt_timeframe) !== "1d";
      const wr15 = result.win_rate_15d ?? result.horizons?.["15d"]?.win_rate ?? 0;
      const wr30 = result.win_rate_30d ?? result.horizons?.["30d"]?.win_rate ?? 0;
      const t1Rate = result.target_stats?.t1_hit_rate;
      const slLabel = bt_slMode === "ob_anchored" ? "OB 0.5×ATR SL" : "ATR SL";
      toast.success(
        `Backtest (${(result.interval || bt_timeframe).toUpperCase()} · ${slLabel}) complete: ${result.total_signals} signals (+15d: ${wr15}%, +30d: ${wr30}%${t1Rate != null ? `, T1 hit: ${t1Rate}%` : ""})`
      );
      void loadBacktestHistory();
      void loadDecisionSummary(bt_universe, result.run_id);
    } catch (e) {
      toast.error(errorMessage(e, "Backtest failed"));
    } finally {
      setBtRunning(false);
    }
  };

  const handleCompareObVsAtr = async () => {
    if (bt_start && bt_end && bt_end < bt_start) {
      toast.error("End date must be on or after start date");
      return;
    }
    setObCompareLoading(true);
    setObCompareResult(null);
    try {
      const cmp = (await compareObVsAtrBacktest({
        universe: bt_universe,
        start_date: bt_start || undefined,
        end_date: bt_end || undefined,
        interval_days: bt_interval,
        interval: bt_timeframe,
      })) as ObCompareResult;
      setObCompareResult(cmp);
      if (cmp?.ob_anchored?.run_id) {
        const loaded = (await getRecommenderBacktestResult(cmp.ob_anchored.run_id)) as RecommenderBacktestResult;
        setBtResult(loaded);
        setBtSlMode("ob_anchored");
        void loadDecisionSummary(bt_universe, cmp.ob_anchored.run_id);
      }
      toast.success(cmp?.delta?.verdict || "ATR vs OB-Anchored SL comparison complete");
      void loadBacktestHistory();
    } catch (e) {
      toast.error(errorMessage(e, "ATR vs OB comparison failed"));
    } finally {
      setObCompareLoading(false);
    }
  };

  const handleLoadHistoricalRun = async (runId: string) => {
    try {
      const data = (await getRecommenderBacktestResult(runId)) as RecommenderBacktestResult;
      setBtSelectedDate("ALL");
      setBtSignalFilter("ALL");
      setBtTickerSearch("");
      setBtShowAllRows(false);
      if (data.interval) setBtTimeframe(data.interval);
      setBtResult(data);
      void loadDecisionSummary(bt_universe, runId);
    } catch {
      toast.error("Failed to load backtest");
    }
  };

  const handleExportCsv = (rowsToExport: RecommenderBacktestRow[]) => {
    if (!rowsToExport.length) return;
    const headers = [
      "trade_date",
      "interval",
      "ticker",
      "signal",
      "score",
      "confidence",
      "entry_price",
      "stop_loss",
      "sl_source",
      "ob_bot",
      "ob_top",
      "ob_status",
      "ob_quality",
      "target_1",
      "target_2",
      "trade_outcome",
      "bars_to_outcome",
      "max_favorable_pct",
      "max_adverse_pct",
      "trough_pct",
      "trough_bar",
      "recovery_bar",
      "peak_pct",
      "peak_bar",
      "return_1d",
      "return_3d",
      "return_5d",
      "return_10d",
      "return_15d",
      "return_30d",
      "triggered_signals",
    ];
    const lines = [
      headers.join(","),
      ...rowsToExport.map((r) =>
        [
          r.trade_date,
          r.interval || bt_result?.interval || "1d",
          r.ticker,
          r.signal,
          r.score,
          r.confidence,
          r.entry_price,
          r.stop_loss ?? "",
          r.sl_source ?? "",
          r.ob_bot ?? "",
          r.ob_top ?? "",
          r.ob_status ?? "",
          r.ob_quality ?? "",
          r.target_1 ?? "",
          r.target_2 ?? "",
          r.trade_outcome ?? "",
          r.bars_to_outcome ?? "",
          r.max_favorable_pct ?? "",
          r.max_adverse_pct ?? "",
          r.trough_pct ?? "",
          r.trough_bar ?? "",
          r.recovery_bar ?? "",
          r.peak_pct ?? "",
          r.peak_bar ?? "",
          r.return_1d ?? "",
          r.return_3d ?? "",
          r.return_5d ?? "",
          r.return_10d ?? "",
          r.return_15d ?? "",
          r.return_30d ?? "",
          `"${(r.triggered_signals || []).map((s) => s.type).join(" | ").replace(/"/g, '""')}"`,
        ].join(",")
      ),
    ];
    const blob = new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `aquapro-backtest-${bt_result?.run_id || "signals"}-${bt_selectedDate}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleExportByDateCsv = (dateRowsToExport: BacktestDateSummary[]) => {
    if (!dateRowsToExport.length) return;
    const headers = [
      "trade_date",
      "signals",
      "bullish",
      "bearish",
      "count_5d",
      "win_rate_5d",
      "avg_return_5d",
      "count_10d",
      "win_rate_10d",
      "avg_return_10d",
      "count_15d",
      "win_rate_15d",
      "avg_return_15d",
      "count_30d",
      "win_rate_30d",
      "avg_return_30d",
    ];
    const lines = [
      headers.join(","),
      ...dateRowsToExport.map((d) =>
        [
          d.trade_date,
          d.signals,
          d.bullish,
          d.bearish,
          d.count_5d,
          d.win_rate_5d ?? "",
          d.avg_return_5d ?? "",
          d.count_10d,
          d.win_rate_10d ?? "",
          d.avg_return_10d ?? "",
          d.count_15d,
          d.win_rate_15d ?? "",
          d.avg_return_15d ?? "",
          d.count_30d,
          d.win_rate_30d ?? "",
          d.avg_return_30d ?? "",
        ].join(",")
      ),
    ];
    const blob = new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `aquapro-backtest-${bt_result?.run_id || "dates"}-by-date-${bt_selectedDate}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const fwdOverall = decisionSummary?.forward?.overall;
  const fwdTotalPnl = (fwdOverall?.realized_pnl_inr ?? 0) + (fwdOverall?.unrealized_pnl_inr ?? 0);
  const bestHz = decisionSummary?.best_horizon;
  const p5 = stats?.horizon_5d ?? decisionSummary?.paper?.horizon_5d;
  const p15 = stats?.horizon_15d;
  const p30 = stats?.horizon_30d;

  return (
    <div className="p-3 sm:p-5 space-y-4 max-w-[1440px] mx-auto">
      {/* Clean Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
        <div>
          <div className="flex items-center gap-2 flex-wrap">
            <h1 className="text-xl sm:text-2xl font-bold tracking-tight flex items-center gap-2">
              <FlaskConical className="h-5 w-5 text-primary" />
              Simulation &amp; Backtest
            </h1>
            <Badge variant="outline" className="text-[11px] border-emerald-500/40 text-emerald-600 dark:text-emerald-400">
              ₹0 Core Simulation · Paper Only
            </Badge>
          </div>
          <p className="text-xs sm:text-sm text-muted-foreground mt-0.5">
            Test signals safely before risking capital: track virtual Paper Trades, run hands-free Live Auto-Paper, or replay 1 year of historical bars on NIFTY 100 + your CSV list.
          </p>
        </div>

        <Button
          type="button"
          size="sm"
          variant={showAiAdvisor ? "secondary" : "outline"}
          className="h-8 text-xs gap-1.5 self-start sm:self-auto"
          onClick={() => setShowAiAdvisor((v) => !v)}
        >
          <Brain className="h-3.5 w-3.5 text-primary" />
          {showAiAdvisor ? "Hide AI Quant Advisor" : "AI Quant Advisor"}
        </Button>
      </div>

      {/* Unified Active List Bar (synced globally across Live Signals, Strategies & Simulation) */}
      <GlobalUniverseBar
        universe={activeUniverse}
        onUniverseChange={(slug) => {
          setActiveUniverse(slug);
          void loadDecisionSummary(slug);
        }}
        onRefresh={handleRefresh}
        loading={refreshing}
      />

      {/* 4 Plain-English Mode Selector Tiles */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        <button
          type="button"
          onClick={() => setManualTab("paper")}
          className={`text-left rounded-xl border p-3.5 transition-colors ${
            tab === "paper" ? "border-primary bg-primary/[0.05] shadow-xs" : "border-border bg-card hover:border-primary/40"
          }`}
        >
          <div className="flex items-center justify-between text-xs font-semibold text-foreground">
            <span>1. My Paper Trades</span>
            <Activity className="h-4 w-4 text-primary" />
          </div>
          <div className="mt-1 flex items-baseline justify-between gap-2">
            <span className="text-xl font-bold tabular-nums">
              {stats?.active ?? 0}{" "}
              <span className="text-xs font-normal text-muted-foreground">open</span>
            </span>
            <span className={`text-xs font-semibold tabular-nums ${(p5?.win_rate ?? 0) >= 55 ? "text-emerald-500" : "text-muted-foreground"}`}>
              {p5?.count ? `${p5.win_rate}% 5d win` : `${trades.length} total`}
            </span>
          </div>
          <p className="text-[11px] text-muted-foreground mt-0.5">
            Virtual trades you opened manually or from Live Signals
          </p>
        </button>

        <button
          type="button"
          onClick={() => setManualTab("forward")}
          className={`text-left rounded-xl border p-3.5 transition-colors ${
            tab === "forward" ? "border-primary bg-primary/[0.05] shadow-xs" : "border-border bg-card hover:border-primary/40"
          }`}
        >
          <div className="flex items-center justify-between text-xs font-semibold text-foreground">
            <span>2. Live Auto-Paper</span>
            <ShieldCheck className="h-4 w-4 text-emerald-500" />
          </div>
          <div className="mt-1 flex items-baseline justify-between gap-2">
            <span className={`text-xl font-bold tabular-nums ${fwdTotalPnl >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
              {fwdTotalPnl >= 0 ? "+" : ""}₹{Math.round(fwdTotalPnl).toLocaleString("en-IN")}
            </span>
            <Badge variant="outline" className="text-[10px]">
              {decisionSummary?.forward?.enabled ? "AUTO ON" : "PAUSED"}
            </Badge>
          </div>
          <p className="text-[11px] text-muted-foreground mt-0.5">
            Hands-free live paper trades with SL &amp; Target exits
          </p>
        </button>

        <button
          type="button"
          onClick={() => setManualTab("backtest")}
          className={`text-left rounded-xl border p-3.5 transition-colors ${
            tab === "backtest" ? "border-primary bg-primary/[0.05] shadow-xs" : "border-border bg-card hover:border-primary/40"
          }`}
        >
          <div className="flex items-center justify-between text-xs font-semibold text-foreground">
            <span>3. Historical Backtest</span>
            <BarChart3 className="h-4 w-4 text-emerald-500" />
          </div>
          <div className="mt-1 flex items-baseline justify-between gap-2">
            <span className={`text-xl font-bold tabular-nums ${(bestHz?.win_rate ?? 0) >= 55 ? "text-emerald-500" : ""}`}>
              {bestHz ? `${bestHz.win_rate}%` : "Run Test"}
            </span>
            <span className="text-xs text-muted-foreground">
              {bestHz ? `Best @ +${bestHz.horizon}` : "3M / 6M / 1Y"}
            </span>
          </div>
          <p className="text-[11px] text-muted-foreground mt-0.5">
            Replay unified signals on past 1D, 4H, or 2H candles
          </p>
        </button>

        <button
          type="button"
          onClick={() => setManualTab("strategies")}
          className={`text-left rounded-xl border p-3.5 transition-colors ${
            tab === "strategies" ? "border-primary bg-primary/[0.05] shadow-xs" : "border-border bg-card hover:border-primary/40"
          }`}
        >
          <div className="flex items-center justify-between text-xs font-semibold text-foreground">
            <span>4. Strategy Win-Rates</span>
            <Target className="h-4 w-4 text-violet-500" />
          </div>
          <div className="mt-1 flex items-baseline justify-between gap-2">
            <span className="text-xl font-bold">4 Rules</span>
            <span className="text-xs text-muted-foreground">30–90d</span>
          </div>
          <p className="text-[11px] text-muted-foreground mt-0.5">
            Compare Breakout vs Volume vs Gap vs Support Bounce
          </p>
        </button>
      </div>

      {/* Optional AI Trade Advisor Drawer */}
      {showAiAdvisor && (
        <SimulationAdvisorDeck
          summary={decisionSummary}
          universe={bt_universe}
          activeBacktestRunId={bt_result?.run_id ?? decisionSummary?.backtest?.run_id ?? null}
          onPaperTradeOpened={() => {
            void loadPaperData();
            void loadDecisionSummary();
          }}
        />
      )}

      <Tabs value={tab} onValueChange={(v) => setManualTab(normalizeSimTab(v))}>
        <TabsList className="flex-wrap h-auto p-1 bg-muted/60">
          <TabsTrigger value="paper" className="text-xs font-medium">
            1. My Paper Trades ({trades.length})
          </TabsTrigger>
          <TabsTrigger value="forward" className="text-xs font-medium">
            2. Live Auto-Paper {decisionSummary?.forward?.enabled ? "· ON" : ""}
          </TabsTrigger>
          <TabsTrigger value="backtest" className="text-xs font-medium">
            3. Historical Backtest
          </TabsTrigger>
          <TabsTrigger value="strategies" className="text-xs font-medium">
            4. Strategy Win-Rates
          </TabsTrigger>
        </TabsList>

        {/* === PAPER TRADING === */}
        <TabsContent value="paper" className="space-y-4">
          {/* Quick Paper Trade Rocket Launcher */}
          <Card className="border-primary/25 bg-card/80">
            <CardContent className="p-4 space-y-3">
              <div className="flex items-center justify-between flex-wrap gap-2">
                <div>
                  <p className="text-sm font-semibold flex items-center gap-1.5">
                    <PlusCircle className="h-4 w-4 text-primary" />
                    Quick Paper Trade Launcher
                  </p>
                  <p className="text-xs text-muted-foreground">
                    Inspect 2H / 4H / 1D bars, pick your trade timeframe (4H or 1D), and track outcomes +5d, +10d, +15d &amp; +30d — or launch from{" "}
                    <Link href="/recommendations" className="text-primary hover:underline">Top Picks</Link>.
                  </p>
                </div>
                <Button onClick={handleRefresh} disabled={refreshing} variant="outline" size="sm" className="h-8 text-xs">
                  {refreshing ? <Loader2 className="h-3 w-3 animate-spin mr-1" /> : <RefreshCw className="h-3 w-3 mr-1" />}
                  Refresh Prices
                </Button>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-12 gap-2 items-end">
                <div className="sm:col-span-3">
                  <label className="text-[11px] text-muted-foreground block mb-1">Ticker</label>
                  <TickerSearch
                    value={quickTicker}
                    onChange={(v) => setQuickTicker(v.toUpperCase())}
                    placeholder="RELIANCE, TCS, HDFCBANK..."
                    className="h-9 text-xs"
                    disabled={launchingQuick}
                  />
                </div>
                <div className="sm:col-span-2">
                  <label className="text-[11px] text-muted-foreground block mb-1">Timeframe</label>
                  <div className="flex items-center gap-1">
                    {(["4h", "1d", "2h"] as const).map((tf) => (
                      <Button
                        key={tf}
                        type="button"
                        size="sm"
                        variant={quickTimeframe === tf ? "default" : "outline"}
                        className="h-9 flex-1 px-1.5 text-xs font-mono uppercase"
                        onClick={() => setQuickTimeframe(tf)}
                        disabled={launchingQuick}
                      >
                        {tf.toUpperCase()}
                      </Button>
                    ))}
                  </div>
                </div>
                <div className="sm:col-span-2">
                  <label className="text-[11px] text-muted-foreground block mb-1">Signal / Side</label>
                  <select
                    aria-label="Paper trade signal"
                    value={quickSignal}
                    onChange={(e) => setQuickSignal(e.target.value)}
                    disabled={launchingQuick}
                    className="h-9 w-full rounded-md border border-input bg-background px-2 text-xs"
                  >
                    <option value="STRONG BUY">STRONG BUY</option>
                    <option value="BUY">BUY (Long)</option>
                    <option value="SELL">SELL (Short)</option>
                    <option value="STRONG SELL">STRONG SELL</option>
                  </select>
                </div>
                <div className="sm:col-span-2">
                  <label className="text-[11px] text-muted-foreground block mb-1">Setup Note</label>
                  <Input
                    value={quickNotes}
                    onChange={(e) => setQuickNotes(e.target.value)}
                    placeholder="e.g. 4h breakout"
                    className="h-9 text-xs"
                    disabled={launchingQuick}
                  />
                </div>
                <div className="sm:col-span-3 flex gap-1.5">
                  <span
                    className="shrink-0"
                    title={
                      quickTicker.trim()
                        ? `View ${quickTimeframe.toUpperCase()} bars for ${quickTicker.trim().toUpperCase()} before placing trade`
                        : "Enter a ticker symbol first to inspect 2H / 4H / 1D bars"
                    }
                  >
                    <Button
                      type="button"
                      variant="outline"
                      disabled={!quickTicker.trim()}
                      className="h-9 px-2.5 text-xs gap-1"
                      aria-label={
                        quickTicker.trim()
                          ? `View ${quickTimeframe.toUpperCase()} bars for ${quickTicker.trim().toUpperCase()}`
                          : "View bars (enter a ticker symbol first)"
                      }
                      onClick={() =>
                        setChartModal({
                          symbol: quickTicker.trim().toUpperCase(),
                          interval: quickTimeframe,
                          subtitle: `Preview ${quickTimeframe.toUpperCase()} bars · ${quickSignal}`,
                        })
                      }
                    >
                      <CandlestickChart className="h-3.5 w-3.5" />
                      Bars
                    </Button>
                  </span>
                  <Button
                    type="button"
                    onClick={handleQuickLaunchPaper}
                    disabled={launchingQuick}
                    className="flex-1 h-9 text-xs gap-1"
                  >
                    {launchingQuick ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Rocket className="h-3.5 w-3.5" />}
                    Launch {quickTimeframe.toUpperCase()}
                  </Button>
                </div>
              </div>
            </CardContent>
          </Card>

          {/* Clean 4-Card Summary (with optional toggle for all 6 horizons) */}
          {stats && (
            <div className="space-y-2.5">
              <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
                <Card className="py-0">
                  <CardContent className="p-3.5">
                    <p className="text-xs text-muted-foreground">Virtual Trades</p>
                    <p className="text-2xl font-bold tabular-nums mt-0.5">{stats.total_trades}</p>
                    <p className="text-xs text-muted-foreground">{stats.active} active · {stats.expired} completed</p>
                  </CardContent>
                </Card>
                {(
                  [
                    ["5-Day Outcome", p5],
                    ["15-Day Outcome", p15],
                    ["30-Day Outcome", p30],
                  ] as const
                ).map(([lbl, h]) => (
                  <Card key={lbl} className={`py-0 ${(h?.count ?? 0) > 0 && (h?.win_rate ?? 0) >= 55 ? "border-emerald-500/40" : ""}`}>
                    <CardContent className="p-3.5">
                      <p className="text-xs text-muted-foreground">{lbl}</p>
                      <p className={`text-xl font-bold tabular-nums mt-0.5 ${(h?.count ?? 0) > 0 && (h?.win_rate ?? 0) >= 55 ? "text-emerald-500" : ""}`}>
                        {(h?.count ?? 0) > 0 ? `${h!.win_rate}% win` : "Pending"}
                      </p>
                      <p className="text-xs text-muted-foreground tabular-nums">
                        {(h?.count ?? 0) > 0
                          ? `Avg ${h!.avg_return >= 0 ? "+" : ""}${h!.avg_return}% (${h!.count} trades)`
                          : "Awaiting elapsed days"}
                      </p>
                    </CardContent>
                  </Card>
                ))}
              </div>
            </div>
          )}

          {/* Stats by Strategy */}
          {trades.length > 0 && (() => {
            const byStrategy: Record<string, PaperTrade[]> = {};
            trades.forEach((t) => {
              const key = t.strategy || sourceConfig[t.source]?.label || t.source || "manual";
              if (!byStrategy[key]) byStrategy[key] = [];
              byStrategy[key].push(t);
            });

            const statsPerStrategy = Object.entries(byStrategy).map(([strategy, list]) => {
              const with5d = list.filter((t): t is PaperTrade & { pnl_5d_pct: number } => t.pnl_5d_pct != null);
              if (with5d.length === 0) return { strategy, count: list.length, closed: 0, win_rate: null, avg: null };
              const wins = with5d.filter((t) => t.pnl_5d_pct > 0).length;
              const avg = with5d.reduce((s: number, t) => s + t.pnl_5d_pct, 0) / with5d.length;
              return {
                strategy,
                count: list.length,
                closed: with5d.length,
                win_rate: Math.round(wins / with5d.length * 100),
                avg: Math.round(avg * 100) / 100,
              };
            });

            const sortedStrategyStats = sortRows(statsPerStrategy, strategyStatsSort, (s, key) => {
              switch (key) {
                case "strategy": return s.strategy;
                case "count": return s.count;
                case "closed": return s.closed;
                case "win_rate": return s.win_rate;
                case "avg": return s.avg;
                default: return null;
              }
            });

            return statsPerStrategy.length > 1 ? (
              <Card>
                <CardHeader className="pb-2">
                  <CardTitle className="text-sm">Performance by Strategy (5-day horizon)</CardTitle>
                </CardHeader>
                <CardContent className="p-0">
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <SortableHead label="Strategy" sortKey="strategy" sort={strategyStatsSort} onSort={(k, d) => setStrategyStatsSort((p) => toggleSort(p, k, d))} />
                        <SortableHead label="Total" sortKey="count" sort={strategyStatsSort} onSort={(k, d) => setStrategyStatsSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                        <SortableHead label="Closed" sortKey="closed" sort={strategyStatsSort} onSort={(k, d) => setStrategyStatsSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                        <SortableHead label="Win Rate" sortKey="win_rate" sort={strategyStatsSort} onSort={(k, d) => setStrategyStatsSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                        <SortableHead label="Avg Return" sortKey="avg" sort={strategyStatsSort} onSort={(k, d) => setStrategyStatsSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {sortedStrategyStats.map((s) => (
                        <TableRow key={s.strategy}>
                          <TableCell className="font-medium">{s.strategy}</TableCell>
                          <TableCell className="text-right">{s.count}</TableCell>
                          <TableCell className="text-right">{s.closed || 0}</TableCell>
                          <TableCell className={`text-right font-semibold ${s.win_rate != null && s.win_rate >= 55 ? "text-green-600" : s.win_rate != null && s.win_rate < 45 ? "text-red-600" : ""}`}>
                            {s.win_rate != null ? `${s.win_rate}%` : "—"}
                          </TableCell>
                          <TableCell className={`text-right ${s.avg == null ? "" : s.avg >= 0 ? "text-green-600" : "text-red-600"}`}>
                            {s.avg != null ? `${s.avg >= 0 ? "+" : ""}${s.avg}%` : "—"}
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </CardContent>
              </Card>
            ) : null;
          })()}

          {/* Trades table */}
          {(() => {
            const sortedTrades = sortRows(trades, paperSort, (t, key) => {
              switch (key) {
                case "entry_date": return t.entry_datetime || t.entry_date;
                case "ticker": return t.ticker;
                case "timeframe": return (t.timeframe || "1d").toUpperCase();
                case "source": return t.source;
                case "signal": return SIGNAL_RANK[t.signal || ""] ?? t.signal;
                case "direction": return t.direction;
                case "entry_price": return t.entry_price;
                case "pnl_1d_pct": return t.pnl_1d_pct;
                case "pnl_3d_pct": return t.pnl_3d_pct;
                case "pnl_5d_pct": return t.pnl_5d_pct;
                case "pnl_10d_pct": return t.pnl_10d_pct;
                case "pnl_15d_pct": return t.pnl_15d_pct;
                case "pnl_30d_pct": return t.pnl_30d_pct;
                case "status": return t.status;
                default: return null;
              }
            });
            return (
              <Card>
                <CardHeader className="pb-2">
                  <div className="flex items-center justify-between gap-2 flex-wrap">
                    <CardTitle className="text-sm">Paper Trades ({trades.length})</CardTitle>
                    <div className="flex items-center gap-1.5">
                      {paperSort && (
                        <Button
                          type="button"
                          size="sm"
                          variant="ghost"
                          className="h-7 text-xs font-mono text-muted-foreground"
                          onClick={() => setPaperSort(null)}
                        >
                          Clear Sort
                        </Button>
                      )}
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        className="h-7 text-xs"
                        onClick={() => setShowAllPaperHorizons((v) => !v)}
                      >
                        {showAllPaperHorizons ? "Compact Columns (+5d/+15d/+30d)" : "Show All 6 Horizons (+1d..+30d)"}
                      </Button>
                    </div>
                  </div>
                </CardHeader>
                <CardContent className="p-0">
                  <div className="max-h-[500px] overflow-auto [&_[data-slot=table-container]]:overflow-visible">
                    <Table>
                      <TableHeader className="sticky top-0 z-10 bg-card shadow-[inset_0_-1px_0_hsl(var(--border))]">
                        <TableRow>
                          <TableHead className="w-6"></TableHead>
                          <SortableHead label="Date" sortKey="entry_date" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} defaultDir="desc" />
                          <SortableHead label="Stock & TF" sortKey="ticker" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} />
                          <SortableHead label="Signal" sortKey="signal" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} defaultDir="desc" />
                          <SortableHead label="Strategies Fired" sortKey="source" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} />
                          <SortableHead label="Entry" sortKey="entry_price" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                          {showAllPaperHorizons && (
                            <>
                              <SortableHead label="+1d" sortKey="pnl_1d_pct" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="+3d" sortKey="pnl_3d_pct" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                            </>
                          )}
                          <SortableHead label="+5d" sortKey="pnl_5d_pct" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                          {showAllPaperHorizons && (
                            <SortableHead label="+10d" sortKey="pnl_10d_pct" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                          )}
                          <SortableHead label="+15d" sortKey="pnl_15d_pct" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                          <SortableHead label="+30d" sortKey="pnl_30d_pct" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                          <SortableHead label="Status" sortKey="status" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} />
                          <TableHead className="text-right">Actions</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {loading ? (
                          <TableRow><TableCell colSpan={showAllPaperHorizons ? 14 : 11} className="text-center py-6 text-muted-foreground">Loading...</TableCell></TableRow>
                        ) : sortedTrades.length === 0 ? (
                          <TableRow>
                            <TableCell colSpan={showAllPaperHorizons ? 14 : 11} className="text-center py-8 text-muted-foreground">
                              No paper trades yet. Launch a virtual trade above or click &quot;Paper&quot; on any stock in Live Signals.
                            </TableCell>
                          </TableRow>
                        ) : sortedTrades.map((t) => (
                          <PaperTradeRow
                            key={t.id}
                            t={t}
                            showAllHorizons={showAllPaperHorizons}
                            onClose={handleClose}
                            onDelete={handleDelete}
                            onInspectChart={(tr) =>
                              setChartModal({
                                symbol: tr.ticker,
                                interval: tr.timeframe || "1d",
                                subtitle: `${tr.entry_date} · ${(tr.timeframe || "1d").toUpperCase()} · ${tr.signal || tr.direction} @ ₹${tr.entry_price}`,
                                tradePlan: {
                                  entry: tr.entry_price,
                                  stopLoss: tr.stop_loss,
                                  target1: tr.target_1,
                                  target2: tr.target_2,
                                },
                              })
                            }
                          />
                        ))}
                      </TableBody>
                    </Table>
                  </div>
                </CardContent>
              </Card>
            );
          })()}
        </TabsContent>

        {/* === HISTORICAL BACKTEST === */}
        <TabsContent value="backtest" className="space-y-4">
          <Card>
            <CardContent className="p-4 space-y-3">
              <div className="flex items-center justify-between flex-wrap gap-3">
                <div>
                  <p className="text-sm font-semibold">Historical Unified Signal Backtest</p>
                  <p className="text-xs text-muted-foreground">
                    Replays the unified signal engine on your active list ({activeUniverse === "nifty100_plus_csv" ? "NIFTY 100 + My CSV" : activeUniverse.toUpperCase()}) and grades +1d to +30d returns &amp; Target/Stop-Loss hits (₹0 AI cost).
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <div className="inline-flex items-center gap-1 rounded-lg border border-border bg-muted/40 p-0.5">
                    {(["3M", "6M", "1Y", "YTD"] as const).map((preset) => (
                      <Button
                        key={preset}
                        type="button"
                        size="sm"
                        variant="ghost"
                        className="h-7 px-2.5 text-xs"
                        onClick={() => applyRangePreset(preset)}
                        disabled={bt_running}
                      >
                        {preset}
                      </Button>
                    ))}
                  </div>
                  <div className="inline-flex items-center gap-1 rounded-lg border border-border bg-muted/40 p-0.5">
                    {(["1d", "4h", "2h"] as const).map((tf) => (
                      <Button
                        key={tf}
                        type="button"
                        size="sm"
                        variant={bt_timeframe === tf ? "default" : "ghost"}
                        className="h-7 px-2.5 text-xs font-mono uppercase"
                        onClick={() => handleTimeframeChange(tf)}
                        disabled={bt_running}
                      >
                        {tf.toUpperCase()}
                      </Button>
                    ))}
                  </div>
                  <div className="inline-flex items-center gap-1 rounded-lg border border-border bg-muted/40 p-0.5" title="Stop-loss calibration method">
                    <Button
                      type="button"
                      size="sm"
                      variant={bt_slMode === "atr" ? "default" : "ghost"}
                      className="h-7 px-2 text-xs font-mono"
                      onClick={() => setBtSlMode("atr")}
                      disabled={bt_running || obCompareLoading}
                    >
                      SL: ATR
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant={bt_slMode === "ob_anchored" ? "default" : "ghost"}
                      className="h-7 px-2 text-xs font-mono"
                      onClick={() => setBtSlMode("ob_anchored")}
                      disabled={bt_running || obCompareLoading}
                    >
                      SL: OB 0.5×ATR
                    </Button>
                  </div>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    className="h-8 text-xs"
                    onClick={() => setShowCustomBtDates((v) => !v)}
                  >
                    {showCustomBtDates ? "Hide Dates" : `${bt_start} → ${bt_end}`}
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    className="h-8 text-xs font-mono"
                    onClick={handleCompareObVsAtr}
                    disabled={bt_running || obCompareLoading}
                    title="Run paired A/B backtest comparing Current ATR SL vs OB Far-Edge 0.5×ATR SL"
                  >
                    {obCompareLoading ? (
                      <><Loader2 className="h-3.5 w-3.5 animate-spin mr-1.5" />Comparing...</>
                    ) : (
                      <>Compare ATR vs OB SL</>
                    )}
                  </Button>
                  <Button onClick={handleRunBacktest} disabled={bt_running || obCompareLoading} size="sm" className="h-8">
                    {bt_running ? (
                      <><Loader2 className="h-3.5 w-3.5 animate-spin mr-1.5" />Running...</>
                    ) : (
                      <><Play className="h-3.5 w-3.5 mr-1.5" />Run Backtest (₹0)</>
                    )}
                  </Button>
                </div>
              </div>

              {showCustomBtDates && (
                <div className="flex gap-3 items-end flex-wrap pt-2 border-t border-border">
                  <div>
                    <label className="text-xs text-muted-foreground mb-1 block">Start Date</label>
                    <Input
                      type="date"
                      value={bt_start}
                      onChange={(e) => setBtStart(e.target.value)}
                      className="w-36 h-8 text-xs"
                      disabled={bt_running}
                    />
                  </div>
                  <div>
                    <label className="text-xs text-muted-foreground mb-1 block">End Date</label>
                    <Input
                      type="date"
                      value={bt_end}
                      onChange={(e) => setBtEnd(e.target.value)}
                      className="w-36 h-8 text-xs"
                      disabled={bt_running}
                    />
                  </div>
                  <div>
                    <label className="text-xs text-muted-foreground mb-1 block">
                      {bt_timeframe === "1d" ? "Sample Every N Days" : "Sample Every N Bars"}
                    </label>
                    <div className="flex items-center gap-1">
                      <Input
                        type="number"
                        min={1}
                        max={90}
                        value={bt_interval}
                        onChange={(e) => setBtInterval(Math.max(1, Number(e.target.value) || 1))}
                        className="w-16 h-8 text-xs"
                        disabled={bt_running}
                      />
                      {(bt_timeframe === "1d" ? [1, 5, 15, 30] : [1, 2, 3, 5]).map((iv) => (
                        <Button
                          key={iv}
                          type="button"
                          size="sm"
                          variant={bt_interval === iv ? "default" : "outline"}
                          className="h-8 px-2 text-xs"
                          onClick={() => setBtInterval(iv)}
                          disabled={bt_running}
                        >
                          {iv}{bt_timeframe === "1d" ? "d" : "b"}
                        </Button>
                      ))}
                    </div>
                  </div>
                </div>
              )}
            </CardContent>
          </Card>

          {obCompareResult && (
            <Card className="border-sky-500/40 bg-sky-500/[0.03]">
              <CardContent className="p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <p className="text-sm font-semibold">
                      ATR SL vs OB Far-Edge 0.5×ATR SL — Paired A/B Proof ({obCompareResult.interval.toUpperCase()})
                    </p>
                    <p className="text-xs text-muted-foreground">{obCompareResult.delta.verdict}</p>
                  </div>
                  <div className="flex items-center gap-1.5">
                    <Button
                      type="button"
                      size="sm"
                      variant={bt_result?.run_id === obCompareResult.atr.run_id ? "default" : "outline"}
                      className="h-7 px-2.5 text-xs font-mono"
                      onClick={() => void handleLoadHistoricalRun(obCompareResult.atr.run_id)}
                    >
                      Inspect ATR Run
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant={bt_result?.run_id === obCompareResult.ob_anchored.run_id ? "default" : "outline"}
                      className="h-7 px-2.5 text-xs font-mono"
                      onClick={() => void handleLoadHistoricalRun(obCompareResult.ob_anchored.run_id)}
                    >
                      Inspect OB Run
                    </Button>
                  </div>
                </div>

                <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5 text-xs">
                  <div className="rounded-lg border border-border bg-background p-3 space-y-1">
                    <div className="font-semibold text-muted-foreground uppercase text-[11px]">Current ATR SL</div>
                    <div className="font-mono tabular-nums space-y-0.5">
                      <div>Stop Hit Rate: <strong>{obCompareResult.atr.target_stats?.stop_hit_rate ?? 0}%</strong></div>
                      <div>T1 Hit (1.5R): <strong>{obCompareResult.atr.target_stats?.t1_hit_rate ?? 0}%</strong></div>
                      <div>Stopped → Rec +30d: <strong>{obCompareResult.atr.stop_recovery?.recovered_30d_pct ?? 0}%</strong></div>
                      <div>Avg +15d / +30d: <strong>{obCompareResult.atr.avg_return_15d ?? 0}% / {obCompareResult.atr.avg_return_30d ?? 0}%</strong></div>
                    </div>
                  </div>
                  <div className="rounded-lg border border-emerald-500/35 bg-emerald-500/[0.04] p-3 space-y-1">
                    <div className="font-semibold text-emerald-700 dark:text-emerald-300 uppercase text-[11px]">
                      OB Far-Edge 0.5×ATR SL ({obCompareResult.delta.ob_used_count} OB setups)
                    </div>
                    <div className="font-mono tabular-nums space-y-0.5">
                      <div>Stop Hit Rate: <strong>{obCompareResult.ob_anchored.target_stats?.stop_hit_rate ?? 0}%</strong></div>
                      <div>T1 Hit (1.5R): <strong>{obCompareResult.ob_anchored.target_stats?.t1_hit_rate ?? 0}%</strong></div>
                      <div>Stopped → Rec +30d: <strong>{obCompareResult.ob_anchored.stop_recovery?.recovered_30d_pct ?? 0}%</strong></div>
                      <div>Avg +15d / +30d: <strong>{obCompareResult.ob_anchored.avg_return_15d ?? 0}% / {obCompareResult.ob_anchored.avg_return_30d ?? 0}%</strong></div>
                    </div>
                  </div>
                  <div className="rounded-lg border border-sky-500/35 bg-sky-500/[0.04] p-3 space-y-1">
                    <div className="font-semibold text-sky-700 dark:text-sky-300 uppercase text-[11px]">Delta (OB − ATR)</div>
                    <div className="font-mono tabular-nums space-y-0.5">
                      <div>
                        Stop Hit Δ:{" "}
                        <strong className={obCompareResult.delta.stop_hit_rate_diff <= 0 ? "text-emerald-500" : "text-rose-500"}>
                          {obCompareResult.delta.stop_hit_rate_diff > 0 ? "+" : ""}{obCompareResult.delta.stop_hit_rate_diff}%
                        </strong>
                      </div>
                      <div>
                        T1 Hit Δ:{" "}
                        <strong className={obCompareResult.delta.t1_hit_rate_diff >= 0 ? "text-emerald-500" : "text-rose-500"}>
                          {obCompareResult.delta.t1_hit_rate_diff > 0 ? "+" : ""}{obCompareResult.delta.t1_hit_rate_diff}%
                        </strong>
                      </div>
                      <div>
                        Rec +30d Δ:{" "}
                        <strong>
                          {obCompareResult.delta.recovered_30d_pct_diff > 0 ? "+" : ""}{obCompareResult.delta.recovered_30d_pct_diff}%
                        </strong>
                      </div>
                      <div>
                        In-Zone OB +15d Win:{" "}
                        <strong>
                          {obCompareResult.ob_anchored.ob_stats?.in_zone_win_15d != null
                            ? `${obCompareResult.ob_anchored.ob_stats.in_zone_win_15d}%`
                            : "—"}
                        </strong>
                      </div>
                    </div>
                  </div>
                </div>
              </CardContent>
            </Card>
          )}

          {/* Result */}
          {bt_result && (() => {
            const isIntradayRun = bt_result.interval === "2h" || bt_result.interval === "4h";
            const barUnit = isIntradayRun ? "b" : "d";
            const tfBadge = (bt_result.interval || "1d").toUpperCase();

            const allRows = bt_result.rows || [];
            const availableDates = Array.from(new Set(allRows.map((r) => r.trade_date))).sort();
            const searchQ = bt_tickerSearch.trim().toUpperCase();
            const filteredRows = allRows.filter((r) => {
              if (bt_selectedDate !== "ALL" && r.trade_date !== bt_selectedDate) return false;
              if (bt_signalFilter !== "ALL" && r.signal !== bt_signalFilter) return false;
              if (searchQ && !r.ticker.toUpperCase().includes(searchQ)) return false;
              return true;
            });
            const hasActiveFilter = bt_selectedDate !== "ALL" || bt_signalFilter !== "ALL" || searchQ.length > 0;
            const filteredByDate: BacktestDateSummary[] = (() => {
              if (bt_signalFilter === "ALL" && !searchQ && bt_result.by_date) {
                return bt_selectedDate === "ALL"
                  ? bt_result.by_date
                  : bt_result.by_date.filter((d) => d.trade_date === bt_selectedDate);
              }
              const grouped = new Map<string, RecommenderBacktestRow[]>();
              for (const r of filteredRows) {
                const list = grouped.get(r.trade_date);
                if (list) list.push(r);
                else grouped.set(r.trade_date, [r]);
              }
              const calcHorizon = (rowsForDate: RecommenderBacktestRow[], key: "return_5d" | "return_10d" | "return_15d" | "return_30d") => {
                const vals = rowsForDate.map((r) => r[key]).filter((v): v is number => v != null);
                if (vals.length === 0) return { count: 0, wins: 0, win_rate: null, avg_return: null };
                const wins = vals.filter((v) => v > 0).length;
                const avg = vals.reduce((s, v) => s + v, 0) / vals.length;
                return {
                  count: vals.length,
                  wins,
                  win_rate: Math.round((wins / vals.length) * 1000) / 10,
                  avg_return: Math.round(avg * 100) / 100,
                };
              };
              return Array.from(grouped.keys())
                .sort()
                .map((trade_date) => {
                  const dRows = grouped.get(trade_date) || [];
                  const h5 = calcHorizon(dRows, "return_5d");
                  const h10 = calcHorizon(dRows, "return_10d");
                  const h15 = calcHorizon(dRows, "return_15d");
                  const h30 = calcHorizon(dRows, "return_30d");
                  return {
                    trade_date,
                    signals: dRows.length,
                    bullish: dRows.filter((r) => r.signal === "STRONG BUY" || r.signal === "BUY").length,
                    bearish: dRows.filter((r) => r.signal === "STRONG SELL" || r.signal === "SELL").length,
                    count_5d: h5.count,
                    wins_5d: h5.wins,
                    win_rate_5d: h5.win_rate,
                    avg_return_5d: h5.avg_return,
                    count_10d: h10.count,
                    wins_10d: h10.wins,
                    win_rate_10d: h10.win_rate,
                    avg_return_10d: h10.avg_return,
                    count_15d: h15.count,
                    wins_15d: h15.wins,
                    win_rate_15d: h15.win_rate,
                    avg_return_15d: h15.avg_return,
                    count_30d: h30.count,
                    wins_30d: h30.wins,
                    win_rate_30d: h30.win_rate,
                    avg_return_30d: h30.avg_return,
                  };
                });
            })();
            const sortedByDate = sortRows(filteredByDate, btDateSort, (d, key) => {
              switch (key) {
                case "trade_date": return d.trade_date;
                case "signals": return d.signals;
                case "bull_bear": return d.bullish - d.bearish;
                case "wr_5d": return d.win_rate_5d ?? d.avg_return_5d;
                case "wr_10d": return d.win_rate_10d ?? d.avg_return_10d;
                case "wr_15d": return d.win_rate_15d ?? d.avg_return_15d;
                case "wr_30d": return d.win_rate_30d ?? d.avg_return_30d;
                default: return null;
              }
            });
            const sortedRows = sortRows(filteredRows, btRowsSort, (r, key) => {
              switch (key) {
                case "trade_date": return r.trade_date;
                case "ticker": return r.ticker;
                case "signal": return SIGNAL_RANK[r.signal] ?? r.signal;
                case "score": return r.score;
                case "entry_price": return r.entry_price;
                case "stop_loss": return r.stop_loss;
                case "target_1": return r.target_1;
                case "target_2": return r.target_2;
                case "outcome":
                  return r.trade_outcome
                    ? (OUTCOME_RANK[r.trade_outcome] ?? 0) * 10000 - (r.bars_to_outcome ?? 0)
                    : null;
                case "dip_peak": return r.peak_pct ?? r.max_favorable_pct;
                case "return_1d": return r.return_1d;
                case "return_3d": return r.return_3d;
                case "return_5d": return r.return_5d;
                case "return_10d": return r.return_10d;
                case "return_15d": return r.return_15d;
                case "return_30d": return r.return_30d;
                default: return null;
              }
            });
            const visibleRows = bt_showAllRows ? sortedRows : sortedRows.slice(0, 200);
            const horizonKeys = ["1d", "3d", "5d", "10d", "15d", "30d"] as const;
            const tStats = bt_result.target_stats;
            const sr = bt_result.stop_recovery;

            return (
              <>
                {/* Run meta strip */}
                <div className="flex items-center justify-between flex-wrap gap-2 text-xs text-muted-foreground px-1">
                  <div className="flex items-center gap-3 flex-wrap">
                    <span>
                      Run <span className="font-mono text-foreground">{bt_result.run_id}</span>
                    </span>
                    <Badge variant="outline" className="font-mono text-[10px] px-1.5 py-0">
                      {tfBadge}
                    </Badge>
                    <Badge
                      variant="outline"
                      className={`font-mono text-[10px] px-1.5 py-0 ${
                        bt_result.sl_mode === "ob_anchored"
                          ? "border-sky-500/40 bg-sky-500/10 text-sky-600 dark:text-sky-300"
                          : ""
                      }`}
                    >
                      SL: {bt_result.sl_mode === "ob_anchored" ? "OB 0.5×ATR" : "ATR"}
                    </Badge>
                    {bt_result.ob_stats && bt_result.ob_stats.ob_matched > 0 && (
                      <Badge variant="outline" className="font-mono text-[10px] px-1.5 py-0 border-emerald-500/35 text-emerald-600 dark:text-emerald-300">
                        OB Matched {bt_result.ob_stats.ob_matched} · In-Zone {bt_result.ob_stats.in_zone_count}
                        {bt_result.ob_stats.in_zone_win_15d != null ? ` (+15d ${bt_result.ob_stats.in_zone_win_15d}%)` : ""}
                      </Badge>
                    )}
                    {bt_result.start_date && bt_result.end_date && (
                      <span>
                        Window: <strong className="text-foreground">{bt_result.start_date}</strong> to{" "}
                        <strong className="text-foreground">{bt_result.end_date}</strong>
                      </span>
                    )}
                    <span>
                      <strong className="text-foreground">{bt_result.dates_tested ?? availableDates.length}</strong>{" "}
                      {isIntradayRun ? "bars" : "signal dates"} ·{" "}
                      <strong className="text-foreground">{bt_result.total_signals}</strong> non-HOLD signals
                    </span>
                  </div>
                </div>

                {/* Target / Stop-Loss Hit Summary */}
                {tStats && tStats.total_with_plan > 0 && (
                  <div className="grid grid-cols-2 lg:grid-cols-4 gap-2.5">
                    <Card className={tStats.t1_hit_rate >= 50 ? "border-emerald-500/40" : ""}>
                      <CardContent className="p-3">
                        <p className="text-[11px] font-medium text-muted-foreground uppercase">T1 Hit (1.5R)</p>
                        <p className={`text-xl font-bold mt-0.5 ${tStats.t1_hit_rate >= 50 ? "text-emerald-500" : ""}`}>
                          {tStats.t1_hit_rate}%
                        </p>
                        <p className="text-[10px] text-muted-foreground mt-0.5">
                          {tStats.t1_hits} of {tStats.total_with_plan} plans reached T1 before SL
                        </p>
                      </CardContent>
                    </Card>
                    <Card className={tStats.t2_hit_rate >= 30 ? "border-emerald-500/40" : ""}>
                      <CardContent className="p-3">
                        <p className="text-[11px] font-medium text-muted-foreground uppercase">T2 Hit (2.5R)</p>
                        <p className={`text-xl font-bold mt-0.5 ${tStats.t2_hit_rate >= 30 ? "text-emerald-500" : ""}`}>
                          {tStats.t2_hit_rate}%
                        </p>
                        <p className="text-[10px] text-muted-foreground mt-0.5">
                          {tStats.t2_hits} full T2 runner hits
                        </p>
                      </CardContent>
                    </Card>
                    <Card className={tStats.stop_hit_rate > 50 ? "border-rose-500/40" : ""}>
                      <CardContent className="p-3">
                        <p className="text-[11px] font-medium text-muted-foreground uppercase">Stop Hit</p>
                        <p className={`text-xl font-bold mt-0.5 ${tStats.stop_hit_rate > 50 ? "text-rose-500" : "text-amber-500"}`}>
                          {tStats.stop_hit_rate}%
                        </p>
                        <p className="text-[10px] text-muted-foreground mt-0.5">
                          {tStats.stop_hits} stopped · {tStats.expired} expired
                        </p>
                      </CardContent>
                    </Card>
                    <Card>
                      <CardContent className="p-3">
                        <p className="text-[11px] font-medium text-muted-foreground uppercase">Avg MFE / MAE</p>
                        <p className="text-lg font-bold mt-0.5 font-mono tabular-nums">
                          <span className="text-emerald-500">
                            {tStats.avg_mfe_pct != null ? `+${tStats.avg_mfe_pct}%` : "—"}
                          </span>
                          <span className="text-muted-foreground mx-1">/</span>
                          <span className="text-rose-500">
                            {tStats.avg_mae_pct != null ? `${tStats.avg_mae_pct}%` : "—"}
                          </span>
                        </p>
                        <p className="text-[10px] text-muted-foreground mt-0.5">
                          {tStats.avg_bars_to_outcome != null
                            ? `Avg ${tStats.avg_bars_to_outcome}${barUnit} to outcome`
                            : "Peak favorable vs adverse"}
                        </p>
                      </CardContent>
                    </Card>
                  </div>
                )}

                {/* False-Stop Recovery & Swing Insight */}
                {sr && sr.stopped_total > 0 && (
                  <Card className="border-amber-500/30 bg-amber-500/[0.04]">
                    <CardContent className="p-3.5 space-y-2.5">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <ShieldAlert className="h-4 w-4 text-amber-500 shrink-0" />
                          <span className="text-xs sm:text-sm font-semibold">
                            Stop-Out Recovery &amp; Swing Shakeout Insight
                          </span>
                        </div>
                        {sr.recommended_sl_pct != null && (
                          <Badge variant="outline" className="text-[11px] font-mono border-amber-500/40 text-amber-400">
                            Tight SL ~{sr.avg_tight_sl_pct ?? "—"}% → Recommended Buffer: {sr.recommended_sl_pct}%
                          </Badge>
                        )}
                      </div>
                      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs">
                        <div className="rounded-md border border-border/60 bg-background/70 p-2">
                          <p className="text-[10px] uppercase text-muted-foreground">Recovered +10d</p>
                          <p className="text-sm font-bold text-emerald-500 font-mono">
                            {sr.recovered_10d_pct}%{" "}
                            <span className="text-[10px] font-normal text-muted-foreground">
                              ({sr.recovered_10d}/{sr.recovered_10d_matured ?? sr.stopped_total})
                            </span>
                          </p>
                        </div>
                        <div className="rounded-md border border-border/60 bg-background/70 p-2">
                          <p className="text-[10px] uppercase text-muted-foreground">Recovered +15d</p>
                          <p className="text-sm font-bold text-emerald-500 font-mono">
                            {sr.recovered_15d_pct}%{" "}
                            <span className="text-[10px] font-normal text-muted-foreground">
                              ({sr.recovered_15d}/{sr.recovered_15d_matured ?? sr.stopped_total})
                            </span>
                          </p>
                        </div>
                        <div className="rounded-md border border-border/60 bg-background/70 p-2">
                          <p className="text-[10px] uppercase text-muted-foreground">Recovered +30d</p>
                          <p className="text-sm font-bold text-emerald-500 font-mono">
                            {sr.recovered_30d_pct}%{" "}
                            <span className="text-[10px] font-normal text-muted-foreground">
                              ({sr.recovered_30d}/{sr.recovered_30d_matured ?? sr.stopped_total})
                            </span>
                          </p>
                        </div>
                        <div className="rounded-md border border-border/60 bg-background/70 p-2">
                          <p className="text-[10px] uppercase text-muted-foreground">Stopped Avg +30d / ≥+5%</p>
                          <p className="text-sm font-bold font-mono">
                            <span className={(sr.avg_stopped_30d ?? 0) >= 0 ? "text-emerald-500" : "text-rose-500"}>
                              {sr.avg_stopped_30d != null ? `${sr.avg_stopped_30d >= 0 ? "+" : ""}${sr.avg_stopped_30d}%` : "—"}
                            </span>
                            <span className="text-[10px] font-normal text-muted-foreground ml-1.5">
                              · {sr.strong_recovered_30d} ≥+5%
                            </span>
                          </p>
                        </div>
                      </div>
                    </CardContent>
                  </Card>
                )}

                {/* Multi-horizon scorecard (+1d to +30d trading days) */}
                <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2.5">
                  {horizonKeys.map((hk) => {
                    const h = bt_result.horizons?.[hk] ?? (
                      hk === "5d"
                        ? {
                            count: bt_result.wins_5d + bt_result.losses_5d,
                            wins: bt_result.wins_5d,
                            losses: bt_result.losses_5d,
                            win_rate: bt_result.win_rate_5d,
                            avg_return: bt_result.avg_return_5d,
                            median_return: 0,
                            best: 0,
                            worst: 0,
                          }
                        : undefined
                    );
                    const isFocus = hk === "15d" || hk === "30d";
                    const hasData = (h?.count ?? 0) > 0;
                    const winRate = h?.win_rate ?? 0;
                    const avgRet = h?.avg_return ?? 0;
                    return (
                      <Card
                        key={hk}
                        className={
                          isFocus && hasData
                            ? winRate >= 55
                              ? "border-green-500/40"
                              : "border-primary/40"
                            : hasData && winRate >= 55
                            ? "border-green-200/70"
                            : ""
                        }
                      >
                        <CardContent className="p-3 text-center">
                          <p className="text-[11px] font-medium text-muted-foreground uppercase">
                            +{hk} {isFocus ? "Horizon" : ""}
                          </p>
                          <p
                            className={`text-xl font-bold mt-0.5 ${
                              !hasData
                                ? "text-muted-foreground"
                                : winRate >= 55
                                ? "text-green-600"
                                : winRate < 45
                                ? "text-red-600"
                                : ""
                            }`}
                          >
                            {hasData ? `${winRate}%` : "—"}
                          </p>
                          <p className={`text-xs font-medium ${!hasData ? "text-muted-foreground" : avgRet >= 0 ? "text-green-600" : "text-red-600"}`}>
                            {hasData ? `avg ${avgRet >= 0 ? "+" : ""}${avgRet}%` : "pending"}
                          </p>
                          <p className="text-[10px] text-muted-foreground mt-0.5">
                            {hasData ? `${h!.wins}W / ${h!.losses}L` : "0 matured"}
                          </p>
                        </CardContent>
                      </Card>
                    );
                  })}
                </div>

                {/* Multi-Horizon Visual Edge Curve */}
                <Card>
                  <CardHeader className="pb-2">
                    <div className="flex items-center justify-between flex-wrap gap-2">
                      <CardTitle className="text-sm flex items-center gap-2">
                        <BarChart3 className="h-4 w-4 text-primary" />
                        Holding Horizon Edge Curve (+1d to +30d trading days)
                      </CardTitle>
                      <span className="text-[11px] font-mono text-muted-foreground">
                        Target ≥55% win &amp; positive avg return
                      </span>
                    </div>
                  </CardHeader>
                  <CardContent className="p-4 pt-2 space-y-2.5">
                    {horizonKeys.map((hk) => {
                      const h = bt_result.horizons?.[hk];
                      const hasData = (h?.count ?? 0) > 0;
                      const wr = h?.win_rate ?? 0;
                      const avgRet = h?.avg_return ?? 0;
                      const barColor = !hasData
                        ? "bg-muted-foreground/20"
                        : wr >= 55 && avgRet > 0
                        ? "bg-emerald-500"
                        : wr >= 50
                        ? "bg-amber-500"
                        : "bg-rose-500";
                      return (
                        <div key={hk} className="grid grid-cols-12 items-center gap-2 text-xs">
                          <div className="col-span-2 sm:col-span-1 font-mono font-semibold text-foreground">
                            +{hk}
                          </div>
                          <div className="col-span-6 sm:col-span-8">
                            <div className="relative h-2.5 w-full rounded-full bg-muted overflow-hidden">
                              <div
                                className="absolute top-0 bottom-0 w-px bg-foreground/30 z-10"
                                style={{ left: "55%" }}
                                title="55% target threshold"
                              />
                              <div
                                className={`h-full rounded-full transition-all ${barColor}`}
                                style={{ width: `${hasData ? Math.max(3, Math.min(100, wr)) : 0}%` }}
                              />
                            </div>
                          </div>
                          <div className="col-span-4 sm:col-span-3 text-right font-mono tabular-nums">
                            {hasData ? (
                              <>
                                <span className={wr >= 55 ? "text-emerald-500 font-semibold" : wr < 45 ? "text-rose-500 font-semibold" : ""}>
                                  {wr}%
                                </span>
                                <span className={`ml-2 ${avgRet >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
                                  {avgRet >= 0 ? "+" : ""}{avgRet}%
                                </span>
                              </>
                            ) : (
                              <span className="text-muted-foreground">pending</span>
                            )}
                          </div>
                        </div>
                      );
                    })}
                  </CardContent>
                </Card>

                {/* Per-signal breakdown across 5 / 10 / 15 / 30 */}
                {bt_result.by_signal && Object.keys(bt_result.by_signal).length > 0 && (() => {
                  const signalEntries = sortRows(
                    Object.entries(bt_result.by_signal),
                    btSignalTypeSort,
                    ([sig, s], key) => {
                      switch (key) {
                        case "signal": return SIGNAL_RANK[sig] ?? sig;
                        case "count": return s.count;
                        case "5d": return s.horizons?.["5d"]?.win_rate ?? s.win_rate;
                        case "10d": return s.horizons?.["10d"]?.win_rate;
                        case "15d": return s.horizons?.["15d"]?.win_rate;
                        case "30d": return s.horizons?.["30d"]?.win_rate;
                        default: return null;
                      }
                    }
                  );
                  return (
                    <Card>
                      <CardHeader className="pb-2">
                        <CardTitle className="text-sm">
                          By Signal Type (+5d / +10d / +15d / +30d)
                        </CardTitle>
                      </CardHeader>
                      <CardContent className="p-0">
                        <Table>
                          <TableHeader>
                            <TableRow>
                              <SortableHead label="Signal" sortKey="signal" sort={btSignalTypeSort} onSort={(k, d) => setBtSignalTypeSort((p) => toggleSort(p, k, d))} defaultDir="desc" />
                              <SortableHead label="Signals" sortKey="count" sort={btSignalTypeSort} onSort={(k, d) => setBtSignalTypeSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="+5d Win / Avg" sortKey="5d" sort={btSignalTypeSort} onSort={(k, d) => setBtSignalTypeSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="+10d Win / Avg" sortKey="10d" sort={btSignalTypeSort} onSort={(k, d) => setBtSignalTypeSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="+15d Win / Avg" sortKey="15d" sort={btSignalTypeSort} onSort={(k, d) => setBtSignalTypeSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="+30d Win / Avg" sortKey="30d" sort={btSignalTypeSort} onSort={(k, d) => setBtSignalTypeSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                            </TableRow>
                          </TableHeader>
                          <TableBody>
                            {signalEntries.map(([sig, s]) => (
                              <TableRow key={sig}>
                                <TableCell>
                                  <CanonicalSignalBadge direction={sig} size="xs" />
                                </TableCell>
                                <TableCell className="text-right">{s.count}</TableCell>
                                {(["5d", "10d", "15d", "30d"] as const).map((hk) => {
                                  const h = s.horizons?.[hk] ?? (hk === "5d" ? { count: s.count, win_rate: s.win_rate, avg_return: s.avg_return } : undefined);
                                  if (!h || h.count === 0) {
                                    return <TableCell key={hk} className="text-right text-xs text-muted-foreground">—</TableCell>;
                                  }
                                  return (
                                    <TableCell key={hk} className="text-right text-xs">
                                      <span className={`font-semibold ${h.win_rate >= 55 ? "text-green-600" : h.win_rate < 45 ? "text-red-600" : ""}`}>
                                        {h.win_rate}%
                                      </span>
                                      <span className={`ml-1.5 ${h.avg_return >= 0 ? "text-green-600" : "text-red-600"}`}>
                                        ({h.avg_return >= 0 ? "+" : ""}{h.avg_return}%)
                                      </span>
                                    </TableCell>
                                  );
                                })}
                              </TableRow>
                            ))}
                          </TableBody>
                        </Table>
                      </CardContent>
                    </Card>
                  );
                })()}

                {/* By Strategy Family ("Why It Behaved") */}
                {bt_result.by_strategy && bt_result.by_strategy.length > 0 && (() => {
                  const sortedStrats = sortRows(bt_result.by_strategy, btStrategySort, (s, key) => {
                    switch (key) {
                      case "strategy": return s.strategy;
                      case "signals": return s.signals;
                      case "stop_rec": return s.stop_recovery_rate;
                      case "wr_5d": return s.win_rate_5d ?? s.avg_return_5d;
                      case "wr_10d": return s.win_rate_10d ?? s.avg_return_10d;
                      case "wr_15d": return s.win_rate_15d ?? s.avg_return_15d;
                      case "wr_30d": return s.win_rate_30d ?? s.avg_return_30d;
                      default: return null;
                    }
                  });
                  return (
                    <Card>
                      <CardHeader className="pb-2">
                        <div className="flex items-center justify-between flex-wrap gap-2">
                          <CardTitle className="text-sm flex items-center gap-2">
                            <Sparkles className="h-4 w-4 text-primary" />
                            By Strategy Driver — Why Trades Behaved (+5d / +10d / +15d / +30d)
                          </CardTitle>
                          {btStrategySort && (
                            <Button
                              type="button"
                              size="sm"
                              variant="ghost"
                              className="h-6 px-2 text-[11px] font-mono text-muted-foreground"
                              onClick={() => setBtStrategySort(null)}
                            >
                              Clear Sort
                            </Button>
                          )}
                        </div>
                      </CardHeader>
                      <CardContent className="p-0">
                        <div className="max-h-[300px] overflow-auto [&_[data-slot=table-container]]:overflow-visible">
                          <Table>
                            <TableHeader className="sticky top-0 z-10 bg-card shadow-[inset_0_-1px_0_hsl(var(--border))]">
                              <TableRow>
                                <SortableHead label="Strategy Driver" sortKey="strategy" sort={btStrategySort} onSort={(k, d) => setBtStrategySort((p) => toggleSort(p, k, d))} />
                                <SortableHead label="Signals" sortKey="signals" sort={btStrategySort} onSort={(k, d) => setBtStrategySort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                                <SortableHead label="Stop → Rec %" sortKey="stop_rec" sort={btStrategySort} onSort={(k, d) => setBtStrategySort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                                <SortableHead label="+5d Win / Avg" sortKey="wr_5d" sort={btStrategySort} onSort={(k, d) => setBtStrategySort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                                <SortableHead label="+10d Win / Avg" sortKey="wr_10d" sort={btStrategySort} onSort={(k, d) => setBtStrategySort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                                <SortableHead label="+15d Win / Avg" sortKey="wr_15d" sort={btStrategySort} onSort={(k, d) => setBtStrategySort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                                <SortableHead label="+30d Win / Avg" sortKey="wr_30d" sort={btStrategySort} onSort={(k, d) => setBtStrategySort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              </TableRow>
                            </TableHeader>
                            <TableBody>
                              {sortedStrats.map((s) => (
                                <TableRow key={s.strategy}>
                                  <TableCell className="font-medium text-xs">
                                    <div>{s.strategy}</div>
                                    <div className="text-[10px] text-muted-foreground font-mono">
                                      Dip {s.avg_dip_pct != null ? `${s.avg_dip_pct}%` : "—"} → Peak {s.avg_peak_pct != null ? `+${s.avg_peak_pct}%` : "—"}
                                    </div>
                                  </TableCell>
                                  <TableCell className="text-right text-xs">{s.signals}</TableCell>
                                  <TableCell className="text-right text-xs font-mono">
                                    {s.stop_hits > 0 ? (
                                      <span className={s.stop_recovery_rate >= 50 ? "text-emerald-500 font-semibold" : "text-amber-500"}>
                                        {s.stop_recovery_rate}% ({s.recovered_after_stop}/{s.stop_hits})
                                      </span>
                                    ) : (
                                      <span className="text-muted-foreground">—</span>
                                    )}
                                  </TableCell>
                                  {(
                                    [
                                      [s.win_rate_5d, s.avg_return_5d],
                                      [s.win_rate_10d, s.avg_return_10d],
                                      [s.win_rate_15d, s.avg_return_15d],
                                      [s.win_rate_30d, s.avg_return_30d],
                                    ] as Array<[number | null, number | null]>
                                  ).map(([wr, avg], idx) => (
                                    <TableCell key={idx} className="text-right text-xs">
                                      {wr == null || avg == null ? (
                                        <span className="text-muted-foreground">—</span>
                                      ) : (
                                        <>
                                          <span className={`font-semibold ${wr >= 55 ? "text-green-600" : wr < 45 ? "text-red-600" : ""}`}>
                                            {wr}%
                                          </span>
                                          <span className={`ml-1.5 ${avg >= 0 ? "text-green-600" : "text-red-600"}`}>
                                            ({avg >= 0 ? "+" : ""}{avg}%)
                                          </span>
                                        </>
                                      )}
                                    </TableCell>
                                  ))}
                                </TableRow>
                              ))}
                            </TableBody>
                          </Table>
                        </div>
                      </CardContent>
                    </Card>
                  );
                })()}

                {/* By Stock: Optimal Hold Window & Swing Path */}
                {bt_result.by_ticker && bt_result.by_ticker.length > 0 && (() => {
                  const sortedTickers = sortRows(bt_result.by_ticker, btTickerSort, (t, key) => {
                    switch (key) {
                      case "ticker": return t.ticker;
                      case "signals": return t.signals;
                      case "best_horizon": return t.best_win_rate ?? 0;
                      case "avg_10d": return t.avg_10d;
                      case "avg_15d": return t.avg_15d;
                      case "avg_30d": return t.avg_30d;
                      case "avg_dip": return t.avg_dip_pct;
                      case "avg_peak": return t.avg_peak_pct;
                      case "sl_pct": return t.suggested_sl_pct;
                      default: return null;
                    }
                  });
                  return (
                    <Card>
                      <CardHeader className="pb-2">
                        <div className="flex items-center justify-between flex-wrap gap-2">
                          <CardTitle className="text-sm flex items-center gap-2 flex-wrap">
                            <Target className="h-4 w-4 text-primary" />
                            By Stock: Optimal Hold &amp; Swing Path ({bt_result.by_ticker.length} stocks)
                            <span className="text-xs font-normal text-muted-foreground">
                              Click any stock row to inspect all its trades below
                            </span>
                          </CardTitle>
                          {btTickerSort && (
                            <Button
                              type="button"
                              size="sm"
                              variant="ghost"
                              className="h-6 px-2 text-[11px] font-mono text-muted-foreground"
                              onClick={() => setBtTickerSort(null)}
                            >
                              Clear Sort
                            </Button>
                          )}
                        </div>
                      </CardHeader>
                      <CardContent className="p-0">
                        <div className="max-h-[340px] overflow-auto [&_[data-slot=table-container]]:overflow-visible">
                          <Table>
                            <TableHeader className="sticky top-0 z-10 bg-card shadow-[inset_0_-1px_0_hsl(var(--border))]">
                              <TableRow>
                                <SortableHead label="Ticker" sortKey="ticker" sort={btTickerSort} onSort={(k, d) => setBtTickerSort((p) => toggleSort(p, k, d))} />
                                <SortableHead label="Signals" sortKey="signals" sort={btTickerSort} onSort={(k, d) => setBtTickerSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                                <SortableHead label="Best Hold" sortKey="best_horizon" sort={btTickerSort} onSort={(k, d) => setBtTickerSort((p) => toggleSort(p, k, d))} align="center" defaultDir="desc" />
                                <SortableHead label="Avg Dip (Bar)" sortKey="avg_dip" sort={btTickerSort} onSort={(k, d) => setBtTickerSort((p) => toggleSort(p, k, d))} align="right" defaultDir="asc" />
                                <SortableHead label="Avg Peak (Bar)" sortKey="avg_peak" sort={btTickerSort} onSort={(k, d) => setBtTickerSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                                <SortableHead label="+10d" sortKey="avg_10d" sort={btTickerSort} onSort={(k, d) => setBtTickerSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                                <SortableHead label="+15d" sortKey="avg_15d" sort={btTickerSort} onSort={(k, d) => setBtTickerSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                                <SortableHead label="+30d" sortKey="avg_30d" sort={btTickerSort} onSort={(k, d) => setBtTickerSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                                <SortableHead label="SL Buffer" sortKey="sl_pct" sort={btTickerSort} onSort={(k, d) => setBtTickerSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                                <TableHead>Top Drivers</TableHead>
                              </TableRow>
                            </TableHeader>
                            <TableBody>
                              {sortedTickers.map((t) => {
                                const isFiltered = bt_tickerSearch.trim().toUpperCase() === t.ticker.toUpperCase();
                                return (
                                  <TableRow
                                    key={t.ticker}
                                    className={`cursor-pointer hover:bg-muted/50 ${isFiltered ? "bg-primary/10" : ""}`}
                                    onClick={() => {
                                      if (isFiltered) {
                                        setBtTickerSearch("");
                                      } else {
                                        setBtTickerSearch(t.ticker);
                                        setShowAdvancedBtTables(true);
                                      }
                                    }}
                                  >
                                    <TableCell className="font-semibold text-xs">
                                      <div>{t.ticker}</div>
                                      {t.recovered_after_stop > 0 && (
                                        <span className="text-[10px] font-mono text-amber-400">
                                          {t.recovered_after_stop}/{t.stop_hits} stop→win
                                        </span>
                                      )}
                                    </TableCell>
                                    <TableCell className="text-right text-xs">{t.signals}</TableCell>
                                    <TableCell className="text-center text-xs">
                                      {t.best_horizon ? (
                                        <Badge variant="outline" className="text-[10px] font-mono border-primary/40 text-primary">
                                          {t.best_horizon} · {t.best_win_rate}%
                                        </Badge>
                                      ) : (
                                        <span className="text-muted-foreground">—</span>
                                      )}
                                    </TableCell>
                                    <TableCell className="text-right text-xs font-mono text-rose-500">
                                      {t.avg_dip_pct != null ? `${t.avg_dip_pct}%` : "—"}
                                      {t.avg_dip_bar != null ? ` (${t.avg_dip_bar}${barUnit})` : ""}
                                    </TableCell>
                                    <TableCell className="text-right text-xs font-mono text-emerald-500">
                                      {t.avg_peak_pct != null ? `+${t.avg_peak_pct}%` : "—"}
                                      {t.avg_peak_bar != null ? ` (${t.avg_peak_bar}${barUnit})` : ""}
                                    </TableCell>
                                    <TableCell className="text-right text-xs"><PnLCell value={t.avg_10d} /></TableCell>
                                    <TableCell className="text-right text-xs"><PnLCell value={t.avg_15d} /></TableCell>
                                    <TableCell className="text-right text-xs"><PnLCell value={t.avg_30d} /></TableCell>
                                    <TableCell className="text-right text-xs font-mono text-amber-400">
                                      {t.suggested_sl_pct != null ? `-${t.suggested_sl_pct}%` : "—"}
                                    </TableCell>
                                    <TableCell className="text-[11px] text-muted-foreground max-w-[200px] truncate" title={(t.top_reasons || []).join(", ")}>
                                      {(t.top_reasons || []).slice(0, 2).join(" · ") || "—"}
                                    </TableCell>
                                  </TableRow>
                                );
                              })}
                            </TableBody>
                          </Table>
                        </div>
                      </CardContent>
                    </Card>
                  );
                })()}

                {/* Progressive Disclosure Toggle for Detailed Dates & Trade-by-Trade Rows */}
                <div className="flex items-center justify-between rounded-xl border border-border bg-card px-4 py-2.5">
                  <div>
                    <p className="text-xs sm:text-sm font-semibold">
                      Detailed Signal Dates, Trade-by-Trade Ledger &amp; CSV Export
                    </p>
                    <p className="text-[11px] text-muted-foreground">
                      {allRows.length} individual historical signals across {availableDates.length} {isIntradayRun ? "bars" : "dates"}
                    </p>
                  </div>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="h-7 text-xs"
                    onClick={() => setShowAdvancedBtTables((v) => !v)}
                  >
                    {showAdvancedBtTables ? "Hide Detailed Tables" : "Inspect Individual Signals & Export CSV"}
                  </Button>
                </div>

                {/* Per-date / per-bar breakdown */}
                {showAdvancedBtTables && bt_result.by_date && bt_result.by_date.length > 0 && (
                  <Card>
                    <CardHeader className="pb-2">
                      <div className="flex items-center justify-between flex-wrap gap-2">
                        <CardTitle className="text-sm flex items-center gap-2 flex-wrap">
                          <Calendar className="h-4 w-4" />
                          By Signal {isIntradayRun ? "Bar" : "Date"} ({filteredByDate.length}
                          {filteredByDate.length !== bt_result.by_date.length ? ` of ${bt_result.by_date.length}` : ""}{" "}
                          {isIntradayRun ? "bars" : "dates"})
                          <span className="text-xs font-normal text-muted-foreground">
                            Click any {isIntradayRun ? "bar" : "date"} to inspect its signals at +15d &amp; +30d
                          </span>
                        </CardTitle>
                        <div className="flex items-center gap-2 flex-wrap">
                          <select
                            aria-label="Filter dates by signal date"
                            value={bt_selectedDate}
                            onChange={(e) => setBtSelectedDate(e.target.value)}
                            className="h-8 rounded-md border border-input bg-background px-2 text-xs"
                          >
                            <option value="ALL">All {isIntradayRun ? "bars" : "dates"} ({availableDates.length})</option>
                            {availableDates.map((dt) => (
                              <option key={dt} value={dt}>{dt}</option>
                            ))}
                          </select>
                          <select
                            aria-label="Filter dates by signal type"
                            value={bt_signalFilter}
                            onChange={(e) => setBtSignalFilter(e.target.value)}
                            className="h-8 rounded-md border border-input bg-background px-2 text-xs"
                          >
                            <option value="ALL">All signals</option>
                            <option value="STRONG BUY">STRONG BUY</option>
                            <option value="BUY">BUY</option>
                            <option value="SELL">SELL</option>
                            <option value="STRONG SELL">STRONG SELL</option>
                          </select>
                          <div className="relative">
                            <Search className="h-3 w-3 absolute left-2 top-2.5 text-muted-foreground" />
                            <Input
                              value={bt_tickerSearch}
                              onChange={(e) => setBtTickerSearch(e.target.value)}
                              placeholder="Ticker..."
                              className="h-8 w-28 pl-6 text-xs"
                            />
                          </div>
                          <Button
                            size="sm"
                            variant="outline"
                            className="h-8 text-xs"
                            onClick={() => handleExportByDateCsv(sortedByDate)}
                            disabled={sortedByDate.length === 0}
                          >
                            <Download className="h-3 w-3 mr-1" />CSV
                          </Button>
                          {btDateSort && (
                            <Button
                              size="sm"
                              variant="ghost"
                              className="h-8 text-xs font-mono text-muted-foreground"
                              onClick={() => setBtDateSort(null)}
                            >
                              Clear Sort
                            </Button>
                          )}
                          {hasActiveFilter && (
                            <Button
                              size="sm"
                              variant="ghost"
                              className="h-8 text-xs"
                              onClick={() => {
                                setBtSelectedDate("ALL");
                                setBtSignalFilter("ALL");
                                setBtTickerSearch("");
                              }}
                            >
                              Reset
                            </Button>
                          )}
                        </div>
                      </div>
                    </CardHeader>
                    <CardContent className="p-0">
                      <div className="max-h-[280px] overflow-auto [&_[data-slot=table-container]]:overflow-visible">
                        <Table>
                          <TableHeader className="sticky top-0 z-10 bg-card shadow-[inset_0_-1px_0_hsl(var(--border))]">
                            <TableRow>
                              <SortableHead label={isIntradayRun ? "Signal Bar" : "Signal Date"} sortKey="trade_date" sort={btDateSort} onSort={(k, d) => setBtDateSort((p) => toggleSort(p, k, d))} defaultDir="desc" />
                              <SortableHead label="Signals" sortKey="signals" sort={btDateSort} onSort={(k, d) => setBtDateSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="Bull / Bear" sortKey="bull_bear" sort={btDateSort} onSort={(k, d) => setBtDateSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="+5d Win / Avg" sortKey="wr_5d" sort={btDateSort} onSort={(k, d) => setBtDateSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="+10d Win / Avg" sortKey="wr_10d" sort={btDateSort} onSort={(k, d) => setBtDateSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="+15d Win / Avg" sortKey="wr_15d" sort={btDateSort} onSort={(k, d) => setBtDateSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="+30d Win / Avg" sortKey="wr_30d" sort={btDateSort} onSort={(k, d) => setBtDateSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                            </TableRow>
                          </TableHeader>
                          <TableBody>
                            {sortedByDate.length === 0 ? (
                              <TableRow>
                                <TableCell colSpan={7} className="text-center py-6 text-xs text-muted-foreground">
                                  No signal {isIntradayRun ? "bars" : "dates"} match the selected filters.
                                </TableCell>
                              </TableRow>
                            ) : (
                              sortedByDate.map((d) => {
                                const isSelected = bt_selectedDate === d.trade_date;
                                return (
                                  <TableRow
                                    key={d.trade_date}
                                    className={`cursor-pointer hover:bg-muted/50 ${isSelected ? "bg-primary/10" : ""}`}
                                    onClick={() => setBtSelectedDate(isSelected ? "ALL" : d.trade_date)}
                                  >
                                    <TableCell className="font-mono text-xs font-medium">{d.trade_date}</TableCell>
                                    <TableCell className="text-right text-xs">{d.signals}</TableCell>
                                    <TableCell className="text-right text-xs">
                                      <span className="text-green-600">{d.bullish}</span> /{" "}
                                      <span className="text-red-600">{d.bearish}</span>
                                    </TableCell>
                                    {(
                                      [
                                        [d.win_rate_5d, d.avg_return_5d],
                                        [d.win_rate_10d, d.avg_return_10d],
                                        [d.win_rate_15d, d.avg_return_15d],
                                        [d.win_rate_30d, d.avg_return_30d],
                                      ] as Array<[number | null, number | null]>
                                    ).map(([wr, avg], idx) => (
                                      <TableCell key={idx} className="text-right text-xs">
                                        {wr == null || avg == null ? (
                                          <span className="text-muted-foreground">—</span>
                                        ) : (
                                          <>
                                            <span className={`font-semibold ${wr >= 55 ? "text-green-600" : wr < 45 ? "text-red-600" : ""}`}>
                                              {wr}%
                                            </span>
                                            <span className={`ml-1.5 ${avg >= 0 ? "text-green-600" : "text-red-600"}`}>
                                              ({avg >= 0 ? "+" : ""}{avg}%)
                                            </span>
                                          </>
                                        )}
                                      </TableCell>
                                    ))}
                                  </TableRow>
                                );
                              })
                            )}
                          </TableBody>
                        </Table>
                      </div>
                    </CardContent>
                  </Card>
                )}

                {/* Trade details */}
                {showAdvancedBtTables && bt_result.rows && (
                  <Card>
                    <CardHeader className="pb-2">
                      <div className="flex items-center justify-between flex-wrap gap-2">
                        <div className="flex items-center gap-2 flex-wrap">
                          <CardTitle className="text-sm">
                            Actionable Signals ({sortedRows.length}{sortedRows.length !== allRows.length ? ` of ${allRows.length}` : ""} non-HOLD)
                          </CardTitle>
                          {btRowsSort && (
                            <Button
                              type="button"
                              size="sm"
                              variant="ghost"
                              className="h-6 px-2 text-[11px] font-mono text-primary"
                              onClick={() => setBtRowsSort(null)}
                            >
                              Sorted: {btRowsSort.key} ({btRowsSort.dir === "asc" ? "↑" : "↓"}) · Clear
                            </Button>
                          )}
                        </div>
                        <div className="flex items-center gap-2 flex-wrap">
                          <select
                            aria-label="Filter by signal date"
                            value={bt_selectedDate}
                            onChange={(e) => setBtSelectedDate(e.target.value)}
                            className="h-8 rounded-md border border-input bg-background px-2 text-xs"
                          >
                            <option value="ALL">All {isIntradayRun ? "bars" : "dates"} ({availableDates.length})</option>
                            {availableDates.map((dt) => (
                              <option key={dt} value={dt}>{dt}</option>
                            ))}
                          </select>
                          <select
                            aria-label="Filter by signal type"
                            value={bt_signalFilter}
                            onChange={(e) => setBtSignalFilter(e.target.value)}
                            className="h-8 rounded-md border border-input bg-background px-2 text-xs"
                          >
                            <option value="ALL">All signals</option>
                            <option value="STRONG BUY">STRONG BUY</option>
                            <option value="BUY">BUY</option>
                            <option value="SELL">SELL</option>
                            <option value="STRONG SELL">STRONG SELL</option>
                          </select>
                          <div className="relative">
                            <Search className="h-3 w-3 absolute left-2 top-2.5 text-muted-foreground" />
                            <Input
                              value={bt_tickerSearch}
                              onChange={(e) => setBtTickerSearch(e.target.value)}
                              placeholder="Ticker..."
                              className="h-8 w-28 pl-6 text-xs"
                            />
                          </div>
                          <Button
                            size="sm"
                            variant="outline"
                            className="h-8 text-xs"
                            onClick={() => handleExportCsv(sortedRows)}
                            disabled={sortedRows.length === 0}
                          >
                            <Download className="h-3 w-3 mr-1" />CSV
                          </Button>
                        </div>
                      </div>
                    </CardHeader>
                    <CardContent className="p-0">
                      <div className={`${bt_showAllRows ? "max-h-[680px]" : "max-h-[440px]"} overflow-auto [&_[data-slot=table-container]]:overflow-visible`}>
                        <Table>
                          <TableHeader className="sticky top-0 z-10 bg-card shadow-[inset_0_-1px_0_hsl(var(--border))]">
                            <TableRow>
                              <SortableHead label={isIntradayRun ? "Bar Time" : "Date"} sortKey="trade_date" sort={btRowsSort} onSort={(k, d) => setBtRowsSort((p) => toggleSort(p, k, d))} defaultDir="desc" />
                              <SortableHead label="Ticker" sortKey="ticker" sort={btRowsSort} onSort={(k, d) => setBtRowsSort((p) => toggleSort(p, k, d))} />
                              <SortableHead label="Signal" sortKey="signal" sort={btRowsSort} onSort={(k, d) => setBtRowsSort((p) => toggleSort(p, k, d))} defaultDir="desc" />
                              <SortableHead label="Score" sortKey="score" sort={btRowsSort} onSort={(k, d) => setBtRowsSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="Entry" sortKey="entry_price" sort={btRowsSort} onSort={(k, d) => setBtRowsSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="SL" sortKey="stop_loss" sort={btRowsSort} onSort={(k, d) => setBtRowsSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="T1" sortKey="target_1" sort={btRowsSort} onSort={(k, d) => setBtRowsSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="T2" sortKey="target_2" sort={btRowsSort} onSort={(k, d) => setBtRowsSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="Outcome" sortKey="outcome" sort={btRowsSort} onSort={(k, d) => setBtRowsSort((p) => toggleSort(p, k, d))} align="center" defaultDir="desc" />
                              <SortableHead label="Dip → Peak" sortKey="dip_peak" sort={btRowsSort} onSort={(k, d) => setBtRowsSort((p) => toggleSort(p, k, d))} align="center" defaultDir="desc" />
                              <TableHead>Why</TableHead>
                              <SortableHead label="+1d" sortKey="return_1d" sort={btRowsSort} onSort={(k, d) => setBtRowsSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="+3d" sortKey="return_3d" sort={btRowsSort} onSort={(k, d) => setBtRowsSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="+5d" sortKey="return_5d" sort={btRowsSort} onSort={(k, d) => setBtRowsSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="+10d" sortKey="return_10d" sort={btRowsSort} onSort={(k, d) => setBtRowsSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="+15d" sortKey="return_15d" sort={btRowsSort} onSort={(k, d) => setBtRowsSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="+30d" sortKey="return_30d" sort={btRowsSort} onSort={(k, d) => setBtRowsSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <TableHead className="text-right">Bars</TableHead>
                            </TableRow>
                          </TableHeader>
                          <TableBody>
                            {visibleRows.length === 0 ? (
                              <TableRow>
                                <TableCell colSpan={18} className="text-center py-6 text-xs text-muted-foreground">
                                  No signals match the selected filters.
                                </TableCell>
                              </TableRow>
                            ) : visibleRows.map((r, i) => {
                              const outcome = r.trade_outcome;
                              const recoveredAfterStop =
                                outcome === "STOP_HIT" &&
                                [r.return_10d, r.return_15d, r.return_30d].some((v) => v != null && v > 0);
                              const outcomeBadge =
                                outcome === "T2_HIT"
                                  ? "bg-emerald-500/15 text-emerald-500 border-emerald-500/30"
                                  : outcome === "T1_HIT"
                                  ? "bg-green-500/15 text-green-500 border-green-500/30"
                                  : outcome === "STOP_HIT"
                                  ? "bg-rose-500/15 text-rose-500 border-rose-500/30"
                                  : "bg-muted text-muted-foreground border-border";
                              const outcomeText =
                                outcome === "T2_HIT"
                                  ? "T2 HIT"
                                  : outcome === "T1_HIT"
                                  ? "T1 HIT"
                                  : outcome === "STOP_HIT"
                                  ? "STOP"
                                  : outcome === "EXPIRED"
                                  ? "EXP"
                                  : null;
                              const dipVal = r.trough_pct ?? r.max_adverse_pct;
                              const peakVal = r.peak_pct ?? r.max_favorable_pct;
                              const outcomeTooltip = [
                                r.bars_to_outcome != null ? `Resolved in ${r.bars_to_outcome}${barUnit}` : null,
                                peakVal != null
                                  ? `Peak: +${peakVal}%${r.peak_bar != null ? ` @${r.peak_bar}${barUnit}` : ""}`
                                  : null,
                                dipVal != null
                                  ? `Dip: ${dipVal}%${r.trough_bar != null ? ` @${r.trough_bar}${barUnit}` : ""}`
                                  : null,
                                r.recovery_bar != null ? `Recovered @${r.recovery_bar}${barUnit}` : null,
                              ]
                                .filter(Boolean)
                                .join(" · ");
                              const sigList = Array.isArray(r.triggered_signals) ? r.triggered_signals : [];
                              const sortedSigs = [...sigList].sort(
                                (a, b) => Math.abs(b.weight ?? 0) - Math.abs(a.weight ?? 0)
                              );
                              const whyTitle = sortedSigs
                                .map((s) => `${s.type}${s.value ? `: ${s.value}` : ""}`)
                                .join(" | ");
                              return (
                                <TableRow key={`${r.trade_date}-${r.ticker}-${i}`}>
                                  <TableCell className="text-xs font-mono whitespace-nowrap">{r.trade_date}</TableCell>
                                  <TableCell className="font-medium">{r.ticker}</TableCell>
                                  <TableCell>
                                    <CanonicalSignalBadge direction={r.signal} size="xs" />
                                  </TableCell>
                                  <TableCell className="text-right text-xs">{r.score}</TableCell>
                                  <TableCell className="text-right text-xs font-mono">₹{r.entry_price}</TableCell>
                                  <TableCell className="text-right text-xs font-mono text-rose-500">
                                    <div>{r.stop_loss != null ? `₹${r.stop_loss}` : "—"}</div>
                                    {(r.sl_source || (r.ob_bot != null && r.ob_top != null)) && (
                                      <div className="text-[9px] text-muted-foreground leading-tight mt-0.5">
                                        {r.sl_source === "OB_0.5ATR" ? (
                                          <span className="text-sky-500 font-semibold">OB 0.5×ATR</span>
                                        ) : r.sl_source ? (
                                          <span>{r.sl_source}</span>
                                        ) : null}
                                        {r.ob_bot != null && r.ob_top != null && (
                                          <span
                                            className="block"
                                            title={`OB ${r.ob_status || ""} Q${r.ob_quality ?? "-"}`}
                                          >
                                            OB ₹{r.ob_bot}–{r.ob_top}
                                          </span>
                                        )}
                                      </div>
                                    )}
                                  </TableCell>
                                  <TableCell className="text-right text-xs font-mono text-emerald-500">
                                    {r.target_1 != null ? `₹${r.target_1}` : "—"}
                                  </TableCell>
                                  <TableCell className="text-right text-xs font-mono text-emerald-500">
                                    {r.target_2 != null ? `₹${r.target_2}` : "—"}
                                  </TableCell>
                                  <TableCell className="text-center text-xs" title={outcomeTooltip || undefined}>
                                    {outcomeText ? (
                                      <div className="inline-flex flex-col items-center gap-0.5">
                                        <Badge variant="outline" className={`text-[10px] px-1.5 py-0 font-mono ${outcomeBadge}`}>
                                          {outcomeText}
                                          {r.bars_to_outcome != null ? ` ${r.bars_to_outcome}${barUnit}` : ""}
                                        </Badge>
                                        {recoveredAfterStop && (
                                          <Badge
                                            variant="outline"
                                            className="text-[9px] px-1 py-0 font-mono bg-emerald-500/15 text-emerald-500 border-emerald-500/30"
                                          >
                                            RECOVERED
                                          </Badge>
                                        )}
                                      </div>
                                    ) : (
                                      <span className="text-muted-foreground">—</span>
                                    )}
                                  </TableCell>
                                  <TableCell className="text-center text-[11px] font-mono whitespace-nowrap" title={outcomeTooltip || undefined}>
                                    {dipVal != null || peakVal != null ? (
                                      <div className="inline-flex flex-col items-center leading-tight">
                                        <div>
                                          <span className="text-rose-400">
                                            {dipVal != null ? `${dipVal}%` : "—"}
                                            {r.trough_bar != null ? `(${r.trough_bar}${barUnit})` : ""}
                                          </span>
                                          <span className="text-muted-foreground mx-1">→</span>
                                          <span className="text-emerald-400">
                                            {peakVal != null ? `+${peakVal}%` : "—"}
                                            {r.peak_bar != null ? `(${r.peak_bar}${barUnit})` : ""}
                                          </span>
                                        </div>
                                        {r.recovery_bar != null && (
                                          <span className="text-[9px] text-amber-400">
                                            Rec {r.recovery_bar}{barUnit}
                                          </span>
                                        )}
                                      </div>
                                    ) : (
                                      <span className="text-muted-foreground">—</span>
                                    )}
                                  </TableCell>
                                  <TableCell className="text-xs max-w-[160px]" title={whyTitle || undefined}>
                                    {sortedSigs.length > 0 ? (
                                      <div className="flex flex-wrap gap-1">
                                        {sortedSigs.slice(0, 2).map((s, idx) => (
                                          <Badge
                                            key={idx}
                                            variant="outline"
                                            className="text-[9px] px-1 py-0 font-normal truncate max-w-[140px]"
                                          >
                                            {s.type}
                                          </Badge>
                                        ))}
                                        {sortedSigs.length > 2 && (
                                          <span className="text-[9px] text-muted-foreground font-mono">
                                            +{sortedSigs.length - 2}
                                          </span>
                                        )}
                                      </div>
                                    ) : (
                                      <span className="text-muted-foreground">—</span>
                                    )}
                                  </TableCell>
                                  <TableCell className="text-right text-xs"><PnLCell value={r.return_1d} /></TableCell>
                                  <TableCell className="text-right text-xs"><PnLCell value={r.return_3d} /></TableCell>
                                  <TableCell className="text-right text-xs"><PnLCell value={r.return_5d} /></TableCell>
                                  <TableCell className="text-right text-xs"><PnLCell value={r.return_10d} /></TableCell>
                                  <TableCell className="text-right text-xs"><PnLCell value={r.return_15d} /></TableCell>
                                  <TableCell className="text-right text-xs"><PnLCell value={r.return_30d} /></TableCell>
                                  <TableCell className="text-right">
                                    <Button
                                      type="button"
                                      size="sm"
                                      variant="ghost"
                                      className="h-6 w-6 p-0"
                                      title="Inspect 2H / 4H / 1D bars & SL/T1/T2 lines"
                                      onClick={() =>
                                        setChartModal({
                                          symbol: r.ticker,
                                          interval: r.interval || bt_result.interval || "1d",
                                          subtitle: `${r.trade_date} · ${r.signal} @ ₹${r.entry_price}`,
                                          tradePlan: {
                                            entry: r.entry_price,
                                            stopLoss: r.stop_loss,
                                            target1: r.target_1,
                                            target2: r.target_2,
                                          },
                                        })
                                      }
                                    >
                                      <CandlestickChart className="h-3.5 w-3.5" />
                                    </Button>
                                  </TableCell>
                                </TableRow>
                              );
                            })}
                          </TableBody>
                        </Table>
                      </div>
                      {sortedRows.length > 200 && (
                        <div className="px-3 py-2 border-t bg-muted/20 flex items-center justify-between gap-2 text-xs">
                          <span className="text-muted-foreground font-mono">
                            Showing {visibleRows.length} of {sortedRows.length} signals
                          </span>
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            className="h-7 text-xs"
                            onClick={() => setBtShowAllRows((prev) => !prev)}
                          >
                            {bt_showAllRows ? "Collapse to 200" : `Show all ${sortedRows.length} signals`}
                          </Button>
                        </div>
                      )}
                    </CardContent>
                  </Card>
                )}
              </>
            );
          })()}

          {/* Past runs */}
          {bt_history.length > 0 && (() => {
            const sortedHistory = sortRows(bt_history, btHistorySort, (h, key) => {
              const t1Pct =
                h.plan_total && h.plan_total > 0 && h.t1_hits != null
                  ? Math.round((h.t1_hits / h.plan_total) * 1000) / 10
                  : null;
              switch (key) {
                case "run_id": return h.run_id;
                case "interval": return (h.interval || "1d").toUpperCase();
                case "window": return h.start_date || h.trade_date;
                case "signals": return h.signals;
                case "t1_pct": return t1Pct;
                case "avg_5d": return h.avg_return_5d;
                case "avg_15d": return h.avg_return_15d;
                case "avg_30d": return h.avg_return_30d;
                case "created_at": return h.created_at;
                default: return null;
              }
            });
            return (
              <Card>
                <CardHeader className="pb-2">
                  <div className="flex items-center justify-between gap-2 flex-wrap">
                    <CardTitle className="text-sm flex items-center gap-2">
                      <BarChart3 className="h-4 w-4" /> Past Backtest Runs ({bt_history.length})
                    </CardTitle>
                    {btHistorySort && (
                      <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        className="h-7 text-xs font-mono text-muted-foreground"
                        onClick={() => setBtHistorySort(null)}
                      >
                        Sorted: {btHistorySort.key} ({btHistorySort.dir === "asc" ? "↑" : "↓"}) · Clear
                      </Button>
                    )}
                  </div>
                </CardHeader>
                <CardContent className="p-0">
                  <div className="max-h-[360px] overflow-auto [&_[data-slot=table-container]]:overflow-visible">
                    <Table>
                      <TableHeader className="sticky top-0 z-10 bg-card shadow-[inset_0_-1px_0_hsl(var(--border))]">
                        <TableRow>
                          <SortableHead label="Run ID" sortKey="run_id" sort={btHistorySort} onSort={(k, d) => setBtHistorySort((p) => toggleSort(p, k, d))} />
                          <SortableHead label="TF" sortKey="interval" sort={btHistorySort} onSort={(k, d) => setBtHistorySort((p) => toggleSort(p, k, d))} />
                          <SortableHead label="Signal Window" sortKey="window" sort={btHistorySort} onSort={(k, d) => setBtHistorySort((p) => toggleSort(p, k, d))} defaultDir="desc" />
                          <SortableHead label="Signals" sortKey="signals" sort={btHistorySort} onSort={(k, d) => setBtHistorySort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                          <SortableHead label="T1 Hit %" sortKey="t1_pct" sort={btHistorySort} onSort={(k, d) => setBtHistorySort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                          <SortableHead label="+5 Avg" sortKey="avg_5d" sort={btHistorySort} onSort={(k, d) => setBtHistorySort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                          <SortableHead label="+15 Avg" sortKey="avg_15d" sort={btHistorySort} onSort={(k, d) => setBtHistorySort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                          <SortableHead label="+30 Avg" sortKey="avg_30d" sort={btHistorySort} onSort={(k, d) => setBtHistorySort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                          <SortableHead label="Created" sortKey="created_at" sort={btHistorySort} onSort={(k, d) => setBtHistorySort((p) => toggleSort(p, k, d))} defaultDir="desc" />
                          <TableHead></TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {sortedHistory.map((h) => {
                          const t1Pct =
                            h.plan_total && h.plan_total > 0 && h.t1_hits != null
                              ? Math.round((h.t1_hits / h.plan_total) * 1000) / 10
                              : null;
                          return (
                            <TableRow key={h.run_id}>
                              <TableCell className="font-mono text-xs">{h.run_id}</TableCell>
                              <TableCell>
                                <Badge variant="outline" className="font-mono text-[10px] px-1.5 py-0 uppercase">
                                  {(h.interval || "1d").toUpperCase()}
                                </Badge>
                              </TableCell>
                              <TableCell className="text-xs font-mono">
                                {h.start_date && h.end_date ? `${h.start_date} → ${h.end_date}` : h.trade_date}
                              </TableCell>
                              <TableCell className="text-right">{h.signals}</TableCell>
                              <TableCell className={`text-right text-xs font-mono ${t1Pct == null ? "text-muted-foreground" : t1Pct >= 50 ? "text-emerald-500 font-semibold" : "text-amber-500"}`}>
                                {t1Pct == null ? "—" : `${t1Pct}%`}
                              </TableCell>
                              <TableCell className={`text-right text-xs ${h.avg_return_5d == null ? "text-muted-foreground" : h.avg_return_5d >= 0 ? "text-green-600" : "text-red-600"}`}>
                                {h.avg_return_5d == null ? "—" : `${h.avg_return_5d >= 0 ? "+" : ""}${h.avg_return_5d.toFixed(2)}%`}
                              </TableCell>
                              <TableCell className={`text-right text-xs ${h.avg_return_15d == null ? "text-muted-foreground" : h.avg_return_15d >= 0 ? "text-green-600" : "text-red-600"}`}>
                                {h.avg_return_15d == null ? "—" : `${h.avg_return_15d >= 0 ? "+" : ""}${h.avg_return_15d.toFixed(2)}%`}
                              </TableCell>
                              <TableCell className={`text-right text-xs ${h.avg_return_30d == null ? "text-muted-foreground" : h.avg_return_30d >= 0 ? "text-green-600" : "text-red-600"}`}>
                                {h.avg_return_30d == null ? "—" : `${h.avg_return_30d >= 0 ? "+" : ""}${h.avg_return_30d.toFixed(2)}%`}
                              </TableCell>
                              <TableCell className="text-xs text-muted-foreground">{formatISTDateTime(h.created_at)}</TableCell>
                              <TableCell>
                                <Button size="sm" variant="ghost" className="h-6" onClick={() => handleLoadHistoricalRun(h.run_id)}>
                                  View
                                </Button>
                              </TableCell>
                            </TableRow>
                          );
                        })}
                      </TableBody>
                    </Table>
                  </div>
                </CardContent>
              </Card>
            );
          })()}
        </TabsContent>

        {/* === LIVE AUTO-PAPER (FORWARD TESTING) === */}
        <TabsContent value="forward" className="space-y-4">
          <ForwardTestingPanel backtestResults={strategyResults} fallbackUniverse={strategyUniverse} />
        </TabsContent>

          {/* === 4-STRATEGY WIN RATES === */}
        <TabsContent value="strategies" className="space-y-4">
          <StrategyPerformancePanel
            results={strategyResults}
            onResults={setStrategyResults}
            universe={strategyUniverse}
            onUniverseChange={setActiveUniverse}
          />
        </TabsContent>
      </Tabs>

      <HelpSection title="How to Use Simulation" items={simulationHelp} />

      <StockChartDialog
        open={chartModal !== null}
        onOpenChange={(open) => {
          if (!open) setChartModal(null);
        }}
        symbol={chartModal?.symbol ?? null}
        defaultInterval={chartModal?.interval || "4h"}
        subtitle={chartModal?.subtitle}
        tradePlanLines={chartModal?.tradePlan}
      />
    </div>
  );
}
