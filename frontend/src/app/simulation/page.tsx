"use client";

import { Suspense, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import {
  listPaperTrades,
  refreshPaperTrades,
  getPaperTradingStats,
  deletePaperTrade,
  closePaperTrade,
  runRecommenderBacktest,
  listRecommenderBacktests,
  getRecommenderBacktestResult,
} from "@/lib/api";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { ScrollArea } from "@/components/ui/scroll-area";
import { HelpSection } from "@/components/HelpSection";
import { UniversePicker } from "@/components/UniversePicker";
import { ForwardTestingPanel } from "@/components/simulation/ForwardTestingPanel";
import {
  StrategyPerformancePanel,
  type PerformanceAllResponse,
} from "@/components/simulation/StrategyPerformancePanel";
import {
  FlaskConical,
  Loader2,
  RefreshCw,
  TrendingUp,
  TrendingDown,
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
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import { toast } from "sonner";
import { statusColors, directionBg } from "@/lib/status-colors";
import { errorMessage } from "@/lib/utils";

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
  score: number | null;
  confidence: string | null;
  success_probability: number | null;
  // Decoded from JSON by list_paper_trades(); if decoding fails the raw string is
  // left in place, so check Array.isArray before reading it as a list.
  triggered_signals: TriggeredSignal[] | string | null;
  entry_price: number;
  entry_date: string;
  entry_datetime: string;
  price_1d: number | null;
  price_3d: number | null;
  price_5d: number | null;
  price_10d: number | null;
  pnl_1d_pct: number | null;
  pnl_3d_pct: number | null;
  pnl_5d_pct: number | null;
  pnl_10d_pct: number | null;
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

type Horizon = "1d" | "3d" | "5d" | "10d";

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
  ticker: string;
  signal: RecommenderSignal;
  score: number;
  confidence: "HIGH" | "MEDIUM" | "LOW";
  success_probability: number;
  entry_price: number;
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
  created_at?: string;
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
  horizons?: Record<string, BacktestHorizonSummary>;
  by_signal: Record<string, SignalBreakdown>;
  by_date?: BacktestDateSummary[];
  rows?: RecommenderBacktestRow[];
}

// GET /api/simulation/recommender-backtest-history → list_recommender_backtest_runs() in backend/db.py
interface RecommenderBacktestRun {
  run_id: string;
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
  created_at: string;
}

const simulationHelp = [
  {
    question: "What is paper trading?",
    answer: "Paper trading is simulated trading \u2014 you open \"virtual\" positions at real market prices without using real money. The system automatically tracks what actually happened to the stock price 1, 3, 5, and 10 trading days later.\n\nThis lets you validate the recommendation engine (or your own picks) without risking capital. After 10-20 paper trades, you'll have a clear win rate and can decide if the system is worth following with real money.",
  },
  {
    question: "How to open a paper trade?",
    answer: "Three ways:\n\n1. From Top Picks (/recommendations) \u2014 click \"Track\" on any recommendation. Auto-fills signal/score/direction.\n2. From Dashboard Top Picks \u2014 same \"Track\" button on each pick.\n3. Manually from this page \u2014 enter any ticker + optional notes.\n\nEntry price = current market price when you click. The trade becomes \"active\" and prices are fetched automatically each day.",
  },
  {
    question: "What's a \"historical backtest\"?",
    answer: "Different from paper trading \u2014 this looks BACKWARD, not forward.\n\nThe system replays the recommendation engine over your chosen date range (e.g., last 1 year or YTD from Jan 1) at the cadence you pick (daily, every 5 days, etc.). For each signal fired on a historical date, we check actual forward returns +1, +3, +5, +10, +15, and +30 trading days later.\n\nClick any row in \"By Signal Date\" to inspect every stock that triggered on that exact day (like Jan 1) and see its 15d and 30d performance. Completely FREE (uses cached DhanHQ/yfinance market data, ₹0 AI cost).",
  },
  {
    question: "Which horizon should I trust?",
    answer: "Look at the win rate across 1d/3d/5d/10d/15d/30d columns:\n  \u2022 Consistent >55% across horizons = reliable signal\n  \u2022 Only works at 1d = pure momentum (noisy)\n  \u2022 Strongest at 15d-30d = positional/swing follow-through\n  \u2022 Negative across all = fade the signals (do opposite)\n\nRecent signal dates where 15 or 30 trading days haven't elapsed yet will show \"\u2014\" for those horizons.",
  },
  {
    question: "How do I use this for real decisions?",
    answer: "Workflow:\n  1. Run a 1-year historical backtest \u2014 check overall and per-date win rates at 5d/15d/30d\n  2. If >55%, start opening paper trades on every new recommendation\n  3. After 10 paper trades, compare YOUR win rate to historical\n  4. If consistent, start placing tiny real positions\n  5. Scale up slowly as confidence grows\n\nNever skip paper trading. Even with good historical backtest, your specific timing may differ. Paper trade for a month minimum before real money.",
  },
];

const signalColors: Record<string, string> = {
  "STRONG BUY": "bg-green-100 text-green-800 border-green-300 dark:bg-green-950/40 dark:text-green-300 dark:border-green-800",
  BUY: statusColors.bullish,
  SELL: statusColors.bearish,
  "STRONG SELL": "bg-red-100 text-red-800 border-red-300 dark:bg-red-950/40 dark:text-red-300 dark:border-red-800",
};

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

function PaperTradeRow({ t, onClose, onDelete }: { t: PaperTrade; onClose: (id: number) => void; onDelete: (id: number) => void }) {
  const [expanded, setExpanded] = useState(false);
  const src = sourceConfig[t.source] || sourceConfig.manual;
  const SrcIcon = src.icon;
  const hasDetails = (t.triggered_signals && Array.isArray(t.triggered_signals) && t.triggered_signals.length > 0) || t.notes || t.strategy;

  return (
    <>
      <TableRow>
        <TableCell>
          {hasDetails && (
            <button onClick={() => setExpanded(!expanded)} className="text-muted-foreground hover:text-foreground">
              {expanded ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
            </button>
          )}
        </TableCell>
        <TableCell className="text-xs">{t.entry_date}</TableCell>
        <TableCell className="font-medium">{t.ticker}</TableCell>
        <TableCell>
          <Badge variant="outline" className={`text-xs ${src.color}`}>
            <SrcIcon className="h-2.5 w-2.5 mr-1" />
            {src.label}
          </Badge>
        </TableCell>
        <TableCell>
          {t.signal && <Badge variant="outline" className={signalColors[t.signal] || ""}>{t.signal}</Badge>}
        </TableCell>
        <TableCell>
          <span className={t.direction === "LONG" ? "text-green-600" : "text-red-600"}>
            {t.direction === "LONG" ? <TrendingUp className="h-3 w-3 inline" /> : <TrendingDown className="h-3 w-3 inline" />}
          </span>
        </TableCell>
        <TableCell className="text-right text-sm">₹{t.entry_price}</TableCell>
        <TableCell className="text-right text-sm"><PnLCell value={t.pnl_1d_pct} /></TableCell>
        <TableCell className="text-right text-sm"><PnLCell value={t.pnl_3d_pct} /></TableCell>
        <TableCell className="text-right text-sm"><PnLCell value={t.pnl_5d_pct} /></TableCell>
        <TableCell className="text-right text-sm"><PnLCell value={t.pnl_10d_pct} /></TableCell>
        <TableCell>
          <Badge variant="outline" className="text-xs">
            {t.status}
          </Badge>
        </TableCell>
        <TableCell>
          <div className="flex gap-1">
            {t.status === "active" && (
              <Button size="sm" variant="ghost" className="h-6 w-6 p-0" onClick={() => onClose(t.id)} title="Close">
                <X className="h-3 w-3" />
              </Button>
            )}
            <Button size="sm" variant="ghost" className="h-6 w-6 p-0 text-red-600" onClick={() => onDelete(t.id)} title="Delete">
              <Trash2 className="h-3 w-3" />
            </Button>
          </div>
        </TableCell>
      </TableRow>

      {/* Expandable detail row */}
      {expanded && hasDetails && (
        <TableRow className="bg-muted/30">
          <TableCell colSpan={13} className="py-3">
            <div className="space-y-2 text-sm pl-6">
              {t.strategy && (
                <div>
                  <span className="text-muted-foreground">Strategy: </span>
                  <span className="font-medium">{t.strategy}</span>
                  {t.score != null && (
                    <span className="ml-3 text-muted-foreground">Score: <span className="font-mono font-medium text-foreground">{t.score >= 0 ? "+" : ""}{t.score}</span></span>
                  )}
                  {t.confidence && (
                    <Badge variant="outline" className="ml-2 text-xs">{t.confidence}</Badge>
                  )}
                  {t.success_probability != null && (
                    <span className="ml-3 text-muted-foreground">Est. success: <span className="font-semibold text-foreground">{t.success_probability}%</span></span>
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
  return new Date(Date.now() - days * 86400_000).toISOString().slice(0, 10);
}

function isoToday(): string {
  return new Date().toISOString().slice(0, 10);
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

  // Shared 4-strategy backtest results so ForwardTestingPanel shows Backtest vs Forward scorecard
  const [strategyUniverse, setStrategyUniverse] = useState("nifty50");
  const [strategyResults, setStrategyResults] = useState<PerformanceAllResponse | null>(null);

  // Historical backtest state (defaults to 1-year window)
  const [bt_universe, setBtUniverse] = useState("nifty50");
  const [bt_start, setBtStart] = useState(() => isoDaysAgo(365));
  const [bt_end, setBtEnd] = useState(() => isoToday());
  const [bt_interval, setBtInterval] = useState(5);
  const [bt_running, setBtRunning] = useState(false);
  const [bt_result, setBtResult] = useState<RecommenderBacktestResult | null>(null);
  const [bt_history, setBtHistory] = useState<RecommenderBacktestRun[]>([]);
  const [bt_selectedDate, setBtSelectedDate] = useState<string>("ALL");
  const [bt_signalFilter, setBtSignalFilter] = useState<string>("ALL");
  const [bt_tickerSearch, setBtTickerSearch] = useState<string>("");
  const [bt_showAllRows, setBtShowAllRows] = useState(false);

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
    loadPaperData();
    loadBacktestHistory();
  }, []);

  const handleRefresh = async () => {
    setRefreshing(true);
    try {
      const r = (await refreshPaperTrades()) as RefreshPaperTradesResponse;
      toast.success(`Refreshed ${r.updated} trades`);
      await loadPaperData();
    } catch (e) {
      toast.error(errorMessage(e, "Refresh failed"));
    } finally {
      setRefreshing(false);
    }
  };

  const handleDelete = async (id: number) => {
    if (!confirm("Delete this paper trade?")) return;
    await deletePaperTrade(id);
    toast.success("Deleted");
    loadPaperData();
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
    loadPaperData();
  };

  const applyRangePreset = (preset: "3M" | "6M" | "1Y" | "YTD") => {
    const today = isoToday();
    setBtEnd(today);
    if (preset === "3M") setBtStart(isoDaysAgo(90));
    else if (preset === "6M") setBtStart(isoDaysAgo(180));
    else if (preset === "1Y") setBtStart(isoDaysAgo(365));
    else setBtStart(`${today.slice(0, 4)}-01-01`);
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
      })) as RecommenderBacktestResult;
      setBtResult(result);
      const wr15 = result.win_rate_15d ?? result.horizons?.["15d"]?.win_rate ?? 0;
      const wr30 = result.win_rate_30d ?? result.horizons?.["30d"]?.win_rate ?? 0;
      toast.success(
        `Backtest complete: ${result.total_signals} signals across ${result.dates_tested ?? 0} dates (15d: ${wr15}% win, 30d: ${wr30}% win)`
      );
      loadBacktestHistory();
    } catch (e) {
      toast.error(errorMessage(e, "Backtest failed"));
    } finally {
      setBtRunning(false);
    }
  };

  const handleLoadHistoricalRun = async (runId: string) => {
    try {
      const data = (await getRecommenderBacktestResult(runId)) as RecommenderBacktestResult;
      setBtSelectedDate("ALL");
      setBtSignalFilter("ALL");
      setBtTickerSearch("");
      setBtShowAllRows(false);
      setBtResult(data);
    } catch {
      toast.error("Failed to load backtest");
    }
  };

  const handleExportCsv = (rowsToExport: RecommenderBacktestRow[]) => {
    if (!rowsToExport.length) return;
    const headers = [
      "trade_date",
      "ticker",
      "signal",
      "score",
      "confidence",
      "entry_price",
      "return_1d",
      "return_3d",
      "return_5d",
      "return_10d",
      "return_15d",
      "return_30d",
    ];
    const lines = [
      headers.join(","),
      ...rowsToExport.map((r) =>
        [
          r.trade_date,
          r.ticker,
          r.signal,
          r.score,
          r.confidence,
          r.entry_price,
          r.return_1d ?? "",
          r.return_3d ?? "",
          r.return_5d ?? "",
          r.return_10d ?? "",
          r.return_15d ?? "",
          r.return_30d ?? "",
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

  return (
    <div className="p-6 space-y-6">
      <div>
        <h1 className="text-2xl font-bold flex items-center gap-2">
          <FlaskConical className="h-6 w-6" />
          Simulation &amp; Backtest
        </h1>
        <p className="text-sm text-muted-foreground">
          Paper trading, 1-year historical signal backtest (+15d/+30d), live forward auto-paper testing, and 4-strategy win rates — ₹0 AI cost.
        </p>
      </div>

      <Tabs value={tab} onValueChange={(v) => setManualTab(normalizeSimTab(v))}>
        <TabsList className="flex-wrap h-auto">
          <TabsTrigger value="paper">Paper Trades ({trades.length})</TabsTrigger>
          <TabsTrigger value="backtest">Historical Backtest</TabsTrigger>
          <TabsTrigger value="forward">Live Auto-Paper</TabsTrigger>
          <TabsTrigger value="strategies">4-Strategy Win Rates</TabsTrigger>
        </TabsList>

        {/* === PAPER TRADING === */}
        <TabsContent value="paper" className="space-y-4">
          {/* Stats */}
          {stats && (
            <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
              <Card>
                <CardContent className="p-3 text-center">
                  <p className="text-xs text-muted-foreground">Total Trades</p>
                  <p className="text-2xl font-bold">{stats.total_trades}</p>
                  <p className="text-xs text-muted-foreground">{stats.active} active</p>
                </CardContent>
              </Card>
              {(["1d", "3d", "5d", "10d"] as const).map((h) => {
                const s = stats[`horizon_${h}` as const];
                return (
                  <Card key={h} className={s.count > 0 && s.win_rate >= 55 ? "border-green-200" : ""}>
                    <CardContent className="p-3 text-center">
                      <p className="text-xs text-muted-foreground uppercase">{h} horizon</p>
                      <p className="text-lg font-bold">{s.win_rate}% win</p>
                      <p className={`text-xs ${s.avg_return >= 0 ? "text-green-600" : "text-red-600"}`}>
                        avg {s.avg_return >= 0 ? "+" : ""}{s.avg_return}%
                      </p>
                      <p className="text-[10px] text-muted-foreground">{s.count} closed</p>
                    </CardContent>
                  </Card>
                );
              })}
            </div>
          )}

          {/* Actions */}
          <Card>
            <CardContent className="p-4 space-y-2">
              <div className="flex items-center justify-between flex-wrap gap-3">
                <div className="text-sm text-muted-foreground">
                  Open trades from <Link href="/recommendations" className="text-primary hover:underline">Top Picks</Link> or <Link href="/" className="text-primary hover:underline">Dashboard</Link>. Click Refresh to fetch latest prices.
                </div>
                <Button onClick={handleRefresh} disabled={refreshing} variant="outline" size="sm">
                  {refreshing ? <Loader2 className="h-3 w-3 animate-spin mr-1" /> : <RefreshCw className="h-3 w-3 mr-1" />}
                  Refresh Prices
                </Button>
              </div>
              <div className="text-xs text-muted-foreground bg-muted/50 p-2 rounded">
                <strong>When do columns fill in?</strong> +1d appears after 1 trading day, +3d after 3 days, etc. Trades opened today will show &quot;—&quot; until enough days have passed. Click Refresh after market close to update. Closing a trade (X) fetches the current market price as exit.
              </div>
            </CardContent>
          </Card>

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
              if (with5d.length === 0) return { strategy, count: list.length, win_rate: null, avg: null };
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

            return statsPerStrategy.length > 1 ? (
              <Card>
                <CardHeader className="pb-2">
                  <CardTitle className="text-sm">Performance by Strategy (5-day horizon)</CardTitle>
                </CardHeader>
                <CardContent className="p-0">
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Strategy</TableHead>
                        <TableHead className="text-right">Total</TableHead>
                        <TableHead className="text-right">Closed</TableHead>
                        <TableHead className="text-right">Win Rate</TableHead>
                        <TableHead className="text-right">Avg Return</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {statsPerStrategy.map((s) => (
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
          <Card>
            <CardHeader className="pb-2">
              <CardTitle className="text-sm">All Paper Trades</CardTitle>
            </CardHeader>
            <CardContent className="p-0">
              <ScrollArea className="max-h-[500px]">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead className="w-6"></TableHead>
                      <TableHead>Entry Date</TableHead>
                      <TableHead>Ticker</TableHead>
                      <TableHead>Source</TableHead>
                      <TableHead>Signal</TableHead>
                      <TableHead>Dir</TableHead>
                      <TableHead className="text-right">Entry</TableHead>
                      <TableHead className="text-right">+1d</TableHead>
                      <TableHead className="text-right">+3d</TableHead>
                      <TableHead className="text-right">+5d</TableHead>
                      <TableHead className="text-right">+10d</TableHead>
                      <TableHead>Status</TableHead>
                      <TableHead></TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {loading ? (
                      <TableRow><TableCell colSpan={13} className="text-center py-6 text-muted-foreground">Loading...</TableCell></TableRow>
                    ) : trades.length === 0 ? (
                      <TableRow>
                        <TableCell colSpan={13} className="text-center py-8 text-muted-foreground">
                          No paper trades yet. Open one from the recommendations page.
                        </TableCell>
                      </TableRow>
                    ) : trades.map((t) => (
                      <PaperTradeRow key={t.id} t={t} onClose={handleClose} onDelete={handleDelete} />
                    ))}
                  </TableBody>
                </Table>
              </ScrollArea>
            </CardContent>
          </Card>
        </TabsContent>

        {/* === HISTORICAL BACKTEST === */}
        <TabsContent value="backtest" className="space-y-4">
          <Card>
            <CardContent className="p-4 space-y-3">
              <div className="flex items-start justify-between flex-wrap gap-2">
                <div>
                  <p className="text-sm font-medium mb-1">Run Historical Backtest</p>
                  <p className="text-xs text-muted-foreground">
                    Replays the recommendation engine on past dates and measures actual outcomes +1, +3, +5, +10, +15, and +30 trading days later. FREE (cached DhanHQ/yfinance data, ₹0 AI cost).
                  </p>
                </div>
                <div className="flex items-center gap-1">
                  {(["3M", "6M", "1Y", "YTD"] as const).map((preset) => (
                    <Button
                      key={preset}
                      type="button"
                      size="sm"
                      variant="outline"
                      className="h-7 px-2.5 text-xs"
                      onClick={() => applyRangePreset(preset)}
                      disabled={bt_running}
                    >
                      {preset}
                    </Button>
                  ))}
                </div>
              </div>
              <div className="flex gap-3 items-end flex-wrap">
                <div>
                  <label className="text-xs text-muted-foreground mb-1 block">Universe</label>
                  <UniversePicker
                    variant="buttons"
                    value={bt_universe}
                    onChange={(slug) => setBtUniverse(slug)}
                    disabled={bt_running}
                  />
                </div>
                <div>
                  <label className="text-xs text-muted-foreground mb-1 block">Start Date</label>
                  <Input
                    type="date"
                    value={bt_start}
                    onChange={(e) => setBtStart(e.target.value)}
                    className="w-36 h-9 text-xs"
                    disabled={bt_running}
                  />
                </div>
                <div>
                  <label className="text-xs text-muted-foreground mb-1 block">End Date</label>
                  <Input
                    type="date"
                    value={bt_end}
                    onChange={(e) => setBtEnd(e.target.value)}
                    className="w-36 h-9 text-xs"
                    disabled={bt_running}
                  />
                </div>
                <div>
                  <label className="text-xs text-muted-foreground mb-1 block">Cadence (days)</label>
                  <div className="flex items-center gap-1">
                    <Input
                      type="number"
                      min={1}
                      max={90}
                      value={bt_interval}
                      onChange={(e) => setBtInterval(Math.max(1, Number(e.target.value) || 1))}
                      className="w-16 h-9 text-xs"
                      disabled={bt_running}
                    />
                    {[1, 5, 15, 30].map((iv) => (
                      <Button
                        key={iv}
                        type="button"
                        size="sm"
                        variant={bt_interval === iv ? "default" : "outline"}
                        className="h-9 px-2 text-xs"
                        onClick={() => setBtInterval(iv)}
                        disabled={bt_running}
                      >
                        {iv}d
                      </Button>
                    ))}
                  </div>
                </div>
                <Button onClick={handleRunBacktest} disabled={bt_running} className="h-9">
                  {bt_running ? (
                    <><Loader2 className="h-3 w-3 animate-spin mr-1" />Running...</>
                  ) : (
                    <><Play className="h-3 w-3 mr-1" />Run Backtest</>
                  )}
                </Button>
              </div>
            </CardContent>
          </Card>

          {/* Result */}
          {bt_result && (() => {
            const allRows = bt_result.rows || [];
            const availableDates = Array.from(new Set(allRows.map((r) => r.trade_date))).sort();
            const searchQ = bt_tickerSearch.trim().toUpperCase();
            const filteredRows = allRows.filter((r) => {
              if (bt_selectedDate !== "ALL" && r.trade_date !== bt_selectedDate) return false;
              if (bt_signalFilter !== "ALL" && r.signal !== bt_signalFilter) return false;
              if (searchQ && !r.ticker.toUpperCase().includes(searchQ)) return false;
              return true;
            });
            const visibleRows = bt_showAllRows ? filteredRows : filteredRows.slice(0, 200);
            const horizonKeys = ["1d", "3d", "5d", "10d", "15d", "30d"] as const;

            return (
              <>
                {/* Run meta strip */}
                <div className="flex items-center justify-between flex-wrap gap-2 text-xs text-muted-foreground px-1">
                  <div className="flex items-center gap-3 flex-wrap">
                    <span>
                      Run <span className="font-mono text-foreground">{bt_result.run_id}</span>
                    </span>
                    {bt_result.start_date && bt_result.end_date && (
                      <span>
                        Window: <strong className="text-foreground">{bt_result.start_date}</strong> to{" "}
                        <strong className="text-foreground">{bt_result.end_date}</strong>
                      </span>
                    )}
                    <span>
                      <strong className="text-foreground">{bt_result.dates_tested ?? availableDates.length}</strong> signal dates ·{" "}
                      <strong className="text-foreground">{bt_result.total_signals}</strong> signals
                    </span>
                  </div>
                </div>

                {/* Multi-horizon scorecard (+1d to +30d) */}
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

                {/* Per-signal breakdown across 5d / 10d / 15d / 30d */}
                {bt_result.by_signal && Object.keys(bt_result.by_signal).length > 0 && (
                  <Card>
                    <CardHeader className="pb-2">
                      <CardTitle className="text-sm">By Signal Type (+5d / +10d / +15d / +30d)</CardTitle>
                    </CardHeader>
                    <CardContent className="p-0">
                      <Table>
                        <TableHeader>
                          <TableRow>
                            <TableHead>Signal</TableHead>
                            <TableHead className="text-right">Signals</TableHead>
                            <TableHead className="text-right">+5d Win / Avg</TableHead>
                            <TableHead className="text-right">+10d Win / Avg</TableHead>
                            <TableHead className="text-right">+15d Win / Avg</TableHead>
                            <TableHead className="text-right">+30d Win / Avg</TableHead>
                          </TableRow>
                        </TableHeader>
                        <TableBody>
                          {Object.entries(bt_result.by_signal).map(([sig, s]) => (
                            <TableRow key={sig}>
                              <TableCell>
                                <Badge variant="outline" className={signalColors[sig] || ""}>{sig}</Badge>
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
                )}

                {/* Per-date breakdown (click a date like Jan 1 to inspect its signals) */}
                {bt_result.by_date && bt_result.by_date.length > 0 && (
                  <Card>
                    <CardHeader className="pb-2 flex flex-row items-center justify-between gap-2">
                      <CardTitle className="text-sm flex items-center gap-2">
                        <Calendar className="h-4 w-4" />
                        By Signal Date ({bt_result.by_date.length} dates)
                        <span className="text-xs font-normal text-muted-foreground">
                          Click any date to inspect its signals at +15d & +30d
                        </span>
                      </CardTitle>
                      {bt_selectedDate !== "ALL" && (
                        <Button size="sm" variant="ghost" className="h-7 text-xs" onClick={() => setBtSelectedDate("ALL")}>
                          Clear date ({bt_selectedDate})
                        </Button>
                      )}
                    </CardHeader>
                    <CardContent className="p-0">
                      <ScrollArea className="max-h-[260px]">
                        <Table>
                          <TableHeader>
                            <TableRow>
                              <TableHead>Signal Date</TableHead>
                              <TableHead className="text-right">Signals</TableHead>
                              <TableHead className="text-right">Bull / Bear</TableHead>
                              <TableHead className="text-right">+5d Win / Avg</TableHead>
                              <TableHead className="text-right">+10d Win / Avg</TableHead>
                              <TableHead className="text-right">+15d Win / Avg</TableHead>
                              <TableHead className="text-right">+30d Win / Avg</TableHead>
                            </TableRow>
                          </TableHeader>
                          <TableBody>
                            {bt_result.by_date.map((d) => {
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
                            })}
                          </TableBody>
                        </Table>
                      </ScrollArea>
                    </CardContent>
                  </Card>
                )}

                {/* Trade details */}
                {bt_result.rows && (
                  <Card>
                    <CardHeader className="pb-2">
                      <div className="flex items-center justify-between flex-wrap gap-2">
                        <CardTitle className="text-sm">
                          Signals ({filteredRows.length}{filteredRows.length !== allRows.length ? ` of ${allRows.length}` : ""})
                        </CardTitle>
                        <div className="flex items-center gap-2 flex-wrap">
                          <select
                            aria-label="Filter by signal date"
                            value={bt_selectedDate}
                            onChange={(e) => setBtSelectedDate(e.target.value)}
                            className="h-8 rounded-md border border-input bg-background px-2 text-xs"
                          >
                            <option value="ALL">All dates ({availableDates.length})</option>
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
                            onClick={() => handleExportCsv(filteredRows)}
                            disabled={filteredRows.length === 0}
                          >
                            <Download className="h-3 w-3 mr-1" />CSV
                          </Button>
                        </div>
                      </div>
                    </CardHeader>
                    <CardContent className="p-0">
                      <ScrollArea className="max-h-[440px]">
                        <Table>
                          <TableHeader>
                            <TableRow>
                              <TableHead>Date</TableHead>
                              <TableHead>Ticker</TableHead>
                              <TableHead>Signal</TableHead>
                              <TableHead className="text-right">Score</TableHead>
                              <TableHead className="text-right">Entry</TableHead>
                              <TableHead className="text-right">+1d</TableHead>
                              <TableHead className="text-right">+3d</TableHead>
                              <TableHead className="text-right">+5d</TableHead>
                              <TableHead className="text-right">+10d</TableHead>
                              <TableHead className="text-right">+15d</TableHead>
                              <TableHead className="text-right">+30d</TableHead>
                            </TableRow>
                          </TableHeader>
                          <TableBody>
                            {visibleRows.length === 0 ? (
                              <TableRow>
                                <TableCell colSpan={11} className="text-center py-6 text-xs text-muted-foreground">
                                  No signals match the selected filters.
                                </TableCell>
                              </TableRow>
                            ) : visibleRows.map((r, i) => (
                              <TableRow key={`${r.trade_date}-${r.ticker}-${i}`}>
                                <TableCell className="text-xs font-mono">{r.trade_date}</TableCell>
                                <TableCell className="font-medium">{r.ticker}</TableCell>
                                <TableCell>
                                  <Badge variant="outline" className={signalColors[r.signal] || ""}>{r.signal}</Badge>
                                </TableCell>
                                <TableCell className="text-right text-xs">{r.score}</TableCell>
                                <TableCell className="text-right text-xs">₹{r.entry_price}</TableCell>
                                <TableCell className="text-right text-xs"><PnLCell value={r.return_1d} /></TableCell>
                                <TableCell className="text-right text-xs"><PnLCell value={r.return_3d} /></TableCell>
                                <TableCell className="text-right text-xs"><PnLCell value={r.return_5d} /></TableCell>
                                <TableCell className="text-right text-xs"><PnLCell value={r.return_10d} /></TableCell>
                                <TableCell className="text-right text-xs"><PnLCell value={r.return_15d} /></TableCell>
                                <TableCell className="text-right text-xs"><PnLCell value={r.return_30d} /></TableCell>
                              </TableRow>
                            ))}
                          </TableBody>
                        </Table>
                      </ScrollArea>
                      {filteredRows.length > 200 && !bt_showAllRows && (
                        <div className="p-2 text-center border-t">
                          <Button size="sm" variant="ghost" className="h-7 text-xs" onClick={() => setBtShowAllRows(true)}>
                            Show all {filteredRows.length} signals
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
          {bt_history.length > 0 && (
            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-sm flex items-center gap-2">
                  <BarChart3 className="h-4 w-4" /> Past Backtest Runs
                </CardTitle>
              </CardHeader>
              <CardContent className="p-0">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Run ID</TableHead>
                      <TableHead>Signal Window</TableHead>
                      <TableHead className="text-right">Signals</TableHead>
                      <TableHead className="text-right">+5d Avg</TableHead>
                      <TableHead className="text-right">+15d Avg</TableHead>
                      <TableHead className="text-right">+30d Avg</TableHead>
                      <TableHead>Created</TableHead>
                      <TableHead></TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {bt_history.map((h) => (
                      <TableRow key={h.run_id}>
                        <TableCell className="font-mono text-xs">{h.run_id}</TableCell>
                        <TableCell className="text-xs font-mono">
                          {h.start_date && h.end_date ? `${h.start_date} → ${h.end_date}` : h.trade_date}
                        </TableCell>
                        <TableCell className="text-right">{h.signals}</TableCell>
                        <TableCell className={`text-right text-xs ${h.avg_return_5d == null ? "text-muted-foreground" : h.avg_return_5d >= 0 ? "text-green-600" : "text-red-600"}`}>
                          {h.avg_return_5d == null ? "—" : `${h.avg_return_5d >= 0 ? "+" : ""}${h.avg_return_5d.toFixed(2)}%`}
                        </TableCell>
                        <TableCell className={`text-right text-xs ${h.avg_return_15d == null ? "text-muted-foreground" : h.avg_return_15d >= 0 ? "text-green-600" : "text-red-600"}`}>
                          {h.avg_return_15d == null ? "—" : `${h.avg_return_15d >= 0 ? "+" : ""}${h.avg_return_15d.toFixed(2)}%`}
                        </TableCell>
                        <TableCell className={`text-right text-xs ${h.avg_return_30d == null ? "text-muted-foreground" : h.avg_return_30d >= 0 ? "text-green-600" : "text-red-600"}`}>
                          {h.avg_return_30d == null ? "—" : `${h.avg_return_30d >= 0 ? "+" : ""}${h.avg_return_30d.toFixed(2)}%`}
                        </TableCell>
                        <TableCell className="text-xs text-muted-foreground">{h.created_at}</TableCell>
                        <TableCell>
                          <Button size="sm" variant="ghost" className="h-6" onClick={() => handleLoadHistoricalRun(h.run_id)}>
                            View
                          </Button>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </CardContent>
            </Card>
          )}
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
            onUniverseChange={setStrategyUniverse}
          />
        </TabsContent>
      </Tabs>

      <HelpSection title="How to Use Simulation" items={simulationHelp} />
    </div>
  );
}
