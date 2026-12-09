"use client";

import { useEffect, useState, Suspense } from "react";
import { useSearchParams } from "next/navigation";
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
import { HelpSection } from "@/components/HelpSection";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { AnalysisHistoryPanel } from "@/components/analysis/AnalysisHistoryPanel";
import { analysisHelp } from "@/lib/help-content";
import { Loader2, Play, RotateCcw, History, Calculator, Sparkles, ArrowRight } from "lucide-react";
import Link from "next/link";
import { NextStep } from "@/components/NextStep";
import { PositionSizeCalculator } from "@/components/PositionSizeCalculator";
import { getISTDateInputValue } from "@/lib/utils";

export default function AnalysisPage() {
  return (
    <Suspense fallback={<div className="p-6"><p className="text-muted-foreground">Loading...</p></div>}>
      <AnalysisPageInner />
    </Suspense>
  );
}

// "Ns ago" for the live heartbeat. Reading the clock during render is impure,
// so the current time lives in state and a 1s interval moves it forward.
function SecondsAgo({ since }: { since: number }) {
  const [now, setNow] = useState(since);
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, []);
  return <>{Math.max(0, Math.floor((now - since) / 1000))}s ago</>;
}

function normalizeAnalysisTab(raw: string | null): "run" | "history" {
  return raw === "history" ? "history" : "run";
}

function AnalysisPageInner() {
  const searchParams = useSearchParams();
  const urlTicker = searchParams.get("ticker") || "";
  const urlTab = searchParams.get("tab");

  const [manualTab, setManualTab] = useState<"run" | "history" | null>(
    urlTab ? normalizeAnalysisTab(urlTab) : null,
  );
  const [trackedUrlTab, setTrackedUrlTab] = useState(urlTab);
  if (urlTab !== trackedUrlTab) {
    setTrackedUrlTab(urlTab);
    setManualTab(urlTab ? normalizeAnalysisTab(urlTab) : null);
  }
  const activeTab: "run" | "history" = manualTab ?? normalizeAnalysisTab(urlTab);

  // Global stores — survive page navigation
  const analysis = useAnalysisStore();
  const workflow = useRecommendationWorkflowStore();

  // Explicit user-edited ticker (null = follow URL param -> active analysis -> latest recommendation)
  const [manualTicker, setManualTicker] = useState<string | null>(urlTicker || null);
  const [trackedUrlTicker, setTrackedUrlTicker] = useState(urlTicker);
  if (urlTicker !== trackedUrlTicker) {
    setTrackedUrlTicker(urlTicker);
    setManualTicker(urlTicker || null);
  }

  const tickerInput =
    manualTicker ??
    (urlTicker || analysis.ticker || workflow.selectedTicker || workflow.picks[0]?.ticker || "");

  const setTickerInput = (val: string) => {
    setManualTicker(val);
    workflow.setSelectedTicker(val);
  };

  const [tradeDateInput, setTradeDateInput] = useState(
    analysis.tradeDate || getISTDateInputValue()
  );

  // Analysis options
  const [selectedAnalysts, setSelectedAnalysts] = useState<string[]>([
    "market", "social", "news", "fundamentals",
  ]);
  const [depth, setDepth] = useState(1);
  const [language, setLanguage] = useState("English");
  const [calcOpen, setCalcOpen] = useState(false);

  const handleRun = (overrideTicker?: string) => {
    const target = (overrideTicker ?? tickerInput).trim();
    if (!target) return;
    if (overrideTicker) {
      setManualTicker(overrideTicker);
      workflow.setSelectedTicker(overrideTicker);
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
  const matchedPick = recPicks.find(
    (p) => p.ticker.toUpperCase() === tickerInput.trim().toUpperCase(),
  );

  return (
    <div className="p-4 sm:p-6 space-y-6 max-w-7xl mx-auto">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Deep Analysis &amp; Trade Journal</h1>
          <p className="text-sm text-muted-foreground">Multi-agent AI analysis and personal P&amp;L journal for Indian market stocks</p>
        </div>
        <div className="flex gap-2">
          <Button variant="outline" size="sm" onClick={() => setCalcOpen(true)}>
            <Calculator className="h-3 w-3 mr-2" />
            Position Calc
          </Button>
          {activeTab === "run" && analysis.status !== "idle" && (
            <Button variant="outline" size="sm" onClick={analysis.reset}>
              <RotateCcw className="h-3 w-3 mr-2" />
              New Analysis
            </Button>
          )}
        </div>
      </div>

      <Tabs value={activeTab} onValueChange={(v) => setManualTab(normalizeAnalysisTab(v))}>
        <TabsList>
          <TabsTrigger value="run">Run Analysis</TabsTrigger>
          <TabsTrigger value="history">
            <History className="h-3.5 w-3.5 mr-1.5" />
            My Trades &amp; P&amp;L
          </TabsTrigger>
        </TabsList>

        <TabsContent value="run" className="space-y-6 mt-4">
          {/* Input Section */}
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
                <Button
                  onClick={() => handleRun()}
                  disabled={analysis.status === "running" || !tickerInput.trim()}
                  className="h-10"
                >
                  {analysis.status === "running" ? (
                    <>
                      <Loader2 className="h-4 w-4 animate-spin mr-2" />
                      Analyzing...
                    </>
                  ) : (
                    <>
                      <Play className="h-4 w-4 mr-2" />
                      Run Analysis
                    </>
                  )}
                </Button>
              </div>

              {/* Connected Recommendations Queue */}
              {recPicks.length > 0 ? (
                <div className="pt-2 border-t border-border/70 space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                    <span className="inline-flex items-center gap-1.5 font-medium text-muted-foreground">
                      <Sparkles className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
                      Connected from {workflow.source === "recommendations" ? "Recommendations" : "Today's Top Picks"} ({workflow.universe.toUpperCase()}):
                    </span>
                    <Link href="/recommendations" className="text-primary hover:underline inline-flex items-center gap-1">
                      All Picks <ArrowRight className="h-3 w-3" aria-hidden="true" />
                    </Link>
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {recPicks.map((pick) => {
                      const selected = pick.ticker.toUpperCase() === tickerInput.trim().toUpperCase();
                      const isBuy = pick.direction.includes("BUY");
                      return (
                        <button
                          key={pick.ticker}
                          type="button"
                          disabled={analysis.status === "running"}
                          onClick={() => setTickerInput(pick.ticker)}
                          className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors tabular-nums ${
                            selected
                              ? "bg-accent text-accent-foreground border-primary/50 shadow-xs"
                              : "bg-card hover:bg-muted border-border text-foreground"
                          }`}
                        >
                          <span className="font-semibold">{pick.ticker}</span>
                          <span
                            className={`text-[10px] font-semibold ${
                              isBuy ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600 dark:text-rose-400"
                            }`}
                          >
                            {pick.direction}
                          </span>
                          <span className="text-[10px] text-muted-foreground">{pick.success_probability}%</span>
                        </button>
                      );
                    })}
                  </div>
                  {matchedPick && (
                    <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                      <Badge variant="outline" className="text-[11px]">{matchedPick.direction}</Badge>
                      <span className="tabular-nums">LTP ₹{matchedPick.price}</span>
                      <span>· Score {matchedPick.score > 0 ? `+${matchedPick.score}` : matchedPick.score}</span>
                      <span>· Support ₹{matchedPick.near_support} / Resistance ₹{matchedPick.near_resistance}</span>
                    </div>
                  )}
                </div>
              ) : (
                <div className="pt-2 border-t border-border/70 flex items-center justify-between gap-2 text-xs text-muted-foreground">
                  <span>Run Recommendations first to auto-load your top ranked NSE picks here.</span>
                  <Link href="/recommendations" className="text-primary hover:underline inline-flex items-center gap-1 shrink-0">
                    Get Recommendations <ArrowRight className="h-3 w-3" aria-hidden="true" />
                  </Link>
                </div>
              )}
            </CardContent>
          </Card>

          {/* Customization Options */}
          <AnalysisOptions
            analysts={selectedAnalysts}
            onAnalystsChange={setSelectedAnalysts}
            depth={depth}
            onDepthChange={setDepth}
            language={language}
            onLanguageChange={setLanguage}
            disabled={analysis.status === "running"}
          />

          {/* Error */}
          {analysis.error && (
            <Card className="border-red-500/30 bg-red-500/5">
              <CardContent className="p-4 text-red-400">{analysis.error}</CardContent>
            </Card>
          )}

          {/* Live Heartbeat */}
          {analysis.status === "running" && analysis.heartbeat && (
            <Card className="border-blue-200 bg-blue-50/50 dark:border-blue-800 dark:bg-blue-950/20">
              <CardContent className="p-3">
                <div className="flex items-center gap-2 text-sm">
                  <Loader2 className="h-3 w-3 animate-spin text-blue-500" />
                  <span className="text-xs text-muted-foreground">Live:</span>
                  <span className="text-blue-700 font-mono text-xs truncate flex-1">{analysis.heartbeat}</span>
                  {analysis.lastUpdateAt > 0 && (
                    <span className="text-xs text-muted-foreground">
                      <SecondsAgo since={analysis.lastUpdateAt} />
                    </span>
                  )}
                </div>
              </CardContent>
            </Card>
          )}

          {/* Decision Card */}
          {analysis.signal && (
            <DecisionCard signal={analysis.signal} ticker={displayTicker} duration={analysis.duration} />
          )}

          {/* Stats Card */}
          {analysis.stats && analysis.status === "completed" && (
            <StatsCard stats={analysis.stats} duration={analysis.duration} />
          )}

          {/* Main Content */}
          {(analysis.status === "running" || analysis.status === "completed") && (
            <div className="grid grid-cols-4 gap-6">
              {/* Left: Agent Progress */}
              <div className="col-span-1">
                <AgentProgress reports={analysis.reports} signal={analysis.signal} status={analysis.status} />
              </div>

              {/* Right: Reports */}
              <div className="col-span-3 space-y-4">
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

          {/* Next Step */}
          {analysis.status === "completed" && analysis.signal && (
            <NextStep
              title="Track this trade"
              description="After you take the trade and it closes, log your actual P&L in My Trades to build your track record"
              href="/analysis?tab=history"
              buttonText="My Trades"
              icon={History}
            />
          )}

          <HelpSection title="How to Use Analysis" items={analysisHelp} />
        </TabsContent>

        <TabsContent value="history" className="mt-4">
          <AnalysisHistoryPanel onRunFirst={() => setManualTab("run")} />
        </TabsContent>
      </Tabs>

      <PositionSizeCalculator
        open={calcOpen}
        onClose={() => setCalcOpen(false)}
        ticker={displayTicker}
      />
    </div>
  );
}
