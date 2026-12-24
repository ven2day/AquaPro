"use client";

import { Suspense, useCallback, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import {
  getSwingPrediction,
  getSwingScorecard,
  getSwingTopSetups,
  getUnifiedQuantSymbol,
  trainSwingModel,
} from "@/lib/api";
import { useRecommendationWorkflowStore } from "@/lib/store";
import { GlobalUniverseBar } from "@/components/GlobalUniverseBar";
import { TickerSearch } from "@/components/TickerSearch";
import { PositionSizeCalculator } from "@/components/PositionSizeCalculator";
import { useVisibleInterval } from "@/hooks/useVisibleInterval";
import {
  UnifiedQuantBrain,
  type UnifiedQuantPayload,
  type WindowKey,
} from "@/components/predictor/UnifiedQuantBrain";
import { UniverseAccuracyScanner } from "@/components/predictor/UniverseAccuracyScanner";
import { TechnicalsGuardPanel } from "@/components/technicals/TechnicalsGuardPanel";
import { AnalysisWorkspacePanel } from "@/components/analysis/AnalysisWorkspacePanel";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { toast } from "sonner";
import { errorMessage } from "@/lib/utils";
import {
  Activity,
  Bot,
  Calculator,
  Layers,
  Loader2,
  Radar,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Target,
  TrendingDown,
  TrendingUp,
  Trophy,
} from "lucide-react";

type HorizonPrediction = {
  horizon_days: number;
  prob_up: number;
  prob_down: number;
  expected_median_pct: number;
  range_p25_pct: number;
  range_p75_pct: number;
  v2_lgbm_prob_up?: number;
};

type TripleBarrierPlan = {
  prob_target_first: number;
  target_price: number;
  stop_price: number;
  target_pct: number;
  stop_pct: number;
  atr_14: number;
  expected_r: number;
  horizon_days: number;
};

type SwingPredictionPayload = {
  ticker: string;
  as_of_date?: string;
  price: number;
  model_version?: string;
  conviction_tier?: string;
  forecast_bias: string;
  is_pre_move: boolean;
  advance_signal: string;
  early_drivers: string[];
  early_warnings: string[];
  horizons: {
    d5: HorizonPrediction;
    d10: HorizonPrediction;
    d20: HorizonPrediction;
  };
  triple_barrier?: TripleBarrierPlan;
  walk_forward: {
    accuracy_10d_pct?: number | null;
    sample_count?: number;
    model_version?: string;
    cross_sectional_oos_all_pct?: number | null;
    cross_sectional_oos_top10_pct?: number | null;
    cross_sectional_oos_bot10_down_pct?: number | null;
    tb_top10_win_rate_pct?: number | null;
    tb_top10_expectancy_r?: number | null;
    brier_score?: number | null;
    oos_samples?: number | null;
  };
  hmm_regime: { state: string; confidence_pct: number; description?: string };
  delivery: {
    available?: boolean;
    as_of_date?: string;
    latest_deliv_pct?: number;
    avg_20d_deliv_pct?: number;
    deliv_qty_zscore?: number;
    deliv_ratio?: number;
    accumulation_tag?: string;
    history?: Array<{ date: string; deliv_pct: number; deliv_qty: number; close: number }>;
  };
  relative_strength: {
    available?: boolean;
    mansfield_rs_pct?: number | null;
    rs_slope_10d?: number | null;
    rs_rating?: string;
  };
  compression: {
    squeeze_on?: boolean;
    squeeze_fired?: boolean;
    squeeze_bars?: number;
    momentum_dir?: string;
    vcp_score?: number;
    tight_5d_range_pct?: number;
    vol_dryup_ratio?: number;
    pct_from_52w_high?: number;
  };
  divergences: {
    bias?: string;
    cmf_20?: number;
    rsi_14?: number;
    items?: Array<{ indicator: string; direction: string; detail: string }>;
  };
  smc_structure: {
    smc_bias?: string;
    latest_bos_choch?: string | null;
    structure_level?: number | null;
    liquidity_sweep?: { type: string; level: number; age_bars: number } | null;
    bull_fvg?: { bot: number; top: number; dist_pct: number } | null;
    bear_fvg?: { bot: number; top: number; dist_pct: number } | null;
  };
};

type OosHorizonMetric = {
  oos_samples: number;
  base_rate_pct: number;
  auc: number;
  brier_score: number;
  all_bar_accuracy_pct: number;
  top_20_win_rate_pct: number;
  top_10_win_rate_pct: number;
  top_5_win_rate_pct?: number;
  top_10_avg_10d_ret_pct: number;
  bottom_10_down_rate_pct: number;
  bottom_10_avg_10d_ret_pct: number;
  long_short_spread_10d_pct: number;
  top_10_expectancy_r?: number;
};

type SwingScorecardPayload = {
  model_trained: boolean;
  model_meta?: {
    model_version: string;
    trained_at: string;
    train_seconds: number;
    stock_count: number;
    date_span: [string, string];
    purge_gap_bars: number;
    feature_count: number;
    oos_metrics: Record<string, OosHorizonMetric>;
    top_features: Array<{ feature: string; importance_pct: number }>;
  } | null;
  live_ledger: {
    total_logged: number;
    graded_10d_count: number;
    hit_rate_10d_pct?: number | null;
    tb_avg_r?: number | null;
    recent_predictions: Array<{
      ticker: string;
      prediction_date: string;
      price_at_pred: number;
      forecast_bias: string;
      conviction_tier: string;
      prob_up_10d: number;
      actual_10d_ret_pct?: number | null;
      tb_outcome?: string | null;
    }>;
  };
};

type TopSetupItem = {
  ticker: string;
  conviction_tier?: string;
  forecast_bias?: string;
  prob_up_10d: number;
  expected_r?: number | null;
  target_price?: number | null;
  hmm_state?: string | null;
  vcp_score?: number | null;
  is_pre_move?: boolean;
};

type SwingTopSetupsPayload = {
  universe: string;
  total_scanned: number;
  enriched_count: number;
  model_version: string;
  bullish_setups: TopSetupItem[];
  bearish_setups: TopSetupItem[];
  pre_move_coils: TopSetupItem[];
};

type PredictorTab = "all_models" | "accuracy_scan" | "ml_tech" | "setups_scorecard" | "debate";

function normalizeTab(raw: string | null): PredictorTab {
  if (raw === "accuracy_scan" || raw === "accuracy") return "accuracy_scan";
  if (raw === "ml_tech" || raw === "forecast" || raw === "technicals" || raw === "chart" || raw === "sr") {
    return "ml_tech";
  }
  if (raw === "setups_scorecard" || raw === "setups" || raw === "scorecard") return "setups_scorecard";
  if (raw === "debate" || raw === "analysis" || raw === "history") return "debate";
  return "all_models";
}

function PredictorPageInner() {
  const searchParams = useSearchParams();
  const workflow = useRecommendationWorkflowStore();
  const universe = workflow.universe || "nifty100_plus_csv";

  const urlSymbol = (searchParams.get("symbol") || searchParams.get("ticker") || "").trim().toUpperCase();
  const urlTab = searchParams.get("tab");

  const [activeTab, setActiveTab] = useState<PredictorTab>(() => normalizeTab(urlTab));
  const [symbolInput, setSymbolInput] = useState<string>(urlSymbol || workflow.selectedTicker || "STLTECH");
  const [activeSymbol, setActiveSymbol] = useState<string>(urlSymbol || workflow.selectedTicker || "STLTECH");

  // Unified Quant Brain params
  const [periodKey, setPeriodKey] = useState<WindowKey>("1y");
  const [horizon, setHorizon] = useState<5 | 10 | 20>(10);
  const [mode, setMode] = useState<"trades" | "all_bars">("trades");
  const [loadingUnified, setLoadingUnified] = useState(true);
  const [unifiedError, setUnifiedError] = useState<string | null>(null);
  const [unifiedData, setUnifiedData] = useState<UnifiedQuantPayload | null>(null);

  // Extended ML + Technicals + Top Setups + Scorecard
  const [loadingPred, setLoadingPred] = useState(false);
  const [swingPred, setSwingPred] = useState<SwingPredictionPayload | null>(null);
  const [loadingSetups, setLoadingSetups] = useState(false);
  const [topSetups, setTopSetups] = useState<SwingTopSetupsPayload | null>(null);
  const [scorecard, setScorecard] = useState<SwingScorecardPayload | null>(null);
  const [trainingModel, setTrainingModel] = useState(false);
  const [sizeOpen, setSizeOpen] = useState(false);

  useEffect(() => {
    if (urlTab) setActiveTab(normalizeTab(urlTab));
  }, [urlTab]);

  const loadSymbolAll = useCallback(
    async (
      targetSym: string,
      opts?: { h?: 5 | 10 | 20; m?: "trades" | "all_bars"; forceRefresh?: boolean; silent?: boolean },
    ) => {
      const clean = targetSym.trim().toUpperCase();
      if (!clean) return;
      const h = opts?.h ?? horizon;
      const m = opts?.m ?? mode;
      const silent = Boolean(opts?.silent);
      if (!silent) {
        setSymbolInput(clean);
        setActiveSymbol(clean);
        workflow.setSelectedTicker(clean);
        setLoadingUnified(true);
        setUnifiedError(null);
        setLoadingPred(true);
      }

      try {
        const [uniRes, mlRes] = await Promise.all([
          getUnifiedQuantSymbol(clean, { horizon: h, mode: m, forceRefresh: opts?.forceRefresh }) as Promise<UnifiedQuantPayload>,
          getSwingPrediction(clean, opts?.forceRefresh).catch(() => null) as Promise<SwingPredictionPayload | null>,
        ]);
        setUnifiedData(uniRes);
        if (mlRes) setSwingPred(mlRes);
      } catch (err) {
        if (!silent) {
          const msg = errorMessage(err, `Failed to load unified models for ${clean}`);
          setUnifiedError(msg);
          toast.error(msg);
        }
      } finally {
        if (!silent) {
          setLoadingUnified(false);
          setLoadingPred(false);
        }
      }
    },
    [horizon, mode, workflow],
  );

  const fetchTopSetups = useCallback(async (uSlug: string) => {
    setLoadingSetups(true);
    try {
      const res = (await getSwingTopSetups(uSlug, 12)) as SwingTopSetupsPayload;
      setTopSetups(res);
    } catch {
      // silent background helper
    } finally {
      setLoadingSetups(false);
    }
  }, []);

  const fetchScorecard = useCallback(async () => {
    try {
      const res = (await getSwingScorecard()) as SwingScorecardPayload;
      setScorecard(res);
    } catch {
      // silent background helper
    }
  }, []);

  useEffect(() => {
    const initSym = urlSymbol || workflow.selectedTicker || "STLTECH";
    void loadSymbolAll(initSym);
    void fetchScorecard();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [urlSymbol]);

  useEffect(() => {
    void fetchTopSetups(universe);
  }, [universe, fetchTopSetups]);

  useVisibleInterval(() => {
    void fetchTopSetups(universe);
    if (activeSymbol) void loadSymbolAll(activeSymbol, { silent: true });
  }, 30_000);

  useEffect(() => {
    const onRefreshed = () => {
      void fetchTopSetups(universe);
      void fetchScorecard();
      if (activeSymbol) void loadSymbolAll(activeSymbol, { silent: true });
    };
    window.addEventListener("aquapro:data-refreshed", onRefreshed);
    return () => window.removeEventListener("aquapro:data-refreshed", onRefreshed);
  }, [universe, activeSymbol, fetchTopSetups, fetchScorecard, loadSymbolAll]);

  const handleRetrain = async () => {
    setTrainingModel(true);
    try {
      await trainSwingModel();
      toast.success("Hybrid LightGBM v2 retrained on latest 5Y NSE history!");
      await Promise.all([fetchScorecard(), fetchTopSetups(universe), loadSymbolAll(activeSymbol, { forceRefresh: true })]);
    } catch (err) {
      toast.error(errorMessage(err, "Model retrain failed"));
    } finally {
      setTrainingModel(false);
    }
  };

  const inspectTicker = (tkr: string, jumpToTab?: PredictorTab) => {
    const clean = tkr.trim().toUpperCase();
    if (jumpToTab) setActiveTab(jumpToTab);
    void loadSymbolAll(clean);
  };

  const recentPreds = scorecard?.live_ledger?.recent_predictions || [];

  return (
    <div className="p-2.5 sm:p-3.5 space-y-2.5 max-w-[1720px] mx-auto">
      {/* Compact Terminal Command Header + Symbol Search + Quick Picks */}
      <div className="rounded-md border border-border/80 bg-card/95 px-3 py-2 space-y-1.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <Radar className="h-4 w-4 text-primary shrink-0" />
            <h1 className="text-sm font-bold uppercase tracking-wider font-mono">
              Quant Predictor &amp; AI Brain
            </h1>
            <Badge variant="outline" className="font-mono text-[10px] border-primary/40 text-primary">
              6 MODELS · 1Y–5Y PROOF
            </Badge>
          </div>

          <div className="flex flex-wrap items-center gap-1.5 flex-1 sm:flex-initial justify-end">
            <div className="w-48 sm:w-56">
              <TickerSearch
                id="predictor-ticker-input"
                value={symbolInput}
                onChange={(val) => setSymbolInput(val.toUpperCase())}
                placeholder="STLTECH, RELIANCE, HAL..."
                className="h-7 text-[11px] font-mono bg-background/60"
              />
            </div>
            <Button
              type="button"
              size="sm"
              onClick={() => void loadSymbolAll(symbolInput)}
              disabled={loadingUnified}
              className="h-7 px-2.5 gap-1 text-[11px] font-mono uppercase tracking-wide"
            >
              {loadingUnified ? <Loader2 className="h-3 w-3 animate-spin" /> : <Radar className="h-3 w-3" />}
              Run All
            </Button>
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={() => void loadSymbolAll(symbolInput, { forceRefresh: true })}
              disabled={loadingUnified}
              className="h-7 px-2 gap-1 text-[11px] font-mono"
            >
              <RefreshCw className={`h-3 w-3 ${loadingUnified ? "animate-spin" : ""}`} />
            </Button>
          </div>
        </div>

        {topSetups?.bullish_setups && topSetups.bullish_setups.length > 0 && (
          <div className="flex flex-wrap items-center justify-between gap-2 pt-1.5 border-t border-border/60">
            <div className="flex flex-wrap items-center gap-1">
              <span className="text-[10px] font-mono uppercase tracking-wider text-muted-foreground mr-1">Top:</span>
              {topSetups.bullish_setups.slice(0, 8).map((st) => (
                <button
                  key={st.ticker}
                  type="button"
                  onClick={() => inspectTicker(st.ticker)}
                  className={`rounded-sm border px-1.5 py-0.5 text-[10px] font-mono transition-colors ${
                    activeSymbol === st.ticker
                      ? "bg-primary/15 border-primary/50 text-primary font-bold"
                      : "bg-background/50 hover:bg-muted border-border/70 text-muted-foreground hover:text-foreground"
                  }`}
                >
                  {st.ticker} <span className="text-emerald-500">{st.prob_up_10d}%</span>
                </button>
              ))}
            </div>
            <span className="hidden xl:inline text-[10px] font-mono text-muted-foreground">
              Zero-lookahead 1Y–5Y · LightGBM v2 · ZigZag · SMC OB · 8-Layer Guard
            </span>
          </div>
        )}
      </div>

      {/* Main Unified Tabs */}
      <Tabs value={activeTab} onValueChange={(v) => setActiveTab(normalizeTab(v))}>
        <TabsList className="flex-wrap h-auto">
          <TabsTrigger value="all_models" className="gap-1 text-[11px] font-mono uppercase tracking-wide">
            <Activity className="h-3 w-3" />
            All Models ({activeSymbol})
          </TabsTrigger>
          <TabsTrigger value="accuracy_scan" className="gap-1 text-[11px] font-mono uppercase tracking-wide">
            <Trophy className="h-3 w-3" />
            Accuracy Scanner
          </TabsTrigger>
          <TabsTrigger value="ml_tech" className="gap-1 text-[11px] font-mono uppercase tracking-wide">
            <ShieldCheck className="h-3 w-3" />
            ML &amp; Technicals
          </TabsTrigger>
          <TabsTrigger value="setups_scorecard" className="gap-1 text-[11px] font-mono uppercase tracking-wide">
            <Sparkles className="h-3 w-3" />
            Setups ({(topSetups?.bullish_setups?.length ?? 0) + (topSetups?.bearish_setups?.length ?? 0)})
          </TabsTrigger>
          <TabsTrigger value="debate" className="gap-1 text-[11px] font-mono uppercase tracking-wide">
            <Bot className="h-3 w-3" />
            AI Debate
          </TabsTrigger>
        </TabsList>

        {/* TAB 1: ALL MODELS + ACTUAL VS PREDICTED + OPTIMAL AI */}
        <TabsContent value="all_models" className="mt-2.5">
          {loadingUnified && !unifiedData ? (
            <div className="space-y-2.5" aria-busy="true">
              <Card>
                <CardContent className="p-3.5 space-y-3 animate-pulse">
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-2">
                      <div className="h-6 w-28 rounded bg-muted" />
                      <div className="h-5 w-20 rounded bg-muted" />
                    </div>
                    <span className="text-xs font-mono text-muted-foreground flex items-center gap-1.5">
                      <Loader2 className="h-3.5 w-3.5 animate-spin text-primary" />
                      Running 6 models &amp; 5Y audit for {symbolInput}…
                    </span>
                  </div>
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                    {[0, 1, 2, 3].map((k) => (
                      <div key={k} className="h-14 rounded-lg border border-border/60 bg-muted/30" />
                    ))}
                  </div>
                </CardContent>
              </Card>
              <Card>
                <CardContent className="p-3.5 space-y-3 animate-pulse">
                  <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2">
                    {[0, 1, 2, 3, 4, 5].map((k) => (
                      <div key={k} className="h-9 rounded-md bg-muted/60" />
                    ))}
                  </div>
                  <div className="h-[340px] rounded-lg bg-muted/30 border border-border/50" />
                </CardContent>
              </Card>
            </div>
          ) : unifiedData ? (
            <UnifiedQuantBrain
              key={unifiedData.symbol}
              data={unifiedData}
              periodKey={periodKey}
              onPeriodChange={setPeriodKey}
              horizon={horizon}
              onHorizonChange={(h) => {
                setHorizon(h);
                void loadSymbolAll(activeSymbol, { h, m: mode });
              }}
              mode={mode}
              onModeChange={(m) => {
                setMode(m);
                void loadSymbolAll(activeSymbol, { h: horizon, m });
              }}
            />
          ) : unifiedError ? (
            <Card className="border-rose-500/35 bg-rose-500/[0.04]">
              <CardContent className="py-10 text-center space-y-3">
                <p className="text-sm font-semibold">Unable to load Quant Models for {activeSymbol}</p>
                <p className="text-xs text-muted-foreground max-w-md mx-auto">{unifiedError}</p>
                <Button size="sm" onClick={() => void loadSymbolAll(activeSymbol, { forceRefresh: true })}>
                  Retry Analysis
                </Button>
              </CardContent>
            </Card>
          ) : null}
        </TabsContent>

        {/* TAB 2: UNIVERSE ACCURACY SCANNER */}
        <TabsContent value="accuracy_scan" className="mt-2.5">
          <UniverseAccuracyScanner
            universe={universe}
            onUniverseChange={(slug) => workflow.setUniverse(slug)}
            horizon={horizon}
            mode={mode}
            selectedSymbol={activeSymbol}
            onSelectSymbol={(sym) => inspectTicker(sym, "all_models")}
          />
        </TabsContent>

        {/* TAB 3: ML HORIZONS, DELIVERY, RS, SMC + 20+ TECHNICALS & 8-LAYER GUARD + S/R */}
        <TabsContent value="ml_tech" className="space-y-3 mt-2.5">
          {swingPred && (
            <Card className="border-primary/25">
              <CardHeader className="pb-2">
                <CardTitle className="flex flex-wrap items-center justify-between gap-2 text-base">
                  <span>
                    {swingPred.ticker} — LightGBM v2 Multi-Horizon &amp; Edge Modules
                  </span>
                  <div className="flex items-center gap-2 text-xs">
                    {swingPred.conviction_tier && <Badge variant="outline">{swingPred.conviction_tier}</Badge>}
                    <Badge variant="outline">{swingPred.forecast_bias}</Badge>
                    <Button type="button" variant="outline" size="sm" className="h-7 text-xs gap-1" onClick={() => setSizeOpen(true)}>
                      <Calculator className="h-3.5 w-3.5" /> Size Trade
                    </Button>
                  </div>
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-4">
                <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                  {[
                    { label: "5-Day Move Forecast", data: swingPred.horizons.d5 },
                    { label: "10-Day Move Forecast", data: swingPred.horizons.d10 },
                    { label: "20-Day Move Forecast", data: swingPred.horizons.d20 },
                  ].map(({ label, data }) => (
                    <div key={label} className="rounded-lg border p-3 space-y-2 bg-muted/30">
                      <div className="flex items-center justify-between text-xs">
                        <span className="font-semibold">{label}</span>
                        <span className="font-mono text-muted-foreground">
                          Med {data.expected_median_pct >= 0 ? "+" : ""}
                          {data.expected_median_pct}%
                        </span>
                      </div>
                      <div className="flex items-center justify-between text-xs font-mono">
                        <span className="text-emerald-500 font-semibold">UP {data.prob_up}%</span>
                        <span className="text-rose-500 font-semibold">DOWN {data.prob_down}%</span>
                      </div>
                      <div className="h-2 w-full rounded-full bg-rose-500/35 overflow-hidden flex">
                        <div className="h-full bg-emerald-500" style={{ width: `${data.prob_up}%` }} />
                      </div>
                      <div className="text-[11px] font-mono text-muted-foreground flex justify-between">
                        <span>Range (P25–P75):</span>
                        <span>
                          {data.range_p25_pct >= 0 ? "+" : ""}
                          {data.range_p25_pct}% to {data.range_p75_pct >= 0 ? "+" : ""}
                          {data.range_p75_pct}%
                        </span>
                      </div>
                    </div>
                  ))}
                </div>

                {swingPred.triple_barrier && (
                  <div className="rounded-lg border border-primary/20 bg-primary/5 p-3 flex flex-wrap items-center justify-between gap-3 text-xs">
                    <div className="flex items-center gap-2 font-semibold">
                      <Target className="h-4 w-4 text-primary" />
                      Triple-Barrier (+2.0 ATR / -1.2 ATR · 12D)
                    </div>
                    <div className="flex flex-wrap gap-4 font-mono">
                      <span className="text-emerald-500">Target ₹{swingPred.triple_barrier.target_price} ({swingPred.triple_barrier.target_pct}%)</span>
                      <span className="text-rose-500">Stop ₹{swingPred.triple_barrier.stop_price} ({swingPred.triple_barrier.stop_pct}%)</span>
                      <span>Hit First: <b>{swingPred.triple_barrier.prob_target_first}%</b></span>
                      <span>Exp: <b>{swingPred.triple_barrier.expected_r}R</b></span>
                    </div>
                  </div>
                )}

                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 text-xs">
                  <div className="rounded-lg border p-3 space-y-1">
                    <div className="font-semibold">1. NSE Delivery Flow</div>
                    <div className="font-mono font-bold">
                      {swingPred.delivery?.available ? `${swingPred.delivery.latest_deliv_pct}%` : "Warming"}
                    </div>
                    <div className="text-muted-foreground font-mono">
                      Z-Score: {swingPred.delivery?.deliv_qty_zscore ?? "—"}σ
                    </div>
                  </div>
                  <div className="rounded-lg border p-3 space-y-1">
                    <div className="font-semibold">2. RS &amp; Squeeze / VCP</div>
                    <div className="font-mono">Mansfield RS: <b>{swingPred.relative_strength?.mansfield_rs_pct ?? "—"}%</b></div>
                    <div className="text-muted-foreground font-mono">VCP {swingPred.compression?.vcp_score ?? "—"}/100</div>
                  </div>
                  <div className="rounded-lg border p-3 space-y-1">
                    <div className="font-semibold">3. Flow &amp; Divergences</div>
                    <div className="font-mono">CMF {swingPred.divergences?.cmf_20 ?? "—"} · RSI {swingPred.divergences?.rsi_14 ?? "—"}</div>
                    <div className="text-muted-foreground">{swingPred.divergences?.bias || "NEUTRAL"}</div>
                  </div>
                  <div className="rounded-lg border p-3 space-y-1">
                    <div className="font-semibold">4. Daily SMC Structure</div>
                    <div className="font-mono">{swingPred.smc_structure?.latest_bos_choch || "None"}</div>
                    <div className="text-muted-foreground">{swingPred.smc_structure?.smc_bias || "NEUTRAL"}</div>
                  </div>
                </div>
              </CardContent>
            </Card>
          )}

          {/* Embedded 20+ Technicals, S/R Pivots & Dhan 24 Consensus */}
          <TechnicalsGuardPanel
            symbol={activeSymbol}
            initialSubTab={urlTab === "sr" ? "sr" : "indicators"}
          />
        </TabsContent>

        {/* TAB 4: HIGH-CONVICTION SETUPS & LIGHTGBM SCORECARD */}
        <TabsContent value="setups_scorecard" className="space-y-3 mt-2.5">
          <GlobalUniverseBar
            universe={universe}
            onUniverseChange={(slug) => workflow.setUniverse(slug)}
            onRefresh={() => void fetchTopSetups(universe)}
            loading={loadingSetups}
            lastUpdatedLabel={
              topSetups ? `${topSetups.enriched_count}/${topSetups.total_scanned} stocks (${topSetups.model_version})` : undefined
            }
          />

          {topSetups && (
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 text-xs">
              <Card>
                <CardHeader className="pb-2">
                  <CardTitle className="text-sm text-emerald-500 flex items-center gap-1.5">
                    <TrendingUp className="h-4 w-4" />
                    Bullish High-Conviction Setups ({topSetups.bullish_setups?.length ?? 0})
                  </CardTitle>
                </CardHeader>
                <CardContent className="space-y-1.5">
                  {(topSetups.bullish_setups || []).map((st) => (
                    <button
                      key={`bull-${st.ticker}`}
                      type="button"
                      onClick={() => inspectTicker(st.ticker, "all_models")}
                      className="w-full text-left flex items-center justify-between rounded border px-2.5 py-2 hover:bg-emerald-500/10"
                    >
                      <div className="flex items-center gap-2">
                        <b className="font-mono text-sm">{st.ticker}</b>
                        <Badge variant="outline" className="text-[10px]">{st.conviction_tier || st.forecast_bias}</Badge>
                      </div>
                      <span className="font-mono text-emerald-500 font-semibold">10D UP {st.prob_up_10d}%</span>
                    </button>
                  ))}
                </CardContent>
              </Card>

              <Card>
                <CardHeader className="pb-2">
                  <CardTitle className="text-sm text-rose-500 flex items-center gap-1.5">
                    <TrendingDown className="h-4 w-4" />
                    Bearish / Distribution Setups ({topSetups.bearish_setups?.length ?? 0})
                  </CardTitle>
                </CardHeader>
                <CardContent className="space-y-1.5">
                  {(topSetups.bearish_setups || []).map((st) => (
                    <button
                      key={`bear-${st.ticker}`}
                      type="button"
                      onClick={() => inspectTicker(st.ticker, "all_models")}
                      className="w-full text-left flex items-center justify-between rounded border px-2.5 py-2 hover:bg-rose-500/10"
                    >
                      <div className="flex items-center gap-2">
                        <b className="font-mono text-sm">{st.ticker}</b>
                        <Badge variant="outline" className="text-[10px]">{st.conviction_tier || st.forecast_bias}</Badge>
                      </div>
                      <span className="font-mono text-rose-500 font-semibold">
                        10D DN {(100 - st.prob_up_10d).toFixed(1)}%
                      </span>
                    </button>
                  ))}
                </CardContent>
              </Card>
            </div>
          )}

          {scorecard && (
            <Card>
              <CardHeader className="pb-3">
                <CardTitle className="flex flex-wrap items-center justify-between gap-2 text-base">
                  <span className="flex items-center gap-2">
                    <Trophy className="h-5 w-5 text-amber-500" />
                    Hybrid LightGBM v2 Purged OOS &amp; Live Ledger
                  </span>
                  <div className="flex items-center gap-2">
                    {scorecard.model_meta && (
                      <Badge variant="outline" className="font-mono text-xs">
                        {scorecard.model_meta.stock_count} Stocks · {scorecard.model_meta.feature_count} Feats
                      </Badge>
                    )}
                    <Button size="sm" variant="outline" className="h-7 text-xs gap-1" onClick={() => void handleRetrain()} disabled={trainingModel}>
                      <RefreshCw className={`h-3 w-3 ${trainingModel ? "animate-spin" : ""}`} />
                      {trainingModel ? "Retraining..." : "Retrain v2 Model"}
                    </Button>
                  </div>
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-4">
                <div className="grid grid-cols-2 md:grid-cols-4 gap-3 text-xs font-mono">
                  <div className="rounded border p-3 bg-muted/20">
                    <div className="text-muted-foreground font-sans">10D Top-10% Win</div>
                    <div className="text-lg font-bold text-emerald-500">
                      {scorecard.model_meta?.oos_metrics?.d10?.top_10_win_rate_pct ?? "—"}%
                    </div>
                  </div>
                  <div className="rounded border p-3 bg-muted/20">
                    <div className="text-muted-foreground font-sans">10D Bot-10% Down</div>
                    <div className="text-lg font-bold text-rose-500">
                      {scorecard.model_meta?.oos_metrics?.d10?.bottom_10_down_rate_pct ?? "—"}%
                    </div>
                  </div>
                  <div className="rounded border p-3 bg-muted/20">
                    <div className="text-muted-foreground font-sans">Triple-Barrier Top-10%</div>
                    <div className="text-lg font-bold">{scorecard.model_meta?.oos_metrics?.tb12?.top_10_win_rate_pct ?? "—"}%</div>
                  </div>
                  <div className="rounded border p-3 bg-muted/20">
                    <div className="text-muted-foreground font-sans">Live Auto-Grader</div>
                    <div className="text-lg font-bold">
                      {scorecard.live_ledger?.hit_rate_10d_pct != null
                        ? `${scorecard.live_ledger.hit_rate_10d_pct}%`
                        : `${scorecard.live_ledger?.total_logged ?? 0} Logged`}
                    </div>
                  </div>
                </div>

                {recentPreds.length > 0 && (
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Symbol</TableHead>
                        <TableHead>Date</TableHead>
                        <TableHead className="text-right">Price</TableHead>
                        <TableHead>Tier</TableHead>
                        <TableHead className="text-right">10D UP%</TableHead>
                        <TableHead className="text-right">Actual 10D</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {recentPreds.slice(0, 15).map((p, idx) => (
                        <TableRow key={`${p.ticker}-${idx}`} className="cursor-pointer hover:bg-muted/40" onClick={() => inspectTicker(p.ticker, "all_models")}>
                          <TableCell className="font-mono font-semibold">{p.ticker}</TableCell>
                          <TableCell className="font-mono text-xs">{p.prediction_date}</TableCell>
                          <TableCell className="text-right font-mono">₹{p.price_at_pred}</TableCell>
                          <TableCell className="text-xs">{p.conviction_tier || p.forecast_bias}</TableCell>
                          <TableCell className="text-right font-mono">{p.prob_up_10d}%</TableCell>
                          <TableCell className="text-right font-mono">
                            {p.actual_10d_ret_pct != null ? `${p.actual_10d_ret_pct}%` : "Pending"}
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                )}
              </CardContent>
            </Card>
          )}
        </TabsContent>

        {/* TAB 5: DEEP MULTI-AGENT AI DEBATE & PERSONAL TRADE JOURNAL */}
        <TabsContent value="debate" className="mt-2.5">
          <AnalysisWorkspacePanel
            initialSymbol={activeSymbol}
            initialSubTab={urlTab === "history" ? "history" : "run"}
          />
        </TabsContent>
      </Tabs>

      <PositionSizeCalculator
        open={sizeOpen}
        onClose={() => setSizeOpen(false)}
        ticker={swingPred?.ticker || activeSymbol}
        defaultEntry={swingPred?.price || unifiedData?.price}
        defaultSL={swingPred?.triple_barrier?.stop_price}
        defaultTarget={swingPred?.triple_barrier?.target_price}
      />
    </div>
  );
}

export default function PredictorPage() {
  return (
    <Suspense fallback={<div className="p-6 text-sm text-muted-foreground">Loading Unified Predictor...</div>}>
      <PredictorPageInner />
    </Suspense>
  );
}
