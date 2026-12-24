"use client";

import { Suspense, useCallback, useEffect, useState } from "react";
import dynamic from "next/dynamic";
import { useSearchParams } from "next/navigation";
import {
  getPaperTradingStats,
  getSimulationDecisionSummary,
  listPaperTrades,
  listRecommenderBacktests,
} from "@/lib/api";
import {
  type PaperTrade,
  type PaperTradesResponse,
  type PaperTradingStats,
  type RecommenderBacktestRun,
  simulationHelp,
} from "@/components/simulation/simulation-shared";
import { PaperTradesPanel } from "@/components/simulation/PaperTradesPanel";
import { BacktestPanel } from "@/components/simulation/BacktestPanel";
import { ForwardTestingPanel } from "@/components/simulation/ForwardTestingPanel";
import { CalibrationSuiteView } from "@/components/signals/CalibrationSuiteView";
import type { PerformanceAllResponse } from "@/components/simulation/StrategyPerformancePanel";
import {
  SimulationAdvisorDeck,
  type SimulationDecisionSummary,
} from "@/components/simulation/SimulationAdvisorDeck";
import { GlobalUniverseBar } from "@/components/GlobalUniverseBar";
import { HelpSection } from "@/components/HelpSection";
import { useVisibleInterval } from "@/hooks/useVisibleInterval";
import { useRecommendationWorkflowStore } from "@/lib/store";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { toast } from "sonner";
import { Brain, FlaskConical } from "lucide-react";

const StockChartDialog = dynamic(
  () => import("@/components/charts/StockChartDialog").then((m) => m.StockChartDialog),
  { ssr: false },
);

type SimTab = "paper" | "backtest" | "forward" | "calibration";

function normalizeSimTab(raw: string | null): SimTab {
  if (raw === "backtest" || raw === "historical") return "backtest";
  if (raw === "forward") return "forward";
  if (raw === "calibration" || raw === "signals" || raw === "weights") return "calibration";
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
  const [bt_history, setBtHistory] = useState<RecommenderBacktestRun[]>([]);
  const [activeRunId, setActiveRunId] = useState<string | null>(null);
  const [showAiAdvisor, setShowAiAdvisor] = useState(false);
  const [decisionSummary, setDecisionSummary] = useState<SimulationDecisionSummary | null>(null);
  const [strategyResults] = useState<PerformanceAllResponse | null>(null);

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

  const workflow = useRecommendationWorkflowStore();
  const activeUniverse = workflow.universe || "nifty100_plus_csv";
  const setActiveUniverse = workflow.setUniverse;

  const loadDecisionSummary = useCallback(async (universeOverride?: string, runIdOverride?: string | null) => {
    try {
      const data = (await getSimulationDecisionSummary({
        universe: universeOverride ?? activeUniverse,
        backtest_run_id: runIdOverride ?? activeRunId ?? null,
      })) as SimulationDecisionSummary;
      setDecisionSummary(data);
    } catch (err) {
      console.warn("[Simulation] Decision summary failed:", err);
      toast.error("Failed to load quant decision summary");
    }
  }, [activeUniverse, activeRunId]);

  const loadPaperData = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      const [tradesRes, statsRes] = (await Promise.all([
        listPaperTrades(),
        getPaperTradingStats(),
      ])) as [PaperTradesResponse, PaperTradingStats];
      setTrades(tradesRes.trades || []);
      setStats(statsRes);
    } catch {
      if (!silent) toast.error("Failed to load paper trades");
    } finally {
      if (!silent) setLoading(false);
    }
  }, []);

  const loadBacktestHistory = async () => {
    try {
      const data = (await listRecommenderBacktests()) as RecommenderBacktestRun[];
      setBtHistory(Array.isArray(data) ? data : []);
    } catch (err) {
      console.warn("[Simulation] Backtest history failed:", err);
      toast.error("Failed to load historical backtest runs");
    }
  };

  useEffect(() => {
    void loadPaperData(false);
    void loadBacktestHistory();
    void loadDecisionSummary();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Keep paper trades, MTM P&L, and summary live automatically (zero manual Sync LTP)
  useVisibleInterval(() => {
    void loadPaperData(true);
  }, 10_000);

  useEffect(() => {
    const onRefreshed = () => {
      void loadPaperData(true);
      void loadDecisionSummary();
    };
    window.addEventListener("aquapro:data-refreshed", onRefreshed);
    return () => window.removeEventListener("aquapro:data-refreshed", onRefreshed);
  }, [loadPaperData, loadDecisionSummary]);

  return (
    <div className="p-2.5 sm:p-3.5 space-y-2.5 max-w-[1720px] mx-auto">
      <div className="rounded-md border border-border/80 bg-card/95 px-3 py-1.5 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 flex-wrap">
          <FlaskConical className="h-4 w-4 text-primary shrink-0" />
          <h1 className="text-sm font-bold uppercase tracking-wider font-mono">
            Simulation &amp; Backtest Lab
          </h1>
          <Button
            type="button"
            variant={showAiAdvisor ? "default" : "outline"}
            size="sm"
            className="h-6 px-2 text-[10px] font-mono uppercase tracking-wide gap-1"
            onClick={() => setShowAiAdvisor((v) => !v)}
          >
            <Brain className="h-3 w-3" />
            {showAiAdvisor ? "Hide Advisor" : "AI Advisor"}
          </Button>
        </div>
        <span className="text-[10px] font-mono text-muted-foreground hidden md:inline">
          Paper trades · 18-strategy forward race · 1D/4H/2H replay
        </span>
      </div>

      <GlobalUniverseBar
        universe={activeUniverse}
        onUniverseChange={(next) => {
          setActiveUniverse(next);
          void loadDecisionSummary(next);
        }}
      />

      {showAiAdvisor && (
        <SimulationAdvisorDeck
          summary={decisionSummary}
          universe={activeUniverse}
          activeBacktestRunId={activeRunId ?? decisionSummary?.backtest?.run_id ?? null}
          onPaperTradeOpened={() => {
            void loadPaperData();
            void loadDecisionSummary();
          }}
        />
      )}

      <Tabs value={tab} onValueChange={(v) => setManualTab(normalizeSimTab(v))}>
        <TabsList className="flex-wrap h-auto">
          <TabsTrigger value="paper" className="text-[11px] font-mono uppercase tracking-wide">
            1. Paper ({trades.length})
          </TabsTrigger>
          <TabsTrigger value="forward" className="text-[11px] font-mono uppercase tracking-wide">
            2. Auto-Paper {decisionSummary?.forward?.enabled ? "· ON" : ""}
          </TabsTrigger>
          <TabsTrigger value="backtest" className="text-[11px] font-mono uppercase tracking-wide">
            3. Backtest
          </TabsTrigger>
          <TabsTrigger value="calibration" className="text-[11px] font-mono uppercase tracking-wide">
            4. Calibration
          </TabsTrigger>
        </TabsList>

        <TabsContent value="paper" className="space-y-2.5 mt-2">
          <PaperTradesPanel
            trades={trades}
            stats={stats}
            loading={loading}
            decisionSummary={decisionSummary}
            onReload={loadPaperData}
            onReloadSummary={() => void loadDecisionSummary()}
            onOpenChart={setChartModal}
          />
        </TabsContent>

        <TabsContent value="backtest" className="space-y-2.5 mt-2">
          <BacktestPanel
            activeUniverse={activeUniverse}
            bt_history={bt_history}
            onReloadHistory={() => void loadBacktestHistory()}
            onBacktestLoaded={(runId) => {
              setActiveRunId(runId);
              void loadDecisionSummary(activeUniverse, runId);
            }}
            onPaperTradeOpened={() => {
              void loadPaperData();
              void loadDecisionSummary();
            }}
            onOpenChart={setChartModal}
          />
        </TabsContent>

        <TabsContent value="forward" className="space-y-2.5 mt-2">
          <ForwardTestingPanel backtestResults={strategyResults} fallbackUniverse={activeUniverse} />
        </TabsContent>

        <TabsContent value="calibration" className="mt-2">
          <CalibrationSuiteView />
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
