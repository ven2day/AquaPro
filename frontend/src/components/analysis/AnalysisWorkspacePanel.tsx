"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useAnalysisStore, useRecommendationWorkflowStore } from "@/lib/store";
import { Badge } from "@/components/ui/badge";
import { DecisionCard } from "@/components/analysis/DecisionCard";
import { AgentProgress } from "@/components/analysis/AgentProgress";
import { ReportPanel } from "@/components/analysis/ReportPanel";
import { DebateView } from "@/components/analysis/DebateView";
import { AnalysisOptions } from "@/components/analysis/AnalysisOptions";
import { StatsCard } from "@/components/analysis/StatsCard";
import { Card, CardContent } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { TickerSearch } from "@/components/TickerSearch";
import { AnalysisHistoryPanel } from "@/components/analysis/AnalysisHistoryPanel";
import { PositionSizeCalculator } from "@/components/PositionSizeCalculator";
import { getISTDateInputValue } from "@/lib/utils";
import { ArrowRight, Calculator, History, Loader2, Play, RotateCcw, Sparkles } from "lucide-react";

function SecondsAgo({ since }: { since: number }) {
  const [now, setNow] = useState(since);
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, []);
  return <>{Math.max(0, Math.floor((now - since) / 1000))}s ago</>;
}

export function AnalysisWorkspacePanel({
  initialSymbol,
  initialSubTab = "run",
}: {
  initialSymbol?: string;
  initialSubTab?: "run" | "history";
}) {
  const analysis = useAnalysisStore();
  const workflow = useRecommendationWorkflowStore();
  const [subTab, setSubTab] = useState<"run" | "history">(initialSubTab);
  const [trackedInitialSubTab, setTrackedInitialSubTab] = useState(initialSubTab);
  if (trackedInitialSubTab !== initialSubTab) {
    setTrackedInitialSubTab(initialSubTab);
    setSubTab(initialSubTab);
  }
  const [manualTicker, setManualTicker] = useState<string | null>(initialSymbol || null);
  const [trackedInitialSymbol, setTrackedInitialSymbol] = useState(initialSymbol);
  if (trackedInitialSymbol !== initialSymbol) {
    setTrackedInitialSymbol(initialSymbol);
    if (initialSymbol) setManualTicker(initialSymbol);
  }

  const tickerInput =
    manualTicker ?? (initialSymbol || analysis.ticker || workflow.selectedTicker || workflow.picks[0]?.ticker || "");
  const setTickerInput = (val: string) => {
    setManualTicker(val);
  };

  const [tradeDateInput, setTradeDateInput] = useState(analysis.tradeDate || getISTDateInputValue());
  const [selectedAnalysts, setSelectedAnalysts] = useState<string[]>(["market", "social", "news", "fundamentals"]);
  const [depth, setDepth] = useState(1);
  const [language, setLanguage] = useState("English");
  const [calcOpen, setCalcOpen] = useState(false);

  const handleRun = (overrideTicker?: string) => {
    const target = (overrideTicker ?? tickerInput).trim();
    if (!target) return;
    workflow.setSelectedTicker(target);
    if (overrideTicker) {
      setManualTicker(overrideTicker);
    }
    analysis.start(target, tradeDateInput, {
      analysts: selectedAnalysts,
      max_debate_rounds: depth,
      max_risk_discuss_rounds: depth,
      output_language: language,
    });
  };

  const displayTicker = analysis.ticker || tickerInput;
  const recPicks = workflow.picks.slice(0, 8);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="inline-flex flex-wrap rounded-lg border bg-muted/40 p-0.5 text-xs">
          <button
            type="button"
            onClick={() => setSubTab("run")}
            className={`px-3 py-1.5 rounded-md font-medium transition-colors ${
              subTab === "run" ? "bg-background shadow-xs text-foreground" : "text-muted-foreground"
            }`}
          >
            Run Multi-Agent Debate
          </button>
          <button
            type="button"
            onClick={() => setSubTab("history")}
            className={`px-3 py-1.5 rounded-md font-medium inline-flex items-center gap-1 transition-colors ${
              subTab === "history" ? "bg-background shadow-xs text-foreground" : "text-muted-foreground"
            }`}
          >
            <History className="h-3.5 w-3.5" />
            My Trades &amp; P&amp;L Journal
          </button>
        </div>

        <div className="flex flex-wrap gap-2">
          <Button variant="outline" size="sm" className="h-8 text-xs" onClick={() => setCalcOpen(true)}>
            <Calculator className="h-3.5 w-3.5 mr-1.5" />
            Position Calc
          </Button>
          {subTab === "run" && analysis.status !== "idle" && (
            <Button variant="outline" size="sm" className="h-8 text-xs" onClick={analysis.reset}>
              <RotateCcw className="h-3.5 w-3.5 mr-1.5" />
              New Analysis
            </Button>
          )}
        </div>
      </div>

      {subTab === "run" ? (
        <div className="space-y-4">
          <Card className="overflow-visible">
            <CardContent className="p-4 space-y-3 overflow-visible">
              <div className="flex flex-col sm:flex-row gap-3 sm:items-end">
                <div className="flex-1">
                  <label className="text-xs text-muted-foreground mb-1 block">Ticker Symbol</label>
                  <TickerSearch
                    value={tickerInput}
                    onChange={setTickerInput}
                    placeholder="Search stock (e.g., Infosys, RELIANCE)"
                    disabled={analysis.status === "running"}
                  />
                </div>
                <div className="sm:w-44">
                  <label className="text-xs text-muted-foreground mb-1 block">Analysis Date</label>
                  <Input
                    type="date"
                    value={tradeDateInput}
                    onChange={(e) => setTradeDateInput(e.target.value)}
                    disabled={analysis.status === "running"}
                  />
                </div>
                <Button onClick={() => handleRun()} disabled={analysis.status === "running" || !tickerInput.trim()} className="h-9">
                  {analysis.status === "running" ? (
                    <>
                      <Loader2 className="h-4 w-4 animate-spin mr-2" />
                      Analyzing...
                    </>
                  ) : (
                    <>
                      <Play className="h-4 w-4 mr-2" />
                      Run Deep Debate
                    </>
                  )}
                </Button>
              </div>

              {recPicks.length > 0 && (
                <div className="pt-2 border-t border-border/70 flex flex-wrap items-center gap-1.5 text-xs">
                  <span className="inline-flex items-center gap-1 text-muted-foreground mr-1">
                    <Sparkles className="h-3.5 w-3.5 text-primary" /> Top Picks:
                  </span>
                  {recPicks.map((pick) => (
                    <button
                      key={pick.ticker}
                      type="button"
                      disabled={analysis.status === "running"}
                      onClick={() => {
                        setTickerInput(pick.ticker);
                        workflow.setSelectedTicker(pick.ticker);
                      }}
                      className={`rounded border px-2 py-0.5 font-mono transition-colors ${
                        pick.ticker.toUpperCase() === tickerInput.trim().toUpperCase()
                          ? "bg-primary/15 border-primary text-primary font-semibold"
                          : "bg-card hover:bg-muted"
                      }`}
                    >
                      {pick.ticker}
                    </button>
                  ))}
                  <Link href="/recommendations" className="text-primary hover:underline inline-flex items-center gap-1 ml-auto">
                    All Signals <ArrowRight className="h-3 w-3" />
                  </Link>
                </div>
              )}
            </CardContent>
          </Card>

          <AnalysisOptions
            analysts={selectedAnalysts}
            onAnalystsChange={setSelectedAnalysts}
            depth={depth}
            onDepthChange={setDepth}
            language={language}
            onLanguageChange={setLanguage}
            disabled={analysis.status === "running"}
          />

          {analysis.error && (
            <Card className="border-red-500/30 bg-red-500/5">
              <CardContent className="p-4 text-red-400 text-sm">{analysis.error}</CardContent>
            </Card>
          )}

          {analysis.status === "running" && analysis.heartbeat && (
            <Card className="border-blue-500/30 bg-blue-500/5">
              <CardContent className="p-3 flex items-center gap-2 text-xs">
                <Loader2 className="h-3.5 w-3.5 animate-spin text-blue-500" />
                <span className="text-muted-foreground">Live:</span>
                <span className="font-mono truncate flex-1">{analysis.heartbeat}</span>
                {analysis.lastUpdateAt > 0 && <SecondsAgo since={analysis.lastUpdateAt} />}
              </CardContent>
            </Card>
          )}

          {analysis.signal && <DecisionCard signal={analysis.signal} ticker={displayTicker} duration={analysis.duration} />}
          {analysis.stats && analysis.status === "completed" && <StatsCard stats={analysis.stats} duration={analysis.duration} />}

          {(analysis.status === "running" || analysis.status === "completed") && (
            <div className="grid grid-cols-1 lg:grid-cols-4 gap-4">
              <div>
                <AgentProgress reports={analysis.reports} signal={analysis.signal} status={analysis.status} />
              </div>
              <div className="lg:col-span-3 space-y-4">
                <ReportPanel reports={analysis.reports} />
                <DebateView
                  bull={analysis.debates.bull}
                  bear={analysis.debates.bear}
                  riskAggressive={analysis.riskDebates.aggressive}
                  riskConservative={analysis.riskDebates.conservative}
                  riskNeutral={analysis.riskDebates.neutral}
                />
              </div>
            </div>
          )}
        </div>
      ) : (
        <AnalysisHistoryPanel onRunFirst={() => setSubTab("run")} />
      )}

      <PositionSizeCalculator open={calcOpen} onClose={() => setCalcOpen(false)} ticker={displayTicker} />
    </div>
  );
}
