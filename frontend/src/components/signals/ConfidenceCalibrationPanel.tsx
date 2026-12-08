"use client";

import { useCallback, useEffect, useState } from "react";
import { getConfidenceCalibration, listRecommenderBacktests } from "@/lib/api";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { HelpSection } from "@/components/HelpSection";
import {
  Loader2,
  RefreshCw,
  Gauge,
  TrendingUp,
  TrendingDown,
  CheckCircle2,
  AlertTriangle,
  type LucideIcon,
} from "lucide-react";
import { toast } from "sonner";

type CalibrationSource = "blended" | "backtest" | "paper";

type BacktestRunSummary = {
  run_id: string;
  trade_date: string;
  start_date?: string | null;
  end_date?: string | null;
  signals: number;
};

type Bin = {
  label: string;
  low: number;
  high: number;
  n: number;
  predicted_avg: number | null;
  actual_win_rate: number | null;
  gap: number | null;
};
type Calibration = {
  lookback_days: number;
  source?: string;
  backtest_run_id?: string | null;
  horizon_days?: number;
  paper_n?: number;
  backtest_n?: number;
  n: number;
  brier_score: number | null;
  brier_baseline_50?: number;
  brier_improvement_pct?: number | null;
  calibration_quality: string;
  overall_predicted_avg?: number | null;
  overall_actual_win_rate?: number | null;
  calibration_gap?: number | null;
  verdict: string;
  bins: Bin[];
};

const helpItems = [
  {
    question: "What does this measure?",
    answer:
      "The recommender outputs a `success_probability` (e.g., 65%) for every pick. This section checks if that number is honest:\n\n  • If it says 65% and trades actually win 65% of the time → well-calibrated, trustworthy\n  • If it says 65% but trades only win 50% → overconfident, the number is inflated\n  • If it says 65% but trades win 75% → underconfident, you should size up",
  },
  {
    question: "What is Brier score?",
    answer:
      "A single number that measures how good your probability predictions are.\n\n  brier = mean((predicted_prob - actual_outcome)²)\n\nLower is better. Reference points:\n  • 0.00  = perfect\n  • 0.15  = excellent\n  • 0.20  = good\n  • 0.25  = fair (always-predict-50% baseline)\n  • >0.25 = worse than guessing",
  },
  {
    question: "What is the reliability diagram?",
    answer:
      "Bins trades by predicted probability (50-60%, 60-70%, etc.) and shows actual win rate per bucket.\n\nA perfectly calibrated system has bars equal to the bucket midpoint. Overconfidence shows as bars BELOW the midpoint.",
  },
  {
    question: "How is the verdict computed?",
    answer:
      "Compares the overall mean predicted probability to the overall actual win rate:\n\n  • |gap| ≤ 5%   → well-calibrated, trust the numbers\n  • gap < -5%   → overconfident, derate stated probabilities by the gap\n  • gap > +5%   → underconfident, the engine is conservative",
  },
];

const QUALITY_STYLES: Record<string, string> = {
  excellent: "bg-green-100 text-green-800 border-green-300",
  good: "bg-green-50 text-green-700 border-green-200 dark:bg-green-950/40 dark:text-green-300 dark:border-green-800",
  fair: "bg-amber-50 text-amber-700 border-amber-300 dark:bg-amber-950/40 dark:text-amber-300 dark:border-amber-800",
  poor: "bg-red-50 text-red-700 border-red-300 dark:bg-red-950/40 dark:text-red-300 dark:border-red-800",
  no_data: "bg-muted text-muted-foreground border",
  no_valid_data: "bg-muted text-muted-foreground border",
};

const VERDICT_STYLES: Record<string, { color: string; icon: LucideIcon; label: string }> = {
  well_calibrated: { color: "text-green-700", icon: CheckCircle2, label: "Well-calibrated" },
  overconfident: { color: "text-red-700", icon: TrendingDown, label: "Overconfident" },
  underconfident: { color: "text-amber-700", icon: TrendingUp, label: "Underconfident" },
  no_data: { color: "text-muted-foreground", icon: AlertTriangle, label: "No data" },
};

function pct(x: number | null | undefined, digits = 0): string {
  if (x === null || x === undefined) return "—";
  return `${(x * 100).toFixed(digits)}%`;
}

export function ConfidenceCalibrationPanel({
  backtestRuns: propBacktestRuns,
}: {
  backtestRuns?: BacktestRunSummary[];
}) {
  const [data, setData] = useState<Calibration | null>(null);
  const [loading, setLoading] = useState(true);
  const [windowDays, setWindowDays] = useState(365);
  const [source, setSource] = useState<CalibrationSource>("blended");
  const [selectedRunId, setSelectedRunId] = useState<string>("");
  const [horizonDays, setHorizonDays] = useState<number>(5);
  const [localRuns, setLocalRuns] = useState<BacktestRunSummary[]>([]);

  const backtestRuns = propBacktestRuns && propBacktestRuns.length > 0 ? propBacktestRuns : localRuns;

  useEffect(() => {
    if (propBacktestRuns && propBacktestRuns.length > 0) return;
    listRecommenderBacktests()
      .then((runs) => {
        if (Array.isArray(runs)) setLocalRuns(runs as BacktestRunSummary[]);
      })
      .catch(() => {});
  }, [propBacktestRuns]);

  const fetchData = useCallback(
    () =>
      getConfidenceCalibration(windowDays, source, selectedRunId || null, horizonDays)
        .then((r) => setData(r as Calibration))
        .catch((e) => toast.error(e.message || "Failed to load calibration"))
        .finally(() => setLoading(false)),
    [windowDays, source, selectedRunId, horizonDays],
  );

  const load = () => {
    setLoading(true);
    return fetchData();
  };

  useEffect(() => {
    fetchData();
  }, [fetchData]);

  const verdict = data ? VERDICT_STYLES[data.verdict] || VERDICT_STYLES.no_data : VERDICT_STYLES.no_data;
  const VerdictIcon = verdict.icon;
  const activeBins = data?.bins.filter((b) => b.n > 0) ?? [];

  return (
    <div className="space-y-5">
      <div className="flex items-center justify-between flex-wrap gap-3 bg-muted/30 border rounded-lg p-3">
        <div>
          <h2 className="text-base font-semibold flex items-center gap-2">
            <Gauge className="h-4 w-4 text-cyan-600" />
            Confidence Check (Win Odds Audit)
          </h2>
          <p className="text-xs text-muted-foreground mt-0.5">
            Are the engine&apos;s predicted win probabilities honest, or inflated?
          </p>
        </div>
        <div className="flex items-center gap-2 flex-wrap">
          <select
            aria-label="Confidence calibration source"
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
                  {run.run_id} · {run.start_date || run.trade_date}→{run.end_date || run.trade_date}
                </option>
              ))}
            </select>
          )}
          <select
            aria-label="Evaluation horizon"
            className="border rounded-md px-2 py-1 text-xs sm:text-sm bg-background"
            value={horizonDays}
            onChange={(e) => {
              setLoading(true);
              setHorizonDays(parseInt(e.target.value, 10));
            }}
          >
            <option value={5}>+5d Horizon</option>
            <option value={10}>+10d Horizon</option>
            <option value={15}>+15d Horizon (Backtest)</option>
            <option value={30}>+30d Horizon (Backtest)</option>
          </select>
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
      {data && data.n > 0 && (
        <div className="rounded-lg border border-cyan-200 bg-cyan-50/40 dark:border-cyan-800 dark:bg-cyan-950/20 px-4 py-3 text-sm">
          <p className="font-medium text-foreground">
            {data.verdict === "overconfident"
              ? `Overconfident by ${Math.abs((data.calibration_gap ?? 0) * 100).toFixed(1)}%: Over +${data.horizon_days ?? horizonDays}d, the engine predicted ${pct(data.overall_predicted_avg, 1)} win odds on average, but actually won ${pct(data.overall_actual_win_rate, 1)}. Mentally trim stated win odds by ~${Math.round(Math.abs((data.calibration_gap ?? 0) * 100))}%.`
              : data.verdict === "underconfident"
              ? `Conservative by +${Math.abs((data.calibration_gap ?? 0) * 100).toFixed(1)}%: Actual win rate (${pct(data.overall_actual_win_rate, 1)}) beat what the engine claimed (${pct(data.overall_predicted_avg, 1)}).`
              : `Well-calibrated: Predicted win odds (${pct(data.overall_predicted_avg, 1)}) match actual outcomes (${pct(data.overall_actual_win_rate, 1)}) within ±5%.`}
          </p>
        </div>
      )}

      <Card>
        <CardContent className="p-5">
          <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
            <div>
              <p className="text-xs text-muted-foreground">Honesty Verdict (+{data?.horizon_days ?? horizonDays}d)</p>
              <div className="flex items-center gap-2 mt-1">
                <VerdictIcon className={`h-5 w-5 ${verdict.color}`} />
                <span className={`text-base font-semibold ${verdict.color}`}>{verdict.label}</span>
              </div>
              <p className="text-xs text-muted-foreground mt-1">
                Reality vs claim: {data?.calibration_gap != null
                  ? `${data.calibration_gap > 0 ? "+" : ""}${(data.calibration_gap * 100).toFixed(1)}%`
                  : "—"}
              </p>
            </div>
            <div>
              <p className="text-xs text-muted-foreground" title="Mean squared probability error. 0 = perfect, 0.25 = coin flip">
                Error Score (Brier)
              </p>
              <p className="text-2xl font-bold">{data?.brier_score?.toFixed(3) ?? "—"}</p>
              <Badge variant="outline" className={`text-xs ${QUALITY_STYLES[data?.calibration_quality || "no_data"]}`}>
                {data?.calibration_quality?.replace(/_/g, " ") || "no data"} · &lt;0.20 good
              </Badge>
            </div>
            <div>
              <p className="text-xs text-muted-foreground">Skill vs 50/50 Guess</p>
              <p className="text-2xl font-bold">
                {data?.brier_improvement_pct != null
                  ? `${data.brier_improvement_pct > 0 ? "+" : ""}${data.brier_improvement_pct.toFixed(1)}%`
                  : "—"}
              </p>
              <p className="text-xs text-muted-foreground">Higher = better probability edge</p>
            </div>
            <div>
              <p className="text-xs text-muted-foreground">Trades checked</p>
              <p className="text-2xl font-bold">{data?.n ?? 0}</p>
              <p className="text-xs text-muted-foreground">
                {source === "paper"
                  ? `${data?.paper_n ?? data?.n ?? 0} live trades`
                  : source === "backtest"
                  ? `${data?.backtest_n ?? data?.n ?? 0} backtest rows`
                  : `${data?.paper_n ?? 0} live · ${data?.backtest_n ?? 0} bt`}
              </p>
            </div>
          </div>

          {data && data.n > 0 && (
            <div className="grid grid-cols-2 gap-4 mt-4 pt-4 border-t">
              <div>
                <p className="text-xs text-muted-foreground">Engine claimed (avg win odds)</p>
                <p className="text-xl font-semibold">{pct(data.overall_predicted_avg, 1)}</p>
              </div>
              <div>
                <p className="text-xs text-muted-foreground">Actual outcome (real win rate)</p>
                <p className="text-xl font-semibold">{pct(data.overall_actual_win_rate, 1)}</p>
              </div>
            </div>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">Reliability Diagram</CardTitle>
          <p className="text-xs text-muted-foreground">
            For each predicted-probability bin, blue = what the engine claimed, gold = actual win rate. Perfect calibration = bars match.
          </p>
        </CardHeader>
        <CardContent>
          {activeBins.length === 0 ? (
            <div className="text-center text-muted-foreground py-12 text-sm">
              {loading ? <Loader2 className="h-5 w-5 animate-spin inline" /> : "No settled observations in window."}
            </div>
          ) : (
            <div className="space-y-3">
              {activeBins.map((bin) => {
                const predPct = (bin.predicted_avg ?? 0) * 100;
                const actualPct = (bin.actual_win_rate ?? 0) * 100;
                const gap = bin.gap ?? 0;
                return (
                  <div key={bin.label}>
                    <div className="flex items-center justify-between text-xs mb-1">
                      <span className="font-medium">{bin.label} <span className="text-muted-foreground">(n={bin.n})</span></span>
                      <span className={gap < -0.05 ? "text-red-700" : gap > 0.05 ? "text-amber-700" : "text-muted-foreground"}>
                        gap {gap > 0 ? "+" : ""}{(gap * 100).toFixed(1)}%
                      </span>
                    </div>
                    <div className="space-y-1">
                      <div className="flex items-center gap-2">
                        <span className="text-xs text-blue-700 w-20 flex-shrink-0">predicted</span>
                        <div className="flex-1 bg-muted rounded h-5 overflow-hidden relative">
                          <div className="bg-blue-500 h-full" style={{ width: `${predPct}%` }} />
                          <span className="absolute inset-0 flex items-center px-2 text-xs font-medium">
                            {predPct.toFixed(0)}%
                          </span>
                        </div>
                      </div>
                      <div className="flex items-center gap-2">
                        <span className="text-xs text-amber-700 w-20 flex-shrink-0">actual</span>
                        <div className="flex-1 bg-muted rounded h-5 overflow-hidden relative">
                          <div className="bg-amber-500 h-full" style={{ width: `${actualPct}%` }} />
                          <span className="absolute inset-0 flex items-center px-2 text-xs font-medium">
                            {actualPct.toFixed(0)}%
                          </span>
                        </div>
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">Per-Bin Breakdown</CardTitle>
        </CardHeader>
        <CardContent className="p-0">
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="bg-muted/50 border-y">
                <tr className="text-left">
                  <th className="px-4 py-2 font-medium">Probability bin</th>
                  <th className="px-2 py-2 font-medium text-right">N</th>
                  <th className="px-2 py-2 font-medium text-right">Predicted avg</th>
                  <th className="px-2 py-2 font-medium text-right">Actual win rate</th>
                  <th className="px-4 py-2 font-medium text-right">Gap</th>
                </tr>
              </thead>
              <tbody>
                {data?.bins.map((bin) => (
                  <tr key={bin.label} className="border-b hover:bg-muted/30">
                    <td className="px-4 py-2 font-medium">{bin.label}</td>
                    <td className="px-2 py-2 text-right tabular-nums text-muted-foreground">{bin.n}</td>
                    <td className="px-2 py-2 text-right tabular-nums">{pct(bin.predicted_avg, 1)}</td>
                    <td className="px-2 py-2 text-right tabular-nums">{pct(bin.actual_win_rate, 1)}</td>
                    <td className="px-4 py-2 text-right tabular-nums">
                      {bin.gap == null ? (
                        <span className="text-muted-foreground">—</span>
                      ) : (
                        <span className={bin.gap < -0.05 ? "text-red-700 font-semibold" : bin.gap > 0.05 ? "text-amber-700 font-semibold" : "text-muted-foreground"}>
                          {bin.gap > 0 ? "+" : ""}{(bin.gap * 100).toFixed(1)}%
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </CardContent>
      </Card>

      <HelpSection items={helpItems} />
    </div>
  );
}
