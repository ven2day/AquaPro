"use client";

import { Suspense, useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import {
  getSignalPerformance,
  getActiveSignalWeights,
  applySignalWeights,
  resetSignalWeights,
  getSignalPerformanceByRegime,
  backfillTradeRegimes,
  backfillBacktestSignals,
  getRegimeWeightSuggestions,
  getActiveRegimeWeights,
  applyRegimeWeights,
  resetRegimeWeights,
  listRecommenderBacktests,
  getAquaProCouncilWeights,
  getSwingScorecard,
} from "@/lib/api";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button, buttonVariants } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { HelpSection } from "@/components/HelpSection";
import { ShadowTradesPanel } from "@/components/signals/ShadowTradesPanel";
import { VerdictCalibrationPanel } from "@/components/signals/VerdictCalibrationPanel";
import { ConfidenceCalibrationPanel } from "@/components/signals/ConfidenceCalibrationPanel";
import { LearningInsightsPanel } from "@/components/signals/LearningInsightsPanel";
import { MemoryAdminPanel } from "@/components/signals/MemoryAdminPanel";
import {
  Loader2,
  RefreshCw,
  Sparkles,
  TrendingUp,
  TrendingDown,
  CheckCircle2,
  AlertTriangle,
  Minus,
  Undo2,
  Brain,
  HelpCircle,
  Cpu,
  Radar,
  ArrowRight,
} from "lucide-react";
import { toast } from "sonner";
import { errorMessage } from "@/lib/utils";

type CalibrationSource = "blended" | "backtest" | "paper";

type BacktestRunSummary = {
  run_id: string;
  trade_date: string;
  start_date?: string | null;
  end_date?: string | null;
  signals: number;
  wins: number;
  losses: number;
  avg_return_5d: number | null;
};

type SignalRow = {
  signal_type: string;
  weight_key: string;
  current_weight: number;
  n: number;
  paper_n?: number;
  backtest_n?: number;
  effective_n?: number;
  wins: number;
  losses: number;
  win_rate: number;
  wilson_lower_80: number;
  avg_return_5d_pct: number;
  suggested_weight: number;
  delta: number;
  verdict: "TUNE_UP" | "TUNE_DOWN" | "KEEP" | "INSUFFICIENT_DATA";
};

type Performance = {
  lookback_days: number;
  total_closed_trades: number;
  min_sample_size: number;
  source?: string;
  backtest_run_id?: string | null;
  paper_trades_count?: number;
  backtest_rows_count?: number;
  blend_backtest_weight?: number;
  signals: SignalRow[];
};

const helpItems = [
  {
    question: "What does this page do?",
    answer:
      "Every paper trade and historical backtest row records which signals fired (e.g. Breakout, Volume Spike, RSI Oversold). After +5 trading days, each signal is graded.\n\nIf a signal consistently wins, its score weight can be increased; if it misleads, its score weight is dialed down.",
  },
  {
    question: "Which Data Source should I choose?",
    answer:
      "  • Blended (Recommended): Combines live paper trades (1.0x weight) with your 1Y historical backtest (0.35x weight) — solves cold-start without drowning out live trades\n  • 1Y Backtest Only: Evaluates strictly historical backtest signals (good for stress-testing across Bull/Bear/Sideways/High-Vol)\n  • Live Paper Trades Only: Uses strictly trades you personally tracked",
  },
  {
    question: "What is 'Safe Win Rate' (Wilson 80%)?",
    answer:
      "Raw win rates on small samples can fool you (e.g. 4/5 = 80%). Safe Win Rate uses the 80% Wilson lower confidence bound:\n  • 4/5 wins → ~55% safe estimate\n  • 40/50 wins → ~72% safe estimate\n\nWeight recommendations use Safe Win Rate so lucky streaks don't skew your model.",
  },
  {
    question: "What happens when I click 'Apply Recommended Weights'?",
    answer:
      "It saves the suggested weights to your active configuration. Future scans in Top Picks / Recommender immediately use the updated weights.\n\nYou can click 'Reset to Defaults' at any time to restore factory weights.",
  },
];

type RegimeStats = {
  n: number;
  wins: number;
  win_rate: number | null;
  avg_return_5d_pct: number | null;
};
type RegimeSignal = {
  signal_type: string;
  weight_key: string;
  current_weight: number;
  total_n: number;
  by_regime: Record<string, RegimeStats>;
  regime_spread: number | null;
  is_regime_dependent: boolean;
};
type RegimePerf = {
  lookback_days: number;
  regimes: string[];
  by_signal: RegimeSignal[];
  total_tagged_trades: number;
  source?: string;
  backtest_run_id?: string | null;
  paper_trades_count?: number;
  backtest_rows_count?: number;
};

const REGIME_COLORS: Record<string, string> = {
  BULL: "text-green-700 dark:text-green-400",
  BEAR: "text-red-700 dark:text-red-400",
  SIDEWAYS: "text-amber-700 dark:text-amber-400",
  HIGH_VOL: "text-purple-700 dark:text-purple-400",
};

const REGIME_LABELS: Record<string, string> = {
  BULL: "Bull Market",
  BEAR: "Bear Market",
  SIDEWAYS: "Sideways",
  HIGH_VOL: "High Volatility",
};

type RegimeSuggestion = {
  current: number;
  suggested: number;
  delta: number;
  n: number;
  wins: number;
  win_rate: number;
  wilson_lower_80: number;
  avg_return_5d_pct: number | null;
  verdict: string;
};
type RegimeSuggestions = {
  lookback_days: number;
  min_sample_per_regime: number;
  by_regime: Record<string, Record<string, RegimeSuggestion>>;
  summary: Record<string, { override_count: number }>;
};

// GET /api/signal-performance/active-weights → {"overrides": get_tuned_weights()}
type ActiveWeights = { overrides: Record<string, number> };
// GET /api/signal-performance/regime-active → {"by_regime": get_regime_weights()}
type ActiveRegimeWeights = { by_regime: Record<string, Record<string, number>> };
// POST /api/signal-performance/apply → signal_performance.apply_tuned_weights()
type ApplyWeightsResult = {
  applied: { key: string; from: number; to: number; delta: number; n: number; win_rate: number }[];
  active_overrides: Record<string, number>;
};
// POST /api/signal-performance/regime-apply → signal_performance.apply_regime_weights()
type ApplyRegimeWeightsResult = {
  applied: Record<string, { key: string; to: number; delta: number; n: number; win_rate: number }[]>;
  active_regime_weights: Record<string, Record<string, number>>;
};
// POST /api/regime/backfill-trades → regime_backfill.backfill_regime_at_entry()
type BackfillRegimesResult = {
  status: string;
  trades_scanned: number;
  trades_updated: number;
  unique_dates: number;
  failed_dates: string[];
};

type CouncilWeightRow = {
  model_id: string;
  configured?: boolean;
  weight: number;
  win_rate_pct?: number | null;
};

type SwingScorecardSummary = {
  model_trained?: boolean;
  model_meta?: {
    model_version?: string;
    stock_count?: number;
    feature_count?: number;
    purge_gap_bars?: number;
    oos_metrics?: {
      d10?: { top_10_win_rate_pct?: number; bottom_10_down_rate_pct?: number; auc?: number; oos_samples?: number };
      tb12?: { top_10_win_rate_pct?: number; top_10_expectancy_r?: number };
    };
  } | null;
  live_ledger?: {
    total_logged?: number;
    graded_10d_count?: number;
    hit_rate_10d_pct?: number | null;
    tb_avg_r?: number | null;
  };
};

type SignalTab = "weights" | "shadow" | "verdict" | "confidence" | "memory" | "council";

function normalizeSignalsTab(raw: string | null): SignalTab {
  if (raw === "shadow") return "shadow";
  if (raw === "verdict") return "verdict";
  if (raw === "confidence") return "confidence";
  if (raw === "memory" || raw === "insights") return "memory";
  if (raw === "council" || raw === "ml" || raw === "models") return "council";
  return "weights";
}

export default function SignalsPage() {
  return (
    <Suspense fallback={<div className="p-6"><p className="text-muted-foreground">Loading...</p></div>}>
      <SignalsPageInner />
    </Suspense>
  );
}

function SignalsPageInner() {
  const searchParams = useSearchParams();
  const urlTab = searchParams.get("tab");
  const [manualTab, setManualTab] = useState<SignalTab | null>(
    urlTab ? normalizeSignalsTab(urlTab) : null,
  );
  const [trackedUrlTab, setTrackedUrlTab] = useState(urlTab);
  if (urlTab !== trackedUrlTab) {
    setTrackedUrlTab(urlTab);
    setManualTab(urlTab ? normalizeSignalsTab(urlTab) : null);
  }
  const activeTab: SignalTab = manualTab ?? normalizeSignalsTab(urlTab);

  const [data, setData] = useState<Performance | null>(null);
  const [regimeData, setRegimeData] = useState<RegimePerf | null>(null);
  const [regimeSuggestions, setRegimeSuggestions] = useState<RegimeSuggestions | null>(null);
  const [activeRegimeWeights, setActiveRegimeWeights] = useState<Record<string, Record<string, number>>>({});
  const [overrides, setOverrides] = useState<Record<string, number>>({});
  const [backtestRuns, setBacktestRuns] = useState<BacktestRunSummary[]>([]);
  const [councilData, setCouncilData] = useState<{ available_models?: string[]; weights?: Record<string, CouncilWeightRow> } | null>(null);
  const [swingScorecard, setSwingScorecard] = useState<SwingScorecardSummary | null>(null);
  const [source, setSource] = useState<CalibrationSource>("blended");
  const [selectedRunId, setSelectedRunId] = useState<string>("");
  const [loading, setLoading] = useState(true);
  const [applying, setApplying] = useState(false);
  const [backfillingBt, setBackfillingBt] = useState(false);
  const [windowDays, setWindowDays] = useState(365);
  const [showGuide, setShowGuide] = useState(false);
  const [signalFilter, setSignalFilter] = useState<"all" | "changes" | "ready">("all");

  useEffect(() => {
    listRecommenderBacktests()
      .then((runs) => {
        if (Array.isArray(runs)) setBacktestRuns(runs as BacktestRunSummary[]);
      })
      .catch(() => {});
    getAquaProCouncilWeights()
      .then((res) => setCouncilData(res as { available_models?: string[]; weights?: Record<string, CouncilWeightRow> }))
      .catch(() => {});
    getSwingScorecard()
      .then((res) => setSwingScorecard(res as SwingScorecardSummary))
      .catch(() => {});
  }, []);

  // Fetches data; callers that need the spinner set `loading` first.
  const fetchData = useCallback(
    () => {
      const runArg = selectedRunId || null;
      const regimeWindow = Math.max(windowDays, 180);
      return (
        Promise.all([
          getSignalPerformance(windowDays, source, runArg),
          getActiveSignalWeights(),
          getSignalPerformanceByRegime(regimeWindow, source, runArg),
          getRegimeWeightSuggestions(regimeWindow, source, runArg),
          getActiveRegimeWeights(),
        ]) as Promise<[Performance, ActiveWeights, RegimePerf, RegimeSuggestions, ActiveRegimeWeights]>
      )
        .then(([perf, weights, regime, regSugg, regActive]) => {
          setData(perf);
          setOverrides(weights?.overrides || {});
          setRegimeData(regime);
          setRegimeSuggestions(regSugg);
          setActiveRegimeWeights(regActive?.by_regime || {});
        })
        .catch((e) => toast.error(e.message || "Failed to load signal performance"))
        .finally(() => setLoading(false));
    },
    [windowDays, source, selectedRunId],
  );

  const load = () => {
    setLoading(true);
    return fetchData();
  };

  const applyAllRegimeWeights = async () => {
    setApplying(true);
    try {
      const r = (await applyRegimeWeights(
        Math.max(windowDays, 180),
        undefined,
        source,
        selectedRunId || null,
      )) as ApplyRegimeWeightsResult;
      const total = Object.values(r.applied || {}).reduce<number>((acc, arr) => acc + (arr?.length ?? 0), 0);
      if (total === 0) {
        toast.info("No regime overrides to apply yet (need ≥5 trades per market condition with significant edge).");
      } else {
        toast.success(`Applied ${total} market-condition rule(s)`, {
          description: "Recommender will automatically match rules to today's market regime.",
        });
      }
      await load();
    } catch (e) {
      toast.error(errorMessage(e, "Failed to apply regime weights"));
    }
    setApplying(false);
  };

  const resetAllRegimeWeights = async () => {
    if (!confirm("Reset all market-condition overrides? Recommender will fall back to base weights.")) return;
    setApplying(true);
    try {
      await resetRegimeWeights();
      toast.success("Market-condition overrides cleared");
      await load();
    } catch (e) {
      toast.error(errorMessage(e, "Failed to reset regime weights"));
    }
    setApplying(false);
  };

  const backfillRegimes = async () => {
    try {
      const r = (await backfillTradeRegimes()) as BackfillRegimesResult;
      toast.success(`Tagged ${r.trades_updated} paper trade(s) with market regime`);
      if (source !== "paper") {
        await backfillBacktestSignals(selectedRunId || null);
      }
      await load();
    } catch (e) {
      toast.error(errorMessage(e, "Backfill failed"));
    }
  };

  const handleBackfillBacktest = async () => {
    setBackfillingBt(true);
    try {
      const res = (await backfillBacktestSignals(selectedRunId || null)) as {
        rows_updated?: number;
        regimes_updated?: number;
        signals_updated?: number;
      };
      toast.success(
        `Backtest synced (${res.signals_updated ?? res.rows_updated ?? 0} signal rows, ${res.regimes_updated ?? 0} regimes)`,
      );
      await load();
    } catch (e) {
      toast.error(errorMessage(e, "Backtest sync failed"));
    } finally {
      setBackfillingBt(false);
    }
  };

  useEffect(() => {
    fetchData();
  }, [fetchData]);

  const apply = async () => {
    setApplying(true);
    try {
      const result = (await applySignalWeights(
        windowDays,
        undefined,
        source,
        selectedRunId || null,
      )) as ApplyWeightsResult;
      const n = result.applied?.length || 0;
      if (n === 0) {
        toast.info("No changes applied — all signals are already aligned.");
      } else {
        toast.success(`Applied ${n} weight change${n > 1 ? "s" : ""}`, {
          description: "Top Picks & Recommender will use these on the next run.",
        });
      }
      await load();
    } catch (e) {
      toast.error(errorMessage(e, "Failed to apply weights"));
    }
    setApplying(false);
  };

  const reset = async () => {
    if (!confirm("Reset all signal weights back to factory defaults?")) return;
    setApplying(true);
    try {
      await resetSignalWeights();
      toast.success("Signal weights reset to factory defaults");
      await load();
    } catch (e) {
      toast.error(errorMessage(e, "Failed to reset"));
    }
    setApplying(false);
  };

  const isSignalAlreadyApplied = (s: SignalRow) => {
    if (s.verdict === "INSUFFICIENT_DATA") return false;
    if (!(s.weight_key in overrides)) return false;
    return Math.abs(s.suggested_weight - overrides[s.weight_key]) < 0.05;
  };

  const getPendingSignalAction = (s: SignalRow): "boost" | "dial_down" | "keep" | "applied" | "insufficient" => {
    if (s.verdict === "INSUFFICIENT_DATA") return "insufficient";
    if (isSignalAlreadyApplied(s)) return "applied";
    const liveWeight = s.weight_key in overrides ? overrides[s.weight_key] : s.current_weight;
    const diff = s.suggested_weight - liveWeight;
    if (s.verdict === "KEEP" || Math.abs(diff) < 0.05) return "keep";
    if (liveWeight >= 0) return diff > 0 ? "boost" : "dial_down";
    return diff < 0 ? "boost" : "dial_down";
  };

  const allSignals = data?.signals ?? [];
  const tunable = allSignals.filter((s) => s.verdict !== "INSUFFICIENT_DATA");
  const actionableSignals = tunable.filter((s) => {
    const act = getPendingSignalAction(s);
    return act === "boost" || act === "dial_down";
  });
  const tuneUpCount = actionableSignals.filter((s) => getPendingSignalAction(s) === "boost").length;
  const tuneDownCount = actionableSignals.filter((s) => getPendingSignalAction(s) === "dial_down").length;
  const overrideCount = Object.keys(overrides).length;
  const regimeOverrideCount = Object.values(activeRegimeWeights).reduce<number>(
    (acc, obj) => acc + Object.keys(obj || {}).length,
    0,
  );
  const totalRegimeSuggestions = Object.values(regimeSuggestions?.by_regime || {}).reduce<number>(
    (acc, obj) => acc + Object.keys(obj || {}).length,
    0,
  );
  const pendingRegimeSuggestions = (["BULL", "BEAR", "SIDEWAYS", "HIGH_VOL"] as const).reduce<number>((acc, r) => {
    const sugg = regimeSuggestions?.by_regime[r] || {};
    const active = activeRegimeWeights[r] || {};
    const pendingInR = Object.entries(sugg).filter(
      ([k, info]) => !(k in active) || Math.abs(active[k] - info.suggested) >= 0.05,
    ).length;
    return acc + pendingInR;
  }, 0);

  const visibleSignals = allSignals.filter((s) => {
    if (signalFilter === "changes") {
      const act = getPendingSignalAction(s);
      return act === "boost" || act === "dial_down";
    }
    if (signalFilter === "ready") return s.verdict !== "INSUFFICIENT_DATA";
    return true;
  });

  const sourceSummaryLabel =
    source === "paper"
      ? `${data?.paper_trades_count ?? 0} live paper trades`
      : source === "backtest"
      ? `${data?.backtest_rows_count ?? 0} historical backtest trades (run ${data?.backtest_run_id || "none"})`
      : `${data?.paper_trades_count ?? 0} live paper + ${data?.backtest_rows_count ?? 0} backtest trades`;

  return (
    <div className="p-4 sm:p-6 space-y-5 max-w-6xl mx-auto">
      <div className="flex items-start justify-between flex-wrap gap-3">
        <div>
          <h1 className="text-2xl font-bold flex items-center gap-2">
            <Brain className="h-6 w-6 text-purple-600" />
            Model Audit &amp; Signal Tuning
          </h1>
          <p className="text-sm text-muted-foreground mt-1">
            Audit which signals and predictions actually make money, then safely tune how stocks are scored.
          </p>
        </div>
        <Button
          variant="outline"
          size="sm"
          onClick={() => setShowGuide((v) => !v)}
          className="text-xs"
        >
          <HelpCircle className="h-3.5 w-3.5 mr-1.5" />
          {showGuide ? "Hide Guide" : "How This Page Works"}
        </Button>
      </div>

      {showGuide && (
        <Card className="bg-muted/30 border-dashed">
          <CardContent className="p-4 grid grid-cols-1 md:grid-cols-5 gap-3 text-xs">
            <div>
              <p className="font-semibold text-foreground mb-1">1. Signal Weights</p>
              <p className="text-muted-foreground">Shows win rate per technical signal and lets you boost winners or dial down losers.</p>
            </div>
            <div>
              <p className="font-semibold text-foreground mb-1">2. Missed Picks</p>
              <p className="text-muted-foreground">Compares AI picks you traded vs picks you skipped to test if your manual filter helps.</p>
            </div>
            <div>
              <p className="font-semibold text-foreground mb-1">3. Daily Verdict</p>
              <p className="text-muted-foreground">Grades whether GREEN / YELLOW / RED market calls accurately predicted Nifty 50.</p>
            </div>
            <div>
              <p className="font-semibold text-foreground mb-1">4. Confidence Check</p>
              <p className="text-muted-foreground">Checks if stated win odds (e.g. 65%) match real outcomes or are overconfident.</p>
            </div>
            <div>
              <p className="font-semibold text-foreground mb-1">5. Insights &amp; Memory</p>
              <p className="text-muted-foreground">Surfaces your personal trading patterns and manages lessons saved to AI memory.</p>
            </div>
          </CardContent>
        </Card>
      )}

      <Tabs value={activeTab} onValueChange={(v) => setManualTab(normalizeSignalsTab(v))}>
        <TabsList className="flex-wrap h-auto">
          <TabsTrigger value="weights">1. Signal Weights</TabsTrigger>
          <TabsTrigger value="shadow">2. Missed Picks (Shadow)</TabsTrigger>
          <TabsTrigger value="verdict">3. Daily Verdict</TabsTrigger>
          <TabsTrigger value="confidence">4. Confidence Check</TabsTrigger>
          <TabsTrigger value="memory">5. Insights &amp; Memory</TabsTrigger>
          <TabsTrigger value="council">6. AI Council &amp; ML Models</TabsTrigger>
        </TabsList>

        <TabsContent value="weights" className="space-y-5 mt-4">
          {/* Top toolbar */}
          <div className="flex items-center justify-between flex-wrap gap-3 bg-muted/30 border rounded-lg p-3">
            <div>
              <h2 className="text-base font-semibold">Signal Score Auto-Tuning</h2>
              <p className="text-xs text-muted-foreground">
                Evaluates each indicator&apos;s +5d outcome and recommends updated scoring weights.
              </p>
            </div>
            <div className="flex items-center gap-2 flex-wrap">
              <div className="flex items-center gap-1.5">
                <span className="text-xs text-muted-foreground">Source:</span>
                <select
                  aria-label="Calibration data source"
                  className="border rounded-md px-2 py-1 text-xs sm:text-sm bg-background"
                  value={source}
                  onChange={(e) => {
                    const next = e.target.value as CalibrationSource;
                    setLoading(true);
                    setSource(next);
                    if (next !== "paper" && windowDays < 365) {
                      setWindowDays(365);
                    }
                  }}
                >
                  <option value="blended">Blended (Paper 1.0x + Backtest 0.35x)</option>
                  <option value="backtest">1Y Backtest Only</option>
                  <option value="paper">Live Paper Trades Only</option>
                </select>
              </div>
              {source !== "paper" && backtestRuns.length > 0 && (
                <select
                  aria-label="Backtest run"
                  className="border rounded-md px-2 py-1 text-xs sm:text-sm bg-background max-w-[230px]"
                  value={selectedRunId}
                  onChange={(e) => {
                    setLoading(true);
                    setSelectedRunId(e.target.value);
                  }}
                >
                  <option value="">
                    Latest ({backtestRuns[0].run_id} · {backtestRuns[0].signals} trades)
                  </option>
                  {backtestRuns.map((run) => (
                    <option key={run.run_id} value={run.run_id}>
                      {run.run_id} · {run.start_date || run.trade_date}→{run.end_date || run.trade_date} ({run.signals})
                    </option>
                  ))}
                </select>
              )}
              <select
                aria-label="Lookback window"
                className="border rounded-md px-2 py-1 text-xs sm:text-sm bg-background"
                value={windowDays}
                onChange={(e) => {
                  setLoading(true);
                  setWindowDays(parseInt(e.target.value, 10));
                }}
              >
                <option value={30}>Last 30 days</option>
                <option value={60}>Last 60 days</option>
                <option value={90}>Last 90 days</option>
                <option value={180}>Last 180 days</option>
                <option value={365}>Last 365 days</option>
              </select>
              <Button variant="outline" size="sm" onClick={load} disabled={loading}>
                {loading ? <Loader2 className="h-3 w-3 animate-spin mr-1" /> : <RefreshCw className="h-3 w-3 mr-1" />}
                Refresh
              </Button>
            </div>
          </div>

          {/* Plain-English Takeaway */}
          {data && (
            <div className="rounded-lg border border-purple-200 bg-purple-50/40 dark:border-purple-800 dark:bg-purple-950/20 px-4 py-3 text-sm flex items-start justify-between gap-3 flex-wrap">
              <div className="space-y-0.5">
                <p className="font-medium text-foreground">
                  {data.total_closed_trades === 0
                    ? "No settled trades found for this filter."
                    : tunable.length === 0
                    ? `Collected ${sourceSummaryLabel}, but no single signal has ≥${data.min_sample_size} occurrences yet.`
                    : actionableSignals.length > 0
                    ? `Across ${sourceSummaryLabel}: ${tunable.length} signals evaluated, ${actionableSignals.length} new weight change(s) ready to apply (${tuneUpCount} boost, ${tuneDownCount} dial down).`
                    : overrideCount > 0
                    ? `All ${tunable.length} evaluated signals are already tuned and active — no pending weight changes right now.`
                    : `Across ${sourceSummaryLabel}: all ${tunable.length} evaluated signals are performing close to their current weights.`}
                </p>
                <p className="text-xs text-muted-foreground">
                  {overrideCount === 0 && regimeOverrideCount === 0
                    ? "Currently running factory default weights. Review Step 1 below before applying."
                    : `Live scanner is currently using ${overrideCount} tuned signal weight(s) and ${regimeOverrideCount} market-condition rule(s).`}
                </p>
              </div>
              {source === "blended" && (data.paper_trades_count ?? 0) === 0 && (data.backtest_rows_count ?? 0) > 0 && (
                <Badge variant="outline" className="text-xs bg-background">
                  Bootstrapped via 1Y Backtest (0.35x prior)
                </Badge>
              )}
            </div>
          )}

          {/* Summary KPI cards */}
          <Card>
            <CardContent className="p-5">
              <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
                <div>
                  <p className="text-xs text-muted-foreground">Trades analyzed</p>
                  <p className="text-2xl font-bold">{data?.total_closed_trades ?? "—"}</p>
                  <p className="text-xs text-muted-foreground">
                    {data
                      ? source === "paper"
                        ? `${data.paper_trades_count ?? 0} live paper`
                        : source === "backtest"
                        ? `${data.backtest_rows_count ?? 0} backtest rows`
                        : `${data.paper_trades_count ?? 0} live · ${data.backtest_rows_count ?? 0} bt`
                      : "Loading..."}
                  </p>
                </div>
                <div>
                  <p className="text-xs text-muted-foreground">Signals ready to tune</p>
                  <p className="text-2xl font-bold">
                    {tunable.length}
                    <span className="text-sm font-normal text-muted-foreground"> / {allSignals.length}</span>
                  </p>
                  <p className="text-xs text-muted-foreground">
                    Needs ≥{data?.min_sample_size ?? 10} occurrences each
                  </p>
                </div>
                <div>
                  <p className="text-xs text-muted-foreground">Pending updates</p>
                  <p className="text-2xl font-bold flex items-center gap-2">
                    <span className="text-green-700">{tuneUpCount}↑</span>
                    <span className="text-red-700">{tuneDownCount}↓</span>
                  </p>
                  <p className="text-xs text-muted-foreground">
                    {actionableSignals.length === 0 && overrideCount > 0
                      ? "All tuned weights applied"
                      : "Boost winners · dial down weak"}
                  </p>
                </div>
                <div>
                  <p className="text-xs text-muted-foreground">Live active overrides</p>
                  <p className="text-2xl font-bold">{overrideCount + regimeOverrideCount}</p>
                  <p className="text-xs text-muted-foreground">
                    {overrideCount + regimeOverrideCount === 0
                      ? "Factory defaults running"
                      : `${overrideCount} base · ${regimeOverrideCount} regime`}
                  </p>
                </div>
              </div>

              <div className="flex items-center flex-wrap gap-2 mt-4 pt-4 border-t">
                <Button onClick={apply} disabled={applying || actionableSignals.length === 0} size="sm">
                  {applying ? <Loader2 className="h-3 w-3 animate-spin mr-1" /> : <Sparkles className="h-3 w-3 mr-1" />}
                  {actionableSignals.length > 0
                    ? `Apply Recommended Weights (${actionableSignals.length})`
                    : overrideCount > 0
                    ? "All Weights Applied"
                    : "No Weight Changes Needed"}
                </Button>
                <Button onClick={reset} disabled={applying || overrideCount === 0} size="sm" variant="outline">
                  <Undo2 className="h-3 w-3 mr-1" />
                  Reset Base Weights
                </Button>
                {data && data.total_closed_trades < 10 && (
                  <span className="text-xs text-amber-700 ml-auto">
                    <AlertTriangle className="h-3 w-3 inline mr-1" />
                    Need at least 10 trades for reliable tuning ({data.total_closed_trades}/10)
                  </span>
                )}
              </div>
            </CardContent>
          </Card>

          {/* Step 1: Per-signal table */}
          <Card>
            <CardHeader className="flex flex-row items-center justify-between gap-2 flex-wrap">
              <div>
                <CardTitle className="text-base">Step 1: Individual Signal Performance</CardTitle>
                <p className="text-xs text-muted-foreground mt-0.5">
                  Recommendations compare each signal&apos;s Safe Win Rate against a 50% coin-flip baseline.
                </p>
              </div>
              <div className="flex items-center gap-1 bg-muted/50 p-1 rounded-md">
                {(
                  [
                    { key: "all", label: `All (${allSignals.length})` },
                    { key: "changes", label: `Pending (${actionableSignals.length})` },
                    { key: "ready", label: `Ready (${tunable.length})` },
                  ] as const
                ).map((item) => (
                  <button
                    key={item.key}
                    type="button"
                    onClick={() => setSignalFilter(item.key)}
                    className={`px-2.5 py-1 rounded text-xs font-medium transition-colors ${
                      signalFilter === item.key
                        ? "bg-background shadow-sm text-foreground"
                        : "text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {item.label}
                  </button>
                ))}
              </div>
            </CardHeader>
            <CardContent className="p-0">
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead className="bg-muted/50 border-y">
                    <tr className="text-left">
                      <th className="px-4 py-2 font-medium">Signal</th>
                      <th className="px-2 py-2 font-medium text-right">Trades</th>
                      <th className="px-2 py-2 font-medium text-right">Win Rate</th>
                      <th
                        className="px-2 py-2 font-medium text-right"
                        title="Conservative 80% Wilson lower-bound win rate across multi-attributed +5d outcomes (all fired signals share credit/blame so small samples or lucky streaks don't mislead you)"
                      >
                        Safe WR
                      </th>
                      <th className="px-2 py-2 font-medium text-right">Avg +5d</th>
                      <th className="px-2 py-2 font-medium text-right">Current Score</th>
                      <th className="px-2 py-2 font-medium text-right">Suggested</th>
                      <th className="px-4 py-2 font-medium">Action</th>
                    </tr>
                  </thead>
                  <tbody>
                    {loading && !data && (
                      <tr><td colSpan={8} className="text-center py-8 text-muted-foreground">
                        <Loader2 className="h-5 w-5 animate-spin inline" />
                      </td></tr>
                    )}
                    {!loading && visibleSignals.length === 0 && (
                      <tr><td colSpan={8} className="text-center py-8 text-muted-foreground text-xs">
                        No signals match this filter.
                      </td></tr>
                    )}
                    {visibleSignals.map((s) => {
                      const overridden = s.weight_key in overrides;
                      const liveWeight = overridden ? overrides[s.weight_key] : s.current_weight;
                      const pendingAction = getPendingSignalAction(s);
                      const pendingDelta = +(s.suggested_weight - liveWeight).toFixed(2);
                      const showSplit = source === "blended" && (s.paper_n ?? 0) > 0 && (s.backtest_n ?? 0) > 0;
                      return (
                        <tr key={s.weight_key} className="border-b hover:bg-muted/30">
                          <td className="px-4 py-2 font-medium">
                            {s.signal_type}
                            {overridden && (
                              <Badge variant="outline" className="ml-2 text-xs bg-purple-50 text-purple-700 border-purple-200 dark:bg-purple-950/40 dark:text-purple-300 dark:border-purple-800">
                                active override
                              </Badge>
                            )}
                          </td>
                          <td
                            className="px-2 py-2 text-right tabular-nums text-muted-foreground"
                            title={
                              s.n > 0 && source !== "paper"
                                ? `${s.paper_n ?? 0} live paper + ${s.backtest_n ?? 0} backtest (effective N=${s.effective_n ?? s.n})`
                                : undefined
                            }
                          >
                            <div>{s.n}</div>
                            {showSplit && (
                              <div className="text-[10px] leading-tight text-muted-foreground/80">
                                {s.paper_n} live · {s.backtest_n} bt
                              </div>
                            )}
                          </td>
                          <td className="px-2 py-2 text-right tabular-nums">
                            {s.n > 0 ? `${(s.win_rate * 100).toFixed(0)}%` : "—"}
                          </td>
                          <td className="px-2 py-2 text-right tabular-nums text-muted-foreground">
                            {s.n > 0 ? `${(s.wilson_lower_80 * 100).toFixed(0)}%` : "—"}
                          </td>
                          <td className={`px-2 py-2 text-right tabular-nums ${s.avg_return_5d_pct > 0 ? "text-green-700" : s.avg_return_5d_pct < 0 ? "text-red-700" : ""}`}>
                            {s.n > 0 ? `${s.avg_return_5d_pct > 0 ? "+" : ""}${s.avg_return_5d_pct.toFixed(2)}%` : "—"}
                          </td>
                          <td className="px-2 py-2 text-right tabular-nums">
                            {(() => {
                              const needTwo =
                                Math.abs(s.suggested_weight - liveWeight) >= 0.01 &&
                                Math.abs(s.suggested_weight - liveWeight) < 0.05 &&
                                liveWeight.toFixed(1) === s.suggested_weight.toFixed(1);
                              const dec = needTwo ? 2 : 1;
                              return (
                                <>
                                  <span className={overridden ? "line-through text-muted-foreground" : ""}>
                                    {s.current_weight > 0 ? "+" : ""}{s.current_weight.toFixed(dec)}
                                  </span>
                                  {overridden && (
                                    <span className="ml-1 font-semibold text-purple-700 dark:text-purple-400">
                                      {liveWeight > 0 ? "+" : ""}{liveWeight.toFixed(dec)}
                                    </span>
                                  )}
                                </>
                              );
                            })()}
                          </td>
                          <td className="px-2 py-2 text-right tabular-nums">
                            {(() => {
                              const needTwo =
                                Math.abs(s.suggested_weight - liveWeight) >= 0.01 &&
                                Math.abs(s.suggested_weight - liveWeight) < 0.05 &&
                                liveWeight.toFixed(1) === s.suggested_weight.toFixed(1);
                              const dec = needTwo ? 2 : 1;
                              return s.verdict === "INSUFFICIENT_DATA" ? (
                                <span className="text-muted-foreground">—</span>
                              ) : pendingAction === "applied" ? (
                                <span className="text-purple-700 dark:text-purple-400 font-medium">
                                  {s.suggested_weight > 0 ? "+" : ""}{s.suggested_weight.toFixed(dec)}
                                </span>
                              ) : (
                                <span className={pendingDelta > 0 ? "text-green-700 font-semibold" : pendingDelta < 0 ? "text-red-700 font-semibold" : ""}>
                                  {s.suggested_weight > 0 ? "+" : ""}{s.suggested_weight.toFixed(dec)}
                                  {Math.abs(pendingDelta) >= 0.05 && (
                                    <span className="text-xs ml-1">
                                      ({pendingDelta > 0 ? "+" : ""}{pendingDelta.toFixed(dec)})
                                    </span>
                                  )}
                                </span>
                              );
                            })()}
                          </td>
                          <td className="px-4 py-2">
                            {pendingAction === "applied" && (
                              <Badge variant="outline" className="bg-purple-50 text-purple-700 border-purple-200 dark:bg-purple-950/40 dark:text-purple-300 dark:border-purple-800 text-xs">
                                <CheckCircle2 className="h-3 w-3 mr-1" /> Applied
                              </Badge>
                            )}
                            {pendingAction === "boost" && (
                              <Badge variant="outline" className="bg-green-50 text-green-700 border-green-200 dark:bg-green-950/40 dark:text-green-300 dark:border-green-800 text-xs">
                                <TrendingUp className="h-3 w-3 mr-1" /> {liveWeight < 0 ? "Strengthen" : "Boost"}
                              </Badge>
                            )}
                            {pendingAction === "dial_down" && (
                              <Badge variant="outline" className="bg-red-50 text-red-700 border-red-200 dark:bg-red-950/40 dark:text-red-300 dark:border-red-800 text-xs">
                                <TrendingDown className="h-3 w-3 mr-1" /> {liveWeight < 0 ? "Soften" : "Dial down"}
                              </Badge>
                            )}
                            {pendingAction === "keep" && (
                              <Badge variant="outline" className="bg-blue-50 text-blue-700 border-blue-200 dark:bg-blue-950/40 dark:text-blue-300 dark:border-blue-800 text-xs">
                                <CheckCircle2 className="h-3 w-3 mr-1" /> Keep
                              </Badge>
                            )}
                            {pendingAction === "insufficient" && (
                              <Badge variant="outline" className="text-muted-foreground text-xs">
                                <Minus className="h-3 w-3 mr-1" /> Need ≥10 trades
                              </Badge>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </CardContent>
          </Card>

          {/* Step 2: Market-Condition (Regime) Performance & Overrides */}
          <Card>
            <CardHeader className="flex flex-row items-center justify-between flex-wrap gap-2">
              <div>
                <CardTitle className="text-base">Step 2: Performance by Market Condition</CardTitle>
                <p className="text-xs text-muted-foreground mt-1">
                  Some signals thrive in Bull or High-Volatility markets but fail in Sideways chop. Signals flagged <span className="text-amber-700 font-medium">Regime-sensitive</span> vary by &gt;20% across conditions.
                </p>
              </div>
              <div className="flex items-center gap-2">
                {source !== "paper" && (
                  <Button onClick={handleBackfillBacktest} size="sm" variant="outline" disabled={backfillingBt}>
                    {backfillingBt && <Loader2 className="h-3 w-3 animate-spin mr-1" />}
                    Sync Backtest Regimes
                  </Button>
                )}
                <Button onClick={backfillRegimes} size="sm" variant="outline">
                  Tag Paper Regimes
                </Button>
              </div>
            </CardHeader>
            <CardContent className="p-0">
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead className="bg-muted/50 border-y">
                    <tr className="text-left">
                      <th className="px-4 py-2 font-medium">Signal</th>
                      {(regimeData?.regimes || ["BULL", "BEAR", "SIDEWAYS", "HIGH_VOL"]).map((r) => (
                        <th key={r} className={`px-2 py-2 font-medium text-right ${REGIME_COLORS[r]}`}>
                          {REGIME_LABELS[r] || r}
                        </th>
                      ))}
                      <th className="px-2 py-2 font-medium text-right" title="Difference between best and worst market condition (for regimes with ≥5 trades)">
                        Gap
                      </th>
                      <th className="px-4 py-2 font-medium">Takeaway</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(!regimeData || regimeData.by_signal.length === 0) && (
                      <tr>
                        <td colSpan={7} className="text-center py-8 text-muted-foreground text-xs">
                          {regimeData?.total_tagged_trades === 0
                            ? "No trades are tagged with market conditions yet — click 'Tag Paper Regimes' above."
                            : "No settled trades in window."}
                        </td>
                      </tr>
                    )}
                    {regimeData?.by_signal.map((s) => {
                      const eligibleRegimes = Object.entries(s.by_regime).filter(
                        ([, st]) => st && st.n >= 5 && st.win_rate != null,
                      );
                      const bestRegime = eligibleRegimes.sort(
                        (a, b) => (b[1].win_rate ?? 0) - (a[1].win_rate ?? 0),
                      )[0];
                      return (
                        <tr key={s.weight_key} className="border-b hover:bg-muted/30">
                          <td className="px-4 py-2 font-medium">
                            {s.signal_type}
                            {s.is_regime_dependent && (
                              <Badge variant="outline" className="ml-2 text-xs bg-amber-50 text-amber-700 border-amber-200 dark:bg-amber-950/40 dark:text-amber-300 dark:border-amber-800">
                                Regime-sensitive
                              </Badge>
                            )}
                          </td>
                          {regimeData.regimes.map((regime) => {
                            const stats = s.by_regime[regime];
                            if (!stats || stats.n === 0) {
                              return (
                                <td key={regime} className="px-2 py-2 text-right text-muted-foreground text-xs">
                                  —
                                </td>
                              );
                            }
                            const wr = stats.win_rate ?? 0;
                            return (
                              <td key={regime} className="px-2 py-2 text-right tabular-nums">
                                <span className={`${wr >= 0.55 ? "text-green-700 font-semibold" : wr <= 0.40 ? "text-red-700 font-semibold" : ""}`}>
                                  {(wr * 100).toFixed(0)}%
                                </span>
                                <span className="text-xs text-muted-foreground ml-1">
                                  ({stats.n})
                                </span>
                              </td>
                            );
                          })}
                          <td className="px-2 py-2 text-right tabular-nums">
                            {s.regime_spread != null ? (
                              <span className={s.is_regime_dependent ? "text-amber-700 font-semibold" : "text-muted-foreground"}>
                                {(s.regime_spread * 100).toFixed(0)}%
                              </span>
                            ) : (
                              <span className="text-muted-foreground text-xs">—</span>
                            )}
                          </td>
                          <td className="px-4 py-2 text-xs text-muted-foreground">
                            {s.is_regime_dependent && bestRegime
                              ? `Best in ${REGIME_LABELS[bestRegime[0]] || bestRegime[0]} (${((bestRegime[1].win_rate ?? 0) * 100).toFixed(0)}%${bestRegime[1].n < 10 ? `, n=${bestRegime[1].n}` : ""})`
                              : s.regime_spread != null
                              ? "Consistent across markets"
                              : "Needs ≥5 trades in 2+ conditions"}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              {/* Integrated Regime Auto-Tuning Section */}
              <div className="p-5 border-t bg-muted/15 space-y-4">
                <div className="flex items-center justify-between flex-wrap gap-2">
                  <div>
                    <h3 className="text-sm font-semibold">Auto-Adjust Weights by Market Condition</h3>
                    <p className="text-xs text-muted-foreground">
                      Optional: apply regime-specific overrides so the recommender automatically adapts to Bull, Bear, Sideways, or High-Volatility days.
                    </p>
                  </div>
                  <div className="flex items-center gap-2">
                    <Button onClick={applyAllRegimeWeights} disabled={applying || pendingRegimeSuggestions === 0} size="sm">
                      {applying ? <Loader2 className="h-3 w-3 animate-spin mr-1" /> : <Sparkles className="h-3 w-3 mr-1" />}
                      {pendingRegimeSuggestions > 0
                        ? `Apply Regime Rules (${pendingRegimeSuggestions})`
                        : totalRegimeSuggestions > 0 && regimeOverrideCount > 0
                        ? "All Regime Rules Applied"
                        : "No Regime Rules Needed"}
                    </Button>
                    <Button onClick={resetAllRegimeWeights} disabled={applying || regimeOverrideCount === 0} size="sm" variant="outline">
                      <Undo2 className="h-3 w-3 mr-1" />
                      Reset Regime Rules
                    </Button>
                  </div>
                </div>

                <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-3">
                  {(["BULL", "BEAR", "SIDEWAYS", "HIGH_VOL"] as const).map((regime) => {
                    const sugg = regimeSuggestions?.by_regime[regime] || {};
                    const active = activeRegimeWeights[regime] || {};
                    const suggEntries = Object.entries(sugg);
                    const suggCount = suggEntries.length;
                    const activeCount = Object.keys(active).length;
                    const pendingCount = suggEntries.filter(
                      ([k, info]) => !(k in active) || Math.abs(active[k] - info.suggested) >= 0.05,
                    ).length;
                    return (
                      <div key={regime} className="border rounded-lg p-3 bg-background">
                        <div className="flex items-center justify-between mb-1.5">
                          <span className={`text-sm font-semibold ${REGIME_COLORS[regime]}`}>
                            {REGIME_LABELS[regime] || regime}
                          </span>
                          {activeCount > 0 && (
                            <Badge variant="outline" className="text-xs bg-purple-50 text-purple-700 border-purple-200 dark:bg-purple-950/40 dark:text-purple-300 dark:border-purple-800">
                              {activeCount} active
                            </Badge>
                          )}
                        </div>
                        <p className="text-xs text-muted-foreground mb-2">
                          {suggCount === 0
                            ? "No clear override needed (or <5 trades)"
                            : pendingCount === 0 && activeCount > 0
                            ? `All ${suggCount} rule${suggCount > 1 ? "s" : ""} active ✓`
                            : `${pendingCount} new · ${suggCount} total`}
                        </p>
                        {suggCount > 0 && (
                          <ul className="text-xs space-y-1">
                            {suggEntries.slice(0, 4).map(([key, info]) => {
                              const alreadyApplied = key in active && Math.abs(active[key] - info.suggested) < 0.05;
                              const label = key
                                .split("_")
                                .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
                                .join(" ");
                              const sameAtOne =
                                Math.abs(info.suggested - info.current) >= 0.01 &&
                                info.current.toFixed(1) === info.suggested.toFixed(1);
                              const dec = sameAtOne ? 2 : 1;
                              return (
                                <li key={key} className="flex items-center justify-between gap-2">
                                  <span className="text-muted-foreground truncate" title={key}>{label}</span>
                                  {alreadyApplied ? (
                                    <span className="tabular-nums whitespace-nowrap font-medium text-purple-700 dark:text-purple-400">
                                      {active[key].toFixed(dec)} ✓
                                    </span>
                                  ) : (
                                    <span className="tabular-nums whitespace-nowrap">
                                      <span className="text-muted-foreground">{info.current.toFixed(dec)}</span>
                                      {" → "}
                                      <span className={info.delta > 0 ? "text-green-700 font-semibold" : "text-red-700 font-semibold"}>
                                        {info.suggested.toFixed(dec)}
                                      </span>
                                    </span>
                                  )}
                                </li>
                              );
                            })}
                          </ul>
                        )}
                      </div>
                    );
                  })}
                </div>
              </div>
            </CardContent>
          </Card>

          <HelpSection title="How Signal Tuning & Safe Win Rate Work" items={helpItems} />
        </TabsContent>

        <TabsContent value="shadow" className="mt-4">
          <ShadowTradesPanel />
        </TabsContent>

        <TabsContent value="verdict" className="mt-4">
          <VerdictCalibrationPanel />
        </TabsContent>

        <TabsContent value="confidence" className="mt-4">
          <ConfidenceCalibrationPanel backtestRuns={backtestRuns} />
        </TabsContent>

        <TabsContent value="memory" className="space-y-8 mt-4">
          <LearningInsightsPanel />
          <div className="border-t border-border pt-6">
            <MemoryAdminPanel />
          </div>
        </TabsContent>

        <TabsContent value="council" className="space-y-4 mt-4">
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <Card>
              <CardHeader className="pb-3">
                <CardTitle className="text-base flex items-center justify-between gap-2">
                  <span className="flex items-center gap-2">
                    <Cpu className="h-4 w-4 text-purple-500" />
                    Self-Learning AI Council Weights
                  </span>
                  <Badge variant="outline" className="font-mono text-xs">
                    {councilData?.available_models?.length ?? 0} Active Keys
                  </Badge>
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-2.5 text-sm">
                <p className="text-xs text-muted-foreground">
                  Council members vote on single-stock 8-Layer Capital Guard evaluations and automatically adapt weights based on win rate.
                </p>
                {councilData?.weights ? (
                  <div className="space-y-2">
                    {Object.values(councilData.weights).map((w) => (
                      <div key={w.model_id} className="flex items-center justify-between rounded-md border px-3 py-2 text-xs">
                        <div className="flex items-center gap-2">
                          <span className="font-semibold">{w.model_id}</span>
                          <Badge
                            variant="outline"
                            className={`text-[10px] ${
                              w.configured
                                ? "border-emerald-500/40 text-emerald-700 dark:text-emerald-300"
                                : "text-muted-foreground"
                            }`}
                          >
                            {w.configured ? "Configured" : "Key Unset"}
                          </Badge>
                        </div>
                        <span className="font-mono">
                          weight <b>{w.weight.toFixed(2)}</b> · WR {w.win_rate_pct ?? "—"}%
                        </span>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="text-xs text-muted-foreground">Loading AI Council weights...</p>
                )}
                <div className="pt-2">
                  <Link
                    href="/technicals"
                    className={buttonVariants({ variant: "outline", size: "sm", className: "gap-1.5 text-xs" })}
                  >
                    Test Council in Technicals &amp; Guard <ArrowRight className="h-3 w-3" />
                  </Link>
                </div>
              </CardContent>
            </Card>

            <Card>
              <CardHeader className="pb-3">
                <CardTitle className="text-base flex items-center justify-between gap-2">
                  <span className="flex items-center gap-2">
                    <Radar className="h-4 w-4 text-primary" />
                    Hybrid LightGBM v2 Swing Model Summary
                  </span>
                  <Badge variant="secondary" className="font-mono text-xs">
                    {swingScorecard?.model_meta?.model_version || (swingScorecard?.model_trained ? "lgbm_v2" : "Untrained")}
                  </Badge>
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-3 text-xs">
                <div className="grid grid-cols-2 gap-3">
                  <div className="rounded-lg border p-3 bg-muted/30">
                    <div className="text-muted-foreground">Purged OOS 10D Top-10%</div>
                    <div className="text-lg font-bold font-mono text-emerald-600 dark:text-emerald-400">
                      {swingScorecard?.model_meta?.oos_metrics?.d10?.top_10_win_rate_pct ?? "—"}%
                    </div>
                    <div className="text-[11px] font-mono text-muted-foreground">
                      AUC {swingScorecard?.model_meta?.oos_metrics?.d10?.auc ?? "—"}
                    </div>
                  </div>
                  <div className="rounded-lg border p-3 bg-muted/30">
                    <div className="text-muted-foreground">Live Ledger Auto-Grader</div>
                    <div className="text-lg font-bold font-mono">
                      {swingScorecard?.live_ledger?.hit_rate_10d_pct != null
                        ? `${swingScorecard.live_ledger.hit_rate_10d_pct}%`
                        : `${swingScorecard?.live_ledger?.total_logged ?? 0} Logged`}
                    </div>
                    <div className="text-[11px] font-mono text-muted-foreground">
                      {swingScorecard?.live_ledger?.graded_10d_count ?? 0} graded 10D
                    </div>
                  </div>
                </div>
                {swingScorecard?.model_meta && (
                  <p className="text-muted-foreground font-mono">
                    Trained on {swingScorecard.model_meta.stock_count} NSE stocks · {swingScorecard.model_meta.feature_count} features ·{" "}
                    {swingScorecard.model_meta.purge_gap_bars}-bar purge gap.
                  </p>
                )}
                <div className="pt-1">
                  <Link
                    href="/predictor?tab=scorecard"
                    className={buttonVariants({ size: "sm", className: "gap-1.5 text-xs" })}
                  >
                    Open Full Model Scorecard &amp; Retrain <ArrowRight className="h-3 w-3" />
                  </Link>
                </div>
              </CardContent>
            </Card>
          </div>
        </TabsContent>
      </Tabs>
    </div>
  );
}
