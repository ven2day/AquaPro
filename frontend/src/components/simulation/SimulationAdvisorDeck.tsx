"use client";

import { useState } from "react";
import Link from "next/link";
import { cviewUrl } from "@/lib/cview";
import { openPaperTrade, runSimulationAIAdvisor } from "@/lib/api";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import {
  Rocket,
  Sparkles,
  Loader2,
  CheckCircle2,
  AlertTriangle,
  Ban,
  CandlestickChart,
  Brain,
  PlusCircle,
  ChevronDown,
  ChevronUp,
  TrendingUp,
  TrendingDown,
  Target,
  Globe,
  ShieldAlert,
  ExternalLink,
} from "lucide-react";
import { toast } from "sonner";
import { errorMessage } from "@/lib/utils";

export interface DecisionHorizonStats {
  horizon?: string;
  count: number;
  wins: number;
  losses: number;
  win_rate: number;
  avg_return: number;
  median_return?: number;
  best?: number;
  worst?: number;
}

export interface SignalRankRow {
  signal: string;
  horizon: string;
  count: number;
  win_rate: number;
  avg_return: number;
}

export interface StopRecoveryStats {
  stopped_total: number;
  recovered_any?: number;
  recovered_10d: number;
  recovered_10d_matured?: number;
  recovered_10d_pct: number;
  recovered_15d: number;
  recovered_15d_matured?: number;
  recovered_15d_pct: number;
  recovered_30d: number;
  recovered_30d_matured?: number;
  recovered_30d_pct: number;
  strong_recovered_30d: number;
  avg_stopped_15d?: number | null;
  avg_stopped_30d?: number | null;
  avg_tight_sl_pct?: number | null;
  recommended_sl_pct?: number | null;
}

export interface SimulationDecisionSummary {
  universe: string;
  launch_status: "GO" | "SELECTIVE" | "CALIBRATING" | string;
  best_horizon: DecisionHorizonStats | null;
  best_signals: string[];
  avoid_signals: string[];
  signal_ranking: SignalRankRow[];
  rules: string[];
  active_regime?: string | null;
  paper: {
    total_trades: number;
    active: number;
    expired: number;
    horizon_5d: { count: number; win_rate: number; avg_return: number };
    horizon_10d: { count: number; win_rate: number; avg_return: number };
    horizon_15d?: { count: number; win_rate: number; avg_return: number };
    horizon_30d?: { count: number; win_rate: number; avg_return: number };
  };
  backtest: {
    run_id: string | null;
    start_date: string | null;
    end_date: string | null;
    dates_tested: number;
    total_signals: number;
    available_runs: number;
    stop_recovery?: StopRecoveryStats | null;
  };
  forward: {
    enabled: boolean;
    overall: {
      open_trades: number;
      closed_trades: number;
      win_rate: number;
      realized_pnl_inr: number;
      unrealized_pnl_inr: number;
      max_drawdown_pct: number;
    };
    best_strategy: {
      strategy: string;
      label: string;
      win_rate: number;
      profit_factor: number;
      net_pnl_inr: number;
    } | null;
  };
}

interface RecommendedTrade {
  ticker: string;
  action: string;
  signal: string;
  horizon: string;
  score: number;
  entry_price: number;
  suggested_sl_pct?: number | null;
  catalyst_note?: string | null;
  rationale: string;
}

interface WebCitation {
  title: string;
  url: string;
}

interface AdvisorAnalysis {
  launch_status: string;
  confidence_score?: number;
  headline: string;
  best_horizon: string;
  best_signals: string[];
  avoid_signals: string[];
  stop_loss_guidance?: string | null;
  swing_behavior_analysis?: string | null;
  executive_summary: string;
  trade_selection_rules: string[];
  risk_warnings: string[];
  recommended_trades: RecommendedTrade[];
}

interface AdvisorResponse {
  ok: boolean;
  mode: "ai" | "quant_fallback";
  fallback_reason?: string | null;
  model: string;
  cost_usd: number;
  cost_inr: number;
  latency_ms: number;
  web_grounding_used?: boolean;
  web_citations?: WebCitation[];
  analysis: AdvisorAnalysis;
}

interface SimulationAdvisorDeckProps {
  summary: SimulationDecisionSummary | null;
  universe: string;
  activeBacktestRunId: string | null;
  onPaperTradeOpened?: () => void;
  externalTriggerCount?: number;
}

function verdictStyle(status: string): string {
  const s = (status || "").toUpperCase();
  if (s === "GO") {
    return "bg-emerald-500/15 text-emerald-500 border-emerald-500/40";
  }
  if (s === "SELECTIVE") {
    return "bg-amber-500/15 text-amber-500 border-amber-500/40";
  }
  if (s === "STAND_DOWN") {
    return "bg-rose-500/15 text-rose-500 border-rose-500/40";
  }
  return "bg-muted text-muted-foreground border-border";
}

export function SimulationAdvisorDeck({
  summary,
  universe,
  activeBacktestRunId,
  onPaperTradeOpened,
}: SimulationAdvisorDeckProps) {
  const [question, setQuestion] = useState("");
  const [depth, setDepth] = useState<"quick" | "deep">("quick");
  const [webGrounding, setWebGrounding] = useState(false);
  const [running, setRunning] = useState(false);
  const [expanded, setExpanded] = useState(true);
  const [launchingTicker, setLaunchingTicker] = useState<string | null>(null);
  const [advisor, setAdvisor] = useState<AdvisorResponse | null>(null);

  const handleRunAI = async () => {
    setRunning(true);
    setExpanded(true);
    try {
      const res = (await runSimulationAIAdvisor({
        universe,
        backtest_run_id: activeBacktestRunId,
        question: question.trim() || null,
        include_live_picks: true,
        depth,
        web_grounding: webGrounding,
      })) as AdvisorResponse;
      setAdvisor(res);
      if (res.mode === "ai") {
        toast.success(
          `AI Trade Desk brief ready (${res.model}${res.web_grounding_used ? " + Web" : ""} · ₹${res.cost_inr.toFixed(2)})`
        );
      } else {
        toast.info(res.fallback_reason || "Showing ₹0 Quant Decision Matrix");
      }
    } catch (e) {
      toast.error(errorMessage(e, "Failed to run AI Trade Advisor"));
    } finally {
      setRunning(false);
    }
  };

  const handleLaunchPaper = async (trade: RecommendedTrade, tf: "4h" | "1d" = "4h") => {
    setLaunchingTicker(`${trade.ticker}-${tf}`);
    try {
      const res = (await openPaperTrade({
        ticker: trade.ticker,
        source: "recommendation",
        strategy: `AI Simulation Desk (${tf.toUpperCase()} · ${trade.horizon})`,
        signal: trade.signal,
        timeframe: tf,
        score: trade.score,
        notes: `AI Desk rationale: ${trade.rationale}`,
      })) as { ok?: boolean; error?: string; entry_price?: number; timeframe?: string };
      if (res.ok === false) {
        toast.error(res.error || `Could not open ${trade.ticker}`);
      } else {
        toast.success(
          `Launched ${trade.ticker} (${(res.timeframe || tf).toUpperCase()}) @ ₹${res.entry_price ?? trade.entry_price}`
        );
        onPaperTradeOpened?.();
      }
    } catch (e) {
      toast.error(errorMessage(e, `Failed to open paper trade for ${trade.ticker}`));
    } finally {
      setLaunchingTicker(null);
    }
  };

  const statusBadge = advisor?.analysis?.launch_status || summary?.launch_status || "CALIBRATING";
  const signalRanking = summary?.signal_ranking || [];
  const rules = advisor?.analysis?.trade_selection_rules?.length
    ? advisor.analysis.trade_selection_rules
    : summary?.rules || [];

  return (
    <Card className="border-primary/30 bg-gradient-to-br from-card via-card to-primary/[0.04] shadow-sm overflow-hidden">
      <CardHeader className="pb-3 border-b border-border/60">
        <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-3">
          <div className="flex items-start sm:items-center gap-3">
            <div className="h-9 w-9 rounded-lg bg-primary/15 border border-primary/30 flex items-center justify-center shrink-0">
              <Rocket className="h-4 w-4 text-primary" />
            </div>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <CardTitle className="text-base font-bold tracking-tight">
                  AI Trade Selector &amp; Launch Desk
                </CardTitle>
                <Badge variant="outline" className={`text-[11px] font-mono font-semibold ${verdictStyle(statusBadge)}`}>
                  {statusBadge}
                </Badge>
                {summary?.active_regime && (
                  <Badge variant="outline" className="text-[11px] font-mono">
                    REGIME: {summary.active_regime}
                  </Badge>
                )}
                {advisor && (
                  <Badge variant="outline" className="text-[11px] font-mono text-muted-foreground">
                    {advisor.mode === "ai"
                      ? `${advisor.model} · ₹${advisor.cost_inr.toFixed(2)} · ${(advisor.latency_ms / 1000).toFixed(1)}s`
                      : "Quant Fallback · ₹0"}
                  </Badge>
                )}
              </div>
              <p className="text-xs text-muted-foreground mt-0.5">
                Combines Paper Trades, 1Y Backtest (+1d..+30d), and Live Forward Scorecard into clear trade-selection rules and top NSE setups.
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="flex rounded-md border border-border overflow-hidden text-xs">
              <button
                type="button"
                onClick={() => setDepth("quick")}
                className={`px-2.5 py-1.5 font-medium transition-colors ${
                  depth === "quick" ? "bg-primary text-primary-foreground" : "bg-background hover:bg-muted text-muted-foreground"
                }`}
              >
                Quick (~₹0.10)
              </button>
              <button
                type="button"
                onClick={() => setDepth("deep")}
                className={`px-2.5 py-1.5 font-medium transition-colors ${
                  depth === "deep" ? "bg-primary text-primary-foreground" : "bg-background hover:bg-muted text-muted-foreground"
                }`}
              >
                Deep (~₹0.40)
              </button>
            </div>
            <button
              type="button"
              onClick={() => setWebGrounding((v) => !v)}
              title="Enable live Google Search Grounding for NSE news, earnings & macro catalysts"
              className={`inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1.5 text-xs font-medium transition-colors ${
                webGrounding
                  ? "border-sky-500/60 bg-sky-500/15 text-sky-400"
                  : "border-border bg-background hover:bg-muted text-muted-foreground"
              }`}
            >
              <Globe className="h-3.5 w-3.5" />
              Web Catalysts {webGrounding ? "ON" : "OFF"}
            </button>
            <Button
              type="button"
              size="sm"
              onClick={handleRunAI}
              disabled={running}
              className="gap-1.5 font-semibold shadow-sm"
            >
              {running ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Sparkles className="h-3.5 w-3.5" />}
              {running ? "Analyzing Telemetry..." : advisor ? "Refresh AI Brief" : "Run AI Trade Brief"}
            </Button>
            <Button
              type="button"
              size="sm"
              variant="ghost"
              className="h-8 w-8 p-0"
              onClick={() => setExpanded((v) => !v)}
              aria-label={expanded ? "Collapse AI Trade Desk" : "Expand AI Trade Desk"}
            >
              {expanded ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
            </Button>
          </div>
        </div>
      </CardHeader>

      {expanded && (
        <CardContent className="p-4 space-y-4">
          {/* Prompt Bar */}
          <div className="flex flex-col sm:flex-row gap-2">
            <Input
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !running) void handleRunAI();
              }}
              placeholder="Ask the AI desk anything (e.g., 'Why did stops hit early before +15d/+30d rallies? Which SL buffer & hold works best?')"
              className="h-9 text-xs bg-background/80"
              disabled={running}
            />
          </div>

          {/* 2-Column Decision Grid: Signal Edge Matrix (always live) + Execution Rules */}
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-3">
            {/* Signal Edge Matrix */}
            <div className="lg:col-span-5 rounded-lg border border-border/70 bg-background/60 p-3 space-y-2.5">
              <div className="flex items-center justify-between">
                <p className="text-xs font-semibold uppercase tracking-wider text-muted-foreground flex items-center gap-1.5">
                  <Target className="h-3.5 w-3.5 text-primary" />
                  Signal Edge Matrix
                </p>
                <span className="text-[11px] font-mono text-muted-foreground">
                  {summary?.best_horizon ? `+${summary.best_horizon.horizon} focus` : "No backtest yet"}
                </span>
              </div>

              {signalRanking.length === 0 ? (
                <p className="text-xs text-muted-foreground py-3">
                  Run a 1Y Historical Backtest to populate per-signal win rates and expectancy rankings.
                </p>
              ) : (
                <div className="space-y-2">
                  {signalRanking.map((row) => {
                    const take = row.win_rate >= 55 && row.avg_return > 0;
                    const avoid = row.win_rate < 45 || row.avg_return < -0.25;
                    const barColor = take ? "bg-emerald-500" : avoid ? "bg-rose-500" : "bg-amber-500";
                    return (
                      <div key={row.signal} className="space-y-1">
                        <div className="flex items-center justify-between text-xs">
                          <div className="flex items-center gap-1.5">
                            <span className="font-semibold">{row.signal}</span>
                            <Badge
                              variant="outline"
                              className={`text-[10px] px-1.5 py-0 ${
                                take
                                  ? "border-emerald-500/40 text-emerald-500"
                                  : avoid
                                  ? "border-rose-500/40 text-rose-500"
                                  : "border-amber-500/40 text-amber-500"
                              }`}
                            >
                              {take ? "TAKE" : avoid ? "AVOID" : "SELECTIVE"}
                            </Badge>
                          </div>
                          <div className="font-mono tabular-nums text-[11px]">
                            <span className={row.win_rate >= 55 ? "text-emerald-500 font-semibold" : row.win_rate < 45 ? "text-rose-500 font-semibold" : ""}>
                              {row.win_rate}%
                            </span>
                            <span className={`ml-1.5 ${row.avg_return >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
                              ({row.avg_return >= 0 ? "+" : ""}{row.avg_return}%)
                            </span>
                            <span className="text-muted-foreground ml-1">· {row.count}</span>
                          </div>
                        </div>
                        <div className="h-1.5 w-full rounded-full bg-muted overflow-hidden">
                          <div
                            className={`h-full rounded-full transition-all ${barColor}`}
                            style={{ width: `${Math.max(4, Math.min(100, row.win_rate))}%` }}
                          />
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

            {/* Rules + AI Executive Thesis */}
            <div className="lg:col-span-7 rounded-lg border border-border/70 bg-background/60 p-3 space-y-2.5">
              {advisor?.analysis ? (
                <>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="text-sm font-bold text-foreground">{advisor.analysis.headline}</p>
                    <div className="flex items-center gap-2">
                      {advisor.analysis.best_horizon && (
                        <Badge variant="outline" className="text-[11px] font-mono border-primary/40 text-primary">
                          Horizon: {advisor.analysis.best_horizon}
                        </Badge>
                      )}
                      {advisor.analysis.confidence_score != null && (
                        <Badge variant="outline" className="text-[11px] font-mono">
                          Confidence: {advisor.analysis.confidence_score}%
                        </Badge>
                      )}
                    </div>
                  </div>
                  <p className="text-xs text-muted-foreground leading-relaxed">
                    {advisor.analysis.executive_summary}
                  </p>
                  {(advisor.analysis.stop_loss_guidance || advisor.analysis.swing_behavior_analysis) && (
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 rounded-md border border-amber-500/25 bg-amber-500/[0.06] p-2.5 text-xs">
                      {advisor.analysis.stop_loss_guidance && (
                        <div className="space-y-0.5">
                          <p className="text-[10px] font-semibold uppercase tracking-wider text-amber-400 flex items-center gap-1">
                            <ShieldAlert className="h-3 w-3" /> Stop-Loss Calibration
                          </p>
                          <p className="text-muted-foreground leading-snug">{advisor.analysis.stop_loss_guidance}</p>
                        </div>
                      )}
                      {advisor.analysis.swing_behavior_analysis && (
                        <div className="space-y-0.5">
                          <p className="text-[10px] font-semibold uppercase tracking-wider text-sky-400 flex items-center gap-1">
                            <TrendingUp className="h-3 w-3" /> Swing Dip → Peak Behavior
                          </p>
                          <p className="text-muted-foreground leading-snug">{advisor.analysis.swing_behavior_analysis}</p>
                        </div>
                      )}
                    </div>
                  )}
                </>
              ) : (
                <>
                  <div className="flex items-center justify-between">
                    <p className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                      Live Quant Decision Rules (₹0 AI)
                    </p>
                    <span className="text-[11px] text-muted-foreground">
                      Click &ldquo;Run AI Trade Brief&rdquo; for Gemini synthesis &amp; ranked stock setups
                    </span>
                  </div>
                  {summary?.backtest?.stop_recovery && summary.backtest.stop_recovery.stopped_total > 0 && (
                    <div className="rounded-md border border-amber-500/25 bg-amber-500/[0.05] px-2.5 py-2 text-xs text-muted-foreground flex flex-wrap items-center justify-between gap-2">
                      <span>
                        <strong className="text-amber-400">False-Stop Alert:</strong>{" "}
                        {summary.backtest.stop_recovery.stopped_total} trades hit initial SL (~{summary.backtest.stop_recovery.avg_tight_sl_pct ?? "—"}%), yet{" "}
                        <strong className="text-emerald-400">
                          {Math.max(
                            summary.backtest.stop_recovery.recovered_30d_pct,
                            summary.backtest.stop_recovery.recovered_15d_pct,
                            summary.backtest.stop_recovery.recovered_10d_pct
                          )}%
                        </strong>{" "}
                        rallied into profit later.
                      </span>
                      {summary.backtest.stop_recovery.recommended_sl_pct != null && (
                        <Badge variant="outline" className="text-[10px] font-mono border-amber-500/40 text-amber-400">
                          Suggested SL Buffer: {summary.backtest.stop_recovery.recommended_sl_pct}%
                        </Badge>
                      )}
                    </div>
                  )}
                </>
              )}

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 pt-1">
                <div className="space-y-1">
                  <p className="text-[11px] font-semibold text-emerald-500 flex items-center gap-1">
                    <CheckCircle2 className="h-3 w-3" /> Execution Playbook
                  </p>
                  <ul className="space-y-1 text-xs text-muted-foreground">
                    {rules.slice(0, 4).map((r, idx) => (
                      <li key={idx} className="leading-snug flex gap-1.5">
                        <span className="text-emerald-500 font-mono">•</span>
                        <span>{r}</span>
                      </li>
                    ))}
                  </ul>
                </div>

                <div className="space-y-1">
                  <p className="text-[11px] font-semibold text-amber-500 flex items-center gap-1">
                    <AlertTriangle className="h-3 w-3" /> Filters &amp; Risks
                  </p>
                  <ul className="space-y-1 text-xs text-muted-foreground">
                    {(advisor?.analysis?.risk_warnings?.length
                      ? advisor.analysis.risk_warnings
                      : summary?.avoid_signals?.length
                      ? [`Avoid or fade weak setups: ${summary.avoid_signals.join(", ")}.`]
                      : ["Wait for >=10 matured signals per horizon before scaling real position sizing."]
                    )
                      .slice(0, 3)
                      .map((w, idx) => (
                        <li key={idx} className="leading-snug flex gap-1.5">
                          <Ban className="h-3 w-3 text-rose-500 shrink-0 mt-0.5" />
                          <span>{w}</span>
                        </li>
                      ))}
                  </ul>
                </div>
              </div>

              {advisor?.web_citations && advisor.web_citations.length > 0 && (
                <div className="pt-1.5 border-t border-border/50 flex flex-wrap items-center gap-1.5">
                  <span className="text-[10px] font-semibold uppercase tracking-wider text-sky-400 flex items-center gap-1">
                    <Globe className="h-3 w-3" /> Web Sources:
                  </span>
                  {advisor.web_citations.map((cit, idx) => (
                    <a
                      key={`${cit.url}-${idx}`}
                      href={cit.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1 rounded border border-sky-500/30 bg-sky-500/10 px-1.5 py-0.5 text-[10px] text-sky-300 hover:bg-sky-500/20 max-w-[200px] truncate"
                      title={cit.title}
                    >
                      <span className="truncate">{cit.title}</span>
                      <ExternalLink className="h-2.5 w-2.5 shrink-0" />
                    </a>
                  ))}
                </div>
              )}
            </div>
          </div>

          {/* Actionable Recommended Setups (Launch Deck) */}
          {advisor?.analysis?.recommended_trades && advisor.analysis.recommended_trades.length > 0 && (
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <p className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                  Ready-to-Launch Setups ({advisor.analysis.recommended_trades.length})
                </p>
                <span className="text-[11px] text-muted-foreground">
                  Launch directly into Paper Book, inspect Charts, or run 10-Agent AI Deep Dive
                </span>
              </div>
              <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-2.5">
                {advisor.analysis.recommended_trades.map((tr) => {
                  const isShort = tr.action?.toUpperCase() === "SHORT" || tr.signal?.includes("SELL");
                  return (
                    <div
                      key={`${tr.ticker}-${tr.signal}`}
                      className="rounded-lg border border-border/80 bg-background/80 p-3 flex flex-col justify-between gap-2.5 hover:border-primary/40 transition-colors"
                    >
                      <div className="space-y-1.5">
                        <div className="flex items-center justify-between gap-2">
                          <div className="flex items-center gap-1.5">
                            <span className="font-bold text-sm tracking-tight">{tr.ticker}</span>
                            <Badge
                              variant="outline"
                              className={`text-[10px] font-mono ${
                                isShort
                                  ? "border-rose-500/40 text-rose-500 bg-rose-500/10"
                                  : "border-emerald-500/40 text-emerald-500 bg-emerald-500/10"
                              }`}
                            >
                              {isShort ? <TrendingDown className="h-2.5 w-2.5 mr-0.5" /> : <TrendingUp className="h-2.5 w-2.5 mr-0.5" />}
                              {tr.signal}
                            </Badge>
                          </div>
                          <span className="text-xs font-mono tabular-nums text-muted-foreground">
                            {tr.entry_price ? `₹${tr.entry_price}` : ""} · Score {tr.score >= 0 ? "+" : ""}{tr.score}
                          </span>
                        </div>
                        <p className="text-xs text-muted-foreground leading-snug">{tr.rationale}</p>
                        {tr.catalyst_note && (
                          <p className="text-[11px] text-sky-400/90 leading-snug truncate" title={tr.catalyst_note}>
                            Catalyst: {tr.catalyst_note}
                          </p>
                        )}
                      </div>

                      <div className="flex items-center justify-between gap-1.5 pt-1 border-t border-border/50">
                        <div className="flex items-center gap-1">
                          <Badge variant="outline" className="text-[10px] font-mono">
                            Hold {tr.horizon}
                          </Badge>
                          {tr.suggested_sl_pct != null && (
                            <Badge variant="outline" className="text-[10px] font-mono border-amber-500/40 text-amber-400">
                              SL -{tr.suggested_sl_pct}%
                            </Badge>
                          )}
                        </div>
                        <div className="flex items-center gap-1">
                          <Button
                            type="button"
                            size="sm"
                            variant="default"
                            className="h-7 px-2 text-[11px] gap-1"
                            disabled={launchingTicker !== null}
                            onClick={() => void handleLaunchPaper(tr, "4h")}
                            title="Open 4H Paper Trade"
                          >
                            {launchingTicker === `${tr.ticker}-4h` ? (
                              <Loader2 className="h-3 w-3 animate-spin" />
                            ) : (
                              <PlusCircle className="h-3 w-3" />
                            )}
                            4H
                          </Button>
                          <Button
                            type="button"
                            size="sm"
                            variant="secondary"
                            className="h-7 px-2 text-[11px] gap-1"
                            disabled={launchingTicker !== null}
                            onClick={() => void handleLaunchPaper(tr, "1d")}
                            title="Open 1D Paper Trade"
                          >
                            {launchingTicker === `${tr.ticker}-1d` ? (
                              <Loader2 className="h-3 w-3 animate-spin" />
                            ) : (
                              <PlusCircle className="h-3 w-3" />
                            )}
                            1D
                          </Button>
                          <a
                            href={cviewUrl(tr.ticker)}
                            className="inline-flex items-center justify-center h-7 px-2 rounded-md border border-input bg-background hover:bg-accent text-[11px] font-medium transition-colors"
                            title="Open in Charts"
                          >
                            <CandlestickChart className="h-3 w-3" />
                          </a>
                          <Link href={`/analysis?ticker=${encodeURIComponent(tr.ticker)}`}>
                            <Button type="button" size="sm" variant="outline" className="h-7 px-2 text-[11px]" title="Run 10-Agent AI Analysis">
                              <Brain className="h-3 w-3" />
                            </Button>
                          </Link>
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </CardContent>
      )}
    </Card>
  );
}
