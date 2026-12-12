"use client";

import { Suspense, useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import {
  getSwingPrediction,
  getSwingScorecard,
  getSwingTopSetups,
  trainSwingModel,
} from "@/lib/api";
import { useRecommendationWorkflowStore } from "@/lib/store";
import { GlobalUniverseBar } from "@/components/GlobalUniverseBar";
import { TickerSearch } from "@/components/TickerSearch";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { toast } from "sonner";
import { errorMessage } from "@/lib/utils";
import {
  CandlestickChart,
  Layers,
  Loader2,
  Radar,
  RefreshCw,
  Search,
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
    graded_5d_count: number;
    hit_rate_5d_pct?: number | null;
    graded_10d_count: number;
    hit_rate_10d_pct?: number | null;
    avg_ret_10d_pct?: number | null;
    high_conviction_10d_count: number;
    high_conviction_10d_hit_pct?: number | null;
    graded_20d_count: number;
    hit_rate_20d_pct?: number | null;
    tb_graded_count: number;
    tb_win_rate_pct?: number | null;
    tb_avg_r?: number | null;
    recent_predictions: Array<{
      ticker: string;
      prediction_date: string;
      price_at_pred: number;
      forecast_bias: string;
      conviction_tier: string;
      prob_up_10d: number;
      prob_triple_barrier?: number | null;
      target_price?: number | null;
      stop_price?: number | null;
      actual_10d_ret_pct?: number | null;
      hit_10d?: number | null;
      tb_outcome?: string | null;
      tb_r_multiple?: number | null;
    }>;
  };
};

type TopSetupItem = {
  ticker: string;
  conviction_tier?: string;
  forecast_bias?: string;
  prob_up_10d: number;
  prob_triple_barrier?: number | null;
  expected_r?: number | null;
  target_price?: number | null;
  stop_price?: number | null;
  hmm_state?: string | null;
  vcp_score?: number | null;
  mansfield_rs_pct?: number | null;
  deliv_zscore?: number | null;
  squeeze_on?: boolean;
  is_pre_move?: boolean;
  early_drivers?: string[];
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

function normalizePredictorTab(raw: string | null): "forecast" | "setups" | "scorecard" {
  if (raw === "setups") return "setups";
  if (raw === "scorecard") return "scorecard";
  return "forecast";
}

function PredictorPageInner() {
  const searchParams = useSearchParams();
  const workflow = useRecommendationWorkflowStore();
  const universe = workflow.universe || "nifty100_plus_csv";

  const urlSymbol = (searchParams.get("symbol") || searchParams.get("ticker") || "").trim().toUpperCase();
  const urlTab = searchParams.get("tab");

  const [activeTab, setActiveTab] = useState<"forecast" | "setups" | "scorecard">(() => normalizePredictorTab(urlTab));
  const [symbolInput, setSymbolInput] = useState<string>(urlSymbol || workflow.selectedTicker || "RELIANCE");
  const [loadingPred, setLoadingPred] = useState(false);
  const [loadingSetups, setLoadingSetups] = useState(false);
  const [trainingModel, setTrainingModel] = useState(false);
  const [swingPred, setSwingPred] = useState<SwingPredictionPayload | null>(null);
  const [scorecard, setScorecard] = useState<SwingScorecardPayload | null>(null);
  const [topSetups, setTopSetups] = useState<SwingTopSetupsPayload | null>(null);

  useEffect(() => {
    if (urlTab) setActiveTab(normalizePredictorTab(urlTab));
  }, [urlTab]);

  const fetchForecast = useCallback(async (targetSym: string, forceRefresh = false) => {
    const clean = targetSym.trim().toUpperCase();
    if (!clean) return;
    setLoadingPred(true);
    try {
      const res = (await getSwingPrediction(clean, forceRefresh)) as SwingPredictionPayload;
      setSwingPred(res);
      workflow.setSelectedTicker(clean);
    } catch (err) {
      toast.error(errorMessage(err, `Could not generate forecast for ${clean}`));
    } finally {
      setLoadingPred(false);
    }
  }, [workflow]);

  const fetchTopSetups = useCallback(async (uSlug: string) => {
    setLoadingSetups(true);
    try {
      const res = (await getSwingTopSetups(uSlug, 12)) as SwingTopSetupsPayload;
      setTopSetups(res);
    } catch (err) {
      toast.error(errorMessage(err, "Failed to scan high-conviction setups"));
    } finally {
      setLoadingSetups(false);
    }
  }, []);

  const fetchScorecard = useCallback(async () => {
    try {
      const res = (await getSwingScorecard()) as SwingScorecardPayload;
      setScorecard(res);
    } catch {
      // ignore initial error
    }
  }, []);

  useEffect(() => {
    const initSym = urlSymbol || workflow.selectedTicker || "RELIANCE";
    setSymbolInput(initSym);
    void fetchForecast(initSym);
    void fetchScorecard();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [urlSymbol]);

  useEffect(() => {
    void fetchTopSetups(universe);
  }, [universe, fetchTopSetups]);

  const handleRetrain = async () => {
    setTrainingModel(true);
    try {
      await trainSwingModel();
      toast.success("Hybrid LightGBM v2 retrained on latest 5Y NSE history!");
      await Promise.all([fetchScorecard(), fetchTopSetups(universe), fetchForecast(symbolInput)]);
    } catch (err) {
      toast.error(errorMessage(err, "Model retrain failed"));
    } finally {
      setTrainingModel(false);
    }
  };

  const inspectTicker = (tkr: string) => {
    const clean = tkr.trim().toUpperCase();
    setSymbolInput(clean);
    setActiveTab("forecast");
    void fetchForecast(clean);
  };

  const recentPreds = scorecard?.live_ledger?.recent_predictions || [];

  return (
    <div className="p-4 sm:p-6 space-y-5 max-w-[1440px] mx-auto">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-xl sm:text-2xl font-bold tracking-tight flex items-center gap-2">
              <Radar className="h-6 w-6 text-primary" />
              Cash Equity Advance Move Predictor
            </h1>
            <Badge variant="outline" className="font-mono text-[11px] border-primary/40 text-primary">
              5D / 10D / 20D · Hybrid LightGBM v2
            </Badge>
          </div>
          <p className="text-xs sm:text-sm text-muted-foreground mt-0.5">
            Predicts multi-day UP/DOWN probability, Triple-Barrier (+2.0 / -1.2 ATR) expectancy, Institutional NSE Delivery Z-scores, Mansfield RS, TTM Squeeze/VCP &amp; Daily SMC structure.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Link
            href={`/technicals?symbol=${encodeURIComponent(symbolInput)}`}
            className={buttonVariants({ variant: "outline", size: "sm", className: "h-8 text-xs gap-1.5" })}
          >
            <ShieldCheck className="h-3.5 w-3.5" />
            Technicals &amp; Guard
          </Link>
          <Link
            href={`/charts?ticker=${encodeURIComponent(symbolInput)}`}
            className={buttonVariants({ variant: "outline", size: "sm", className: "h-8 text-xs gap-1.5" })}
          >
            <CandlestickChart className="h-3.5 w-3.5" />
            Chart
          </Link>
          <Link
            href="/universes"
            className={buttonVariants({ variant: "outline", size: "sm", className: "h-8 text-xs gap-1.5" })}
          >
            <Layers className="h-3.5 w-3.5" />
            15 Sector CSVs
          </Link>
        </div>
      </div>

      {/* Universe / Sector Filter Bar */}
      <GlobalUniverseBar
        universe={universe}
        onUniverseChange={(slug) => workflow.setUniverse(slug)}
        onRefresh={() => void fetchTopSetups(universe)}
        loading={loadingSetups}
        lastUpdatedLabel={
          topSetups
            ? `${topSetups.enriched_count}/${topSetups.total_scanned} stocks scored (${topSetups.model_version})`
            : undefined
        }
      />

      {/* Symbol Input Bar */}
      <Card>
        <CardContent className="pt-4 pb-4">
          <div className="flex flex-wrap items-end gap-3">
            <div className="w-72">
              <label htmlFor="predictor-ticker-input" className="text-xs text-muted-foreground mb-1 block">
                NSE Cash Symbol
              </label>
              <TickerSearch
                id="predictor-ticker-input"
                value={symbolInput}
                onChange={(val) => setSymbolInput(val.toUpperCase())}
                placeholder="RELIANCE, TCS, HAL, TRENT..."
              />
            </div>
            <Button
              type="button"
              onClick={() => void fetchForecast(symbolInput, false)}
              disabled={loadingPred}
              className="gap-1.5"
            >
              {loadingPred ? <Loader2 className="h-4 w-4 animate-spin" /> : <Radar className="h-4 w-4" />}
              Predict Move
            </Button>
            <Button
              type="button"
              variant="outline"
              onClick={() => void fetchForecast(symbolInput, true)}
              disabled={loadingPred}
              className="gap-1.5"
              title="Pull fresh bars before running the 4-module predictor"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loadingPred ? "animate-spin" : ""}`} />
              Force Refresh
            </Button>

            {topSetups?.bullish_setups && topSetups.bullish_setups.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5 ml-auto">
                <span className="text-xs text-muted-foreground">Top Setups:</span>
                {topSetups.bullish_setups.slice(0, 5).map((st) => (
                  <button
                    key={st.ticker}
                    type="button"
                    onClick={() => inspectTicker(st.ticker)}
                    className={`rounded-md border px-2 py-1 text-xs font-mono transition-colors ${
                      symbolInput === st.ticker
                        ? "bg-primary/15 border-primary text-primary font-semibold"
                        : "bg-card hover:bg-muted border-border"
                    }`}
                  >
                    {st.ticker} <span className="text-emerald-600 dark:text-emerald-400">{st.prob_up_10d}%</span>
                  </button>
                ))}
              </div>
            )}
          </div>
        </CardContent>
      </Card>

      <Tabs value={activeTab} onValueChange={(v) => setActiveTab(normalizePredictorTab(v))}>
        <TabsList className="flex-wrap h-auto">
          <TabsTrigger value="forecast" className="gap-1.5">
            <Radar className="h-3.5 w-3.5" />
            Symbol Forecast ({swingPred?.ticker || symbolInput})
          </TabsTrigger>
          <TabsTrigger value="setups" className="gap-1.5">
            <Sparkles className="h-3.5 w-3.5" />
            High-Conviction Setups ({(topSetups?.bullish_setups?.length ?? 0) + (topSetups?.bearish_setups?.length ?? 0)})
          </TabsTrigger>
          <TabsTrigger value="scorecard" className="gap-1.5">
            <Trophy className="h-3.5 w-3.5" />
            Model Scorecard &amp; Live Ledger
          </TabsTrigger>
        </TabsList>

        {/* TAB 1: SINGLE SYMBOL FORECAST */}
        <TabsContent value="forecast" className="space-y-4 mt-4">
          {swingPred ? (
            <Card className="border-primary/25">
              <CardHeader className="pb-3">
                <CardTitle className="flex flex-wrap items-center justify-between gap-2 text-base">
                  <span className="flex items-center gap-2">
                    <Radar className="h-5 w-5 text-primary" />
                    {swingPred.ticker} — ₹{swingPred.price}
                    {swingPred.as_of_date && (
                      <span className="text-xs font-normal font-mono text-muted-foreground">
                        (as of {swingPred.as_of_date})
                      </span>
                    )}
                  </span>
                  <div className="flex flex-wrap items-center gap-2 text-xs">
                    {swingPred.conviction_tier && (
                      <Badge
                        variant="outline"
                        className={
                          swingPred.conviction_tier.includes("HIGH CONVICTION UP")
                            ? "border-emerald-500/60 bg-emerald-500/20 text-emerald-700 dark:text-emerald-300 font-semibold"
                            : swingPred.conviction_tier.includes("HIGH CONVICTION DOWN")
                              ? "border-rose-500/60 bg-rose-500/20 text-rose-700 dark:text-rose-300 font-semibold"
                              : swingPred.conviction_tier.includes("SKIP")
                                ? "border-muted-foreground/40 text-muted-foreground"
                                : "border-primary/40 bg-primary/10 text-primary"
                        }
                      >
                        {swingPred.conviction_tier}
                      </Badge>
                    )}
                    <Badge
                      variant="outline"
                      className={
                        swingPred.forecast_bias.includes("UP")
                          ? "border-emerald-500/50 bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                          : swingPred.forecast_bias.includes("DOWN")
                            ? "border-rose-500/50 bg-rose-500/15 text-rose-700 dark:text-rose-300"
                            : ""
                      }
                    >
                      {swingPred.forecast_bias.includes("UP") ? (
                        <TrendingUp className="h-3 w-3 mr-1" />
                      ) : swingPred.forecast_bias.includes("DOWN") ? (
                        <TrendingDown className="h-3 w-3 mr-1" />
                      ) : null}
                      {swingPred.forecast_bias}
                    </Badge>
                    {swingPred.model_version === "lgbm_v2" && (
                      <Badge variant="secondary" className="font-mono">
                        Hybrid LGBM v2
                      </Badge>
                    )}
                    <Badge variant="outline" className="font-mono">
                      HMM: {swingPred.hmm_regime.state} ({swingPred.hmm_regime.confidence_pct}%)
                    </Badge>
                    {swingPred.walk_forward?.cross_sectional_oos_top10_pct != null && (
                      <Badge variant="secondary" className="font-mono">
                        OOS Top-10%: {swingPred.walk_forward.cross_sectional_oos_top10_pct}% · Bot-10% Dn:{" "}
                        {swingPred.walk_forward.cross_sectional_oos_bot10_down_pct ?? "—"}%
                      </Badge>
                    )}
                  </div>
                </CardTitle>
                <p className="text-xs text-muted-foreground mt-1">{swingPred.advance_signal}</p>
              </CardHeader>
              <CardContent className="space-y-4">
                {/* 5D / 10D / 20D Probability Horizons */}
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
                        <span className="text-emerald-600 dark:text-emerald-400 font-semibold">
                          UP {data.prob_up}%
                        </span>
                        <span className="text-rose-600 dark:text-rose-400 font-semibold">
                          DOWN {data.prob_down}%
                        </span>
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

                {/* Triple-Barrier Execution Plan */}
                {swingPred.triple_barrier && (
                  <div className="rounded-lg border border-primary/20 bg-primary/5 p-3 flex flex-wrap items-center justify-between gap-3 text-xs">
                    <div className="flex items-center gap-2 font-semibold">
                      <Target className="h-4 w-4 text-primary" />
                      <span>Triple-Barrier Plan (+2.0 ATR before -1.2 ATR · 12 Trading Days)</span>
                    </div>
                    <div className="flex flex-wrap items-center gap-4 font-mono">
                      <span className="text-emerald-600 dark:text-emerald-400">
                        Target: <b>₹{swingPred.triple_barrier.target_price}</b> (+{swingPred.triple_barrier.target_pct}%)
                      </span>
                      <span className="text-rose-600 dark:text-rose-400">
                        Stop: <b>₹{swingPred.triple_barrier.stop_price}</b> ({swingPred.triple_barrier.stop_pct}%)
                      </span>
                      <span>
                        Hit Target First: <b>{swingPred.triple_barrier.prob_target_first}%</b>
                      </span>
                      <span
                        className={
                          swingPred.triple_barrier.expected_r >= 0.15
                            ? "text-emerald-600 dark:text-emerald-400 font-bold"
                            : swingPred.triple_barrier.expected_r < 0
                              ? "text-rose-600 dark:text-rose-400 font-bold"
                              : "font-bold"
                        }
                      >
                        Exp: {swingPred.triple_barrier.expected_r >= 0 ? "+" : ""}
                        {swingPred.triple_barrier.expected_r}R
                      </span>
                    </div>
                  </div>
                )}

                {/* Early Drivers & Warnings */}
                {(swingPred.early_drivers?.length > 0 || swingPred.early_warnings?.length > 0) && (
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-xs">
                    <div className="rounded-lg border border-emerald-500/25 bg-emerald-500/5 p-3 space-y-1">
                      <div className="font-semibold text-emerald-700 dark:text-emerald-300">Early Bullish Drivers</div>
                      {swingPred.early_drivers?.length ? (
                        swingPred.early_drivers.map((drv, i) => (
                          <div key={i} className="text-muted-foreground">• {drv}</div>
                        ))
                      ) : (
                        <div className="text-muted-foreground">None triggered right now.</div>
                      )}
                    </div>
                    <div className="rounded-lg border border-rose-500/25 bg-rose-500/5 p-3 space-y-1">
                      <div className="font-semibold text-rose-700 dark:text-rose-300">Early Distribution / Risk Warnings</div>
                      {swingPred.early_warnings?.length ? (
                        swingPred.early_warnings.map((warn, i) => (
                          <div key={i} className="text-muted-foreground">• {warn}</div>
                        ))
                      ) : (
                        <div className="text-muted-foreground">No bearish distribution warnings.</div>
                      )}
                    </div>
                  </div>
                )}

                {/* 4 Edge Modules */}
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 text-xs">
                  <div className="rounded-lg border p-3 space-y-1.5">
                    <div className="flex items-center justify-between">
                      <span className="font-semibold">1. NSE Delivery Flow</span>
                      {swingPred.delivery?.available && (
                        <Badge variant="outline" className="text-[10px] px-1.5 py-0">
                          {swingPred.delivery.accumulation_tag}
                        </Badge>
                      )}
                    </div>
                    {swingPred.delivery?.available ? (
                      <>
                        <div className="font-mono text-sm font-bold">
                          {swingPred.delivery.latest_deliv_pct}%{" "}
                          <span className="text-xs font-normal text-muted-foreground">
                            (20d avg {swingPred.delivery.avg_20d_deliv_pct}%)
                          </span>
                        </div>
                        <div className="text-muted-foreground font-mono">
                          Deliv Z-Score: <b>{swingPred.delivery.deliv_qty_zscore}σ</b> · {swingPred.delivery.deliv_ratio}x vol
                        </div>
                        {swingPred.delivery.history && swingPred.delivery.history.length > 0 && (
                          <div className="flex flex-wrap gap-1 pt-1">
                            {swingPred.delivery.history.slice(-5).map((pt) => (
                              <span key={pt.date} className="rounded bg-muted px-1.5 py-0.5 text-[10px] font-mono">
                                {pt.date.slice(5)}:{Math.round(pt.deliv_pct)}%
                              </span>
                            ))}
                          </div>
                        )}
                      </>
                    ) : (
                      <p className="text-muted-foreground">Delivery cache warming from NSE Bhavcopy.</p>
                    )}
                  </div>

                  <div className="rounded-lg border p-3 space-y-1.5">
                    <div className="flex items-center justify-between">
                      <span className="font-semibold">2. RS &amp; Squeeze / VCP</span>
                      <Badge variant="outline" className="text-[10px] px-1.5 py-0">
                        {swingPred.relative_strength.rs_rating || "N/A"}
                      </Badge>
                    </div>
                    <div className="font-mono">
                      Mansfield RS vs NIFTY:{" "}
                      <b>
                        {swingPred.relative_strength.mansfield_rs_pct != null
                          ? `${swingPred.relative_strength.mansfield_rs_pct >= 0 ? "+" : ""}${swingPred.relative_strength.mansfield_rs_pct}%`
                          : "N/A"}
                      </b>
                    </div>
                    <div className="font-mono">
                      TTM Squeeze:{" "}
                      <b className={swingPred.compression.squeeze_on ? "text-amber-600 dark:text-amber-400" : ""}>
                        {swingPred.compression.squeeze_on
                          ? `ON (${swingPred.compression.squeeze_bars}d)`
                          : swingPred.compression.squeeze_fired
                            ? "FIRED"
                            : "OFF"}
                      </b>{" "}
                      · Mom {swingPred.compression.momentum_dir}
                    </div>
                    <div className="font-mono text-muted-foreground">
                      VCP Score: <b>{swingPred.compression.vcp_score}/100</b> · 5D Coil {swingPred.compression.tight_5d_range_pct}%
                    </div>
                  </div>

                  <div className="rounded-lg border p-3 space-y-1.5">
                    <div className="flex items-center justify-between">
                      <span className="font-semibold">3. Flow &amp; Divergences</span>
                      <Badge variant="outline" className="text-[10px] px-1.5 py-0">
                        {swingPred.divergences.bias || "NEUTRAL"}
                      </Badge>
                    </div>
                    <div className="font-mono">
                      CMF-20: <b>{swingPred.divergences.cmf_20}</b> · RSI-14: <b>{swingPred.divergences.rsi_14}</b>
                    </div>
                    {swingPred.divergences.items && swingPred.divergences.items.length > 0 ? (
                      <div className="space-y-1 pt-0.5">
                        {swingPred.divergences.items.slice(0, 2).map((d, idx) => (
                          <div
                            key={`${d.indicator}-${idx}`}
                            className={d.direction === "BULLISH" ? "text-emerald-700 dark:text-emerald-300" : "text-rose-700 dark:text-rose-300"}
                          >
                            <b>{d.indicator}:</b> {d.detail}
                          </div>
                        ))}
                      </div>
                    ) : (
                      <p className="text-muted-foreground">No active RSI/OBV/CMF divergence.</p>
                    )}
                  </div>

                  <div className="rounded-lg border p-3 space-y-1.5">
                    <div className="flex items-center justify-between">
                      <span className="font-semibold">4. Daily SMC Structure</span>
                      <Badge variant="outline" className="text-[10px] px-1.5 py-0">
                        {swingPred.smc_structure.smc_bias || "NEUTRAL"}
                      </Badge>
                    </div>
                    <div className="font-mono">
                      Structure: <b>{swingPred.smc_structure.latest_bos_choch || "None"}</b>
                      {swingPred.smc_structure.structure_level ? ` @ ₹${swingPred.smc_structure.structure_level}` : ""}
                    </div>
                    <div className="font-mono text-muted-foreground">
                      Sweep:{" "}
                      {swingPred.smc_structure.liquidity_sweep
                        ? `${swingPred.smc_structure.liquidity_sweep.type} @ ₹${swingPred.smc_structure.liquidity_sweep.level}`
                        : "None (last 10d)"}
                    </div>
                    <div className="font-mono text-muted-foreground">
                      {swingPred.smc_structure.bull_fvg
                        ? `Bull FVG ₹${swingPred.smc_structure.bull_fvg.bot}–${swingPred.smc_structure.bull_fvg.top}`
                        : swingPred.smc_structure.bear_fvg
                          ? `Bear FVG ₹${swingPred.smc_structure.bear_fvg.bot}–${swingPred.smc_structure.bear_fvg.top}`
                          : "No nearby unfilled FVG"}
                    </div>
                  </div>
                </div>

                {/* Next Step Action Bar */}
                <div className="flex flex-wrap items-center gap-2 pt-2 border-t text-xs">
                  <span className="text-muted-foreground mr-1">Inspect {swingPred.ticker} further:</span>
                  <Link
                    href={`/charts?ticker=${encodeURIComponent(swingPred.ticker)}`}
                    className={buttonVariants({ variant: "outline", size: "sm", className: "h-7 text-xs gap-1" })}
                  >
                    <CandlestickChart className="h-3 w-3" /> Interactive Chart
                  </Link>
                  <Link
                    href={`/technicals?symbol=${encodeURIComponent(swingPred.ticker)}`}
                    className={buttonVariants({ variant: "outline", size: "sm", className: "h-7 text-xs gap-1" })}
                  >
                    <ShieldCheck className="h-3 w-3" /> 20+ Technicals &amp; 8-Layer Guard
                  </Link>
                  <Link
                    href={`/analysis?ticker=${encodeURIComponent(swingPred.ticker)}`}
                    className={buttonVariants({ variant: "outline", size: "sm", className: "h-7 text-xs gap-1" })}
                  >
                    <Search className="h-3 w-3" /> 10-Agent AI Debate
                  </Link>
                </div>
              </CardContent>
            </Card>
          ) : (
            <Card>
              <CardContent className="py-12 text-center text-sm text-muted-foreground">
                {loadingPred ? "Running 4-Module & Hybrid LGBM v2 forecast..." : "Enter any NSE symbol above and click Predict Move."}
              </CardContent>
            </Card>
          )}
        </TabsContent>

        {/* TAB 2: HIGH CONVICTION SETUPS ACROSS SELECTED SECTOR / UNIVERSE */}
        <TabsContent value="setups" className="space-y-4 mt-4">
          {topSetups ? (
            <>
              <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 text-xs">
                <Card>
                  <CardHeader className="pb-2">
                    <CardTitle className="text-sm text-emerald-700 dark:text-emerald-300 flex items-center justify-between">
                      <span>Top Bullish High-Conviction Setups ({topSetups.bullish_setups?.length ?? 0})</span>
                      <span className="font-mono text-[11px] font-normal text-muted-foreground">Click row for full forecast</span>
                    </CardTitle>
                  </CardHeader>
                  <CardContent className="space-y-1.5">
                    {topSetups.bullish_setups && topSetups.bullish_setups.length > 0 ? (
                      topSetups.bullish_setups.map((st) => (
                        <button
                          key={`bull-${st.ticker}`}
                          type="button"
                          onClick={() => inspectTicker(st.ticker)}
                          className="w-full text-left flex flex-wrap items-center justify-between gap-2 rounded border px-2.5 py-2 hover:bg-emerald-500/10 transition-colors"
                        >
                          <div className="flex items-center gap-1.5">
                            <b className="font-mono text-sm">{st.ticker}</b>
                            <Badge variant="outline" className="text-[10px] h-4 px-1 border-emerald-500/40 text-emerald-700 dark:text-emerald-300">
                              {st.conviction_tier || st.forecast_bias}
                            </Badge>
                            {st.is_pre_move && (
                              <Badge variant="secondary" className="text-[10px] h-4 px-1">
                                PRE-MOVE COIL
                              </Badge>
                            )}
                          </div>
                          <div className="font-mono text-[11px] flex items-center gap-2.5">
                            <span className="text-emerald-600 dark:text-emerald-400 font-semibold">
                              10D UP {st.prob_up_10d}%
                            </span>
                            {st.expected_r != null && (
                              <span className="text-muted-foreground">
                                {st.expected_r >= 0 ? "+" : ""}{st.expected_r}R
                              </span>
                            )}
                            {st.target_price != null && (
                              <span className="text-muted-foreground">T ₹{st.target_price}</span>
                            )}
                          </div>
                        </button>
                      ))
                    ) : (
                      <p className="text-muted-foreground py-4">No high-conviction bullish setups in this universe/regime.</p>
                    )}
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader className="pb-2">
                    <CardTitle className="text-sm text-rose-700 dark:text-rose-300 flex items-center justify-between">
                      <span>Top Bearish / Distribution Warnings ({topSetups.bearish_setups?.length ?? 0})</span>
                      <span className="font-mono text-[11px] font-normal text-muted-foreground">Click row to inspect</span>
                    </CardTitle>
                  </CardHeader>
                  <CardContent className="space-y-1.5">
                    {topSetups.bearish_setups && topSetups.bearish_setups.length > 0 ? (
                      topSetups.bearish_setups.map((st) => (
                        <button
                          key={`bear-${st.ticker}`}
                          type="button"
                          onClick={() => inspectTicker(st.ticker)}
                          className="w-full text-left flex flex-wrap items-center justify-between gap-2 rounded border px-2.5 py-2 hover:bg-rose-500/10 transition-colors"
                        >
                          <div className="flex items-center gap-1.5">
                            <b className="font-mono text-sm">{st.ticker}</b>
                            <Badge variant="outline" className="text-[10px] h-4 px-1 border-rose-500/40 text-rose-700 dark:text-rose-300">
                              {st.conviction_tier || st.forecast_bias}
                            </Badge>
                          </div>
                          <div className="font-mono text-[11px] flex items-center gap-2.5">
                            <span className="text-rose-600 dark:text-rose-400 font-semibold">
                              10D DN {(100 - st.prob_up_10d).toFixed(1)}%
                            </span>
                            {st.hmm_state && <span className="text-muted-foreground">{st.hmm_state}</span>}
                          </div>
                        </button>
                      ))
                    ) : (
                      <p className="text-muted-foreground py-4">No strong bearish warnings in this universe.</p>
                    )}
                  </CardContent>
                </Card>
              </div>

              {topSetups.pre_move_coils && topSetups.pre_move_coils.length > 0 && (
                <Card>
                  <CardHeader className="pb-2">
                    <CardTitle className="text-sm flex items-center gap-2">
                      <Sparkles className="h-4 w-4 text-amber-500" />
                      Pre-Move Volatility Coils (TTM Squeeze / VCP + Institutional Delivery)
                    </CardTitle>
                  </CardHeader>
                  <CardContent className="flex flex-wrap gap-2">
                    {topSetups.pre_move_coils.map((coil) => (
                      <button
                        key={`coil-${coil.ticker}`}
                        type="button"
                        onClick={() => inspectTicker(coil.ticker)}
                        className="rounded-lg border px-3 py-1.5 text-xs font-mono hover:bg-accent/50 transition-colors flex items-center gap-2"
                      >
                        <b>{coil.ticker}</b>
                        <span className="text-emerald-600 dark:text-emerald-400">10D {coil.prob_up_10d}%</span>
                        {coil.vcp_score != null && <span className="text-muted-foreground">VCP {coil.vcp_score}</span>}
                      </button>
                    ))}
                  </CardContent>
                </Card>
              )}
            </>
          ) : (
            <Card>
              <CardContent className="py-12 text-center text-sm text-muted-foreground">
                {loadingSetups ? "Scanning selected universe..." : "Select a universe or Sector CSV above to scan top setups."}
              </CardContent>
            </Card>
          )}
        </TabsContent>

        {/* TAB 3: SCORECARD & LIVE OUTCOME LEDGER */}
        <TabsContent value="scorecard" className="space-y-4 mt-4">
          {scorecard ? (
            <Card>
              <CardHeader className="pb-3">
                <CardTitle className="flex flex-wrap items-center justify-between gap-2 text-base">
                  <span className="flex items-center gap-2">
                    <Trophy className="h-5 w-5 text-amber-500" />
                    Hybrid LightGBM v2 Purged OOS &amp; Live Outcome Scorecard
                  </span>
                  <div className="flex flex-wrap items-center gap-2 text-xs">
                    {scorecard.model_meta && (
                      <Badge variant="outline" className="font-mono">
                        {scorecard.model_meta.stock_count} Stocks · {scorecard.model_meta.feature_count} Feats · Purge {scorecard.model_meta.purge_gap_bars}d
                      </Badge>
                    )}
                    <Button
                      size="sm"
                      variant="outline"
                      className="h-7 text-xs gap-1"
                      onClick={() => void handleRetrain()}
                      disabled={trainingModel}
                    >
                      <RefreshCw className={`h-3 w-3 ${trainingModel ? "animate-spin" : ""}`} />
                      {trainingModel ? "Retraining v2..." : "Retrain v2 Model"}
                    </Button>
                  </div>
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-4">
                <div className="grid grid-cols-2 md:grid-cols-4 gap-3 text-xs">
                  <div className="rounded-lg border p-3 bg-muted/30">
                    <div className="text-muted-foreground">Purged OOS 10D Top-10%</div>
                    <div className="text-lg font-bold font-mono text-emerald-600 dark:text-emerald-400">
                      {scorecard.model_meta?.oos_metrics?.d10?.top_10_win_rate_pct ?? "—"}%
                    </div>
                    <div className="text-[11px] font-mono text-muted-foreground">
                      Top-5%: {scorecard.model_meta?.oos_metrics?.d10?.top_5_win_rate_pct ?? "—"}% · Spread{" "}
                      {scorecard.model_meta?.oos_metrics?.d10?.long_short_spread_10d_pct != null
                        ? `+${scorecard.model_meta.oos_metrics.d10.long_short_spread_10d_pct}%`
                        : "—"}
                    </div>
                  </div>
                  <div className="rounded-lg border p-3 bg-muted/30">
                    <div className="text-muted-foreground">Purged OOS 10D Bot-10% Dn</div>
                    <div className="text-lg font-bold font-mono text-rose-600 dark:text-rose-400">
                      {scorecard.model_meta?.oos_metrics?.d10?.bottom_10_down_rate_pct ?? "—"}%
                    </div>
                    <div className="text-[11px] font-mono text-muted-foreground">
                      OOS n={scorecard.model_meta?.oos_metrics?.d10?.oos_samples?.toLocaleString() ?? "—"} · AUC{" "}
                      {scorecard.model_meta?.oos_metrics?.d10?.auc ?? "—"}
                    </div>
                  </div>
                  <div className="rounded-lg border p-3 bg-muted/30">
                    <div className="text-muted-foreground">Triple-Barrier Top-10%</div>
                    <div className="text-lg font-bold font-mono">
                      {scorecard.model_meta?.oos_metrics?.tb12?.top_10_win_rate_pct ?? "—"}%
                    </div>
                    <div className="text-[11px] font-mono text-muted-foreground">
                      Exp R:{" "}
                      {scorecard.model_meta?.oos_metrics?.tb12?.top_10_expectancy_r != null
                        ? `${scorecard.model_meta.oos_metrics.tb12.top_10_expectancy_r >= 0 ? "+" : ""}${scorecard.model_meta.oos_metrics.tb12.top_10_expectancy_r}R`
                        : "—"}{" "}
                      (+2 / -1.2 ATR)
                    </div>
                  </div>
                  <div className="rounded-lg border p-3 bg-muted/30">
                    <div className="text-muted-foreground">Live Ledger Auto-Grader</div>
                    <div className="text-lg font-bold font-mono">
                      {scorecard.live_ledger?.hit_rate_10d_pct != null
                        ? `${scorecard.live_ledger.hit_rate_10d_pct}%`
                        : `${scorecard.live_ledger?.total_logged ?? 0} Logged`}
                    </div>
                    <div className="text-[11px] font-mono text-muted-foreground">
                      {scorecard.live_ledger?.graded_10d_count
                        ? `${scorecard.live_ledger.graded_10d_count} graded 10D · TB Avg ${scorecard.live_ledger.tb_avg_r ?? "—"}R`
                        : `${scorecard.live_ledger?.total_logged ?? 0} live forecasts queued for +5/10/20D grading`}
                    </div>
                  </div>
                </div>

                {scorecard.model_meta?.top_features && scorecard.model_meta.top_features.length > 0 && (
                  <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                    <span className="font-semibold text-muted-foreground mr-1">Top Predictive Features:</span>
                    {scorecard.model_meta.top_features.slice(0, 10).map((f) => (
                      <Badge key={f.feature} variant="outline" className="font-mono text-[10px] h-5">
                        {f.feature}: {f.importance_pct}%
                      </Badge>
                    ))}
                  </div>
                )}

                {recentPreds.length > 0 && (
                  <div className="rounded-lg border overflow-hidden">
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Symbol</TableHead>
                          <TableHead>Date</TableHead>
                          <TableHead className="text-right">Price</TableHead>
                          <TableHead>Conviction</TableHead>
                          <TableHead className="text-right">10D UP%</TableHead>
                          <TableHead className="text-right">Actual 10D</TableHead>
                          <TableHead>TB Outcome</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {recentPreds.slice(0, 15).map((p, idx) => (
                          <TableRow
                            key={`${p.ticker}-${p.prediction_date}-${idx}`}
                            className="cursor-pointer hover:bg-muted/40"
                            onClick={() => inspectTicker(p.ticker)}
                          >
                            <TableCell className="font-mono font-semibold">{p.ticker}</TableCell>
                            <TableCell className="font-mono text-xs">{p.prediction_date}</TableCell>
                            <TableCell className="text-right font-mono">₹{p.price_at_pred}</TableCell>
                            <TableCell className="text-xs">{p.conviction_tier || p.forecast_bias}</TableCell>
                            <TableCell className="text-right font-mono">{p.prob_up_10d}%</TableCell>
                            <TableCell className="text-right font-mono">
                              {p.actual_10d_ret_pct != null ? `${p.actual_10d_ret_pct >= 0 ? "+" : ""}${p.actual_10d_ret_pct}%` : "Pending"}
                            </TableCell>
                            <TableCell className="text-xs font-mono">
                              {p.tb_outcome || "Open"}
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </div>
                )}
              </CardContent>
            </Card>
          ) : (
            <Card>
              <CardContent className="py-12 text-center text-sm text-muted-foreground">
                Loading Hybrid LightGBM v2 scorecard...
              </CardContent>
            </Card>
          )}
        </TabsContent>
      </Tabs>
    </div>
  );
}

export default function PredictorPage() {
  return (
    <Suspense fallback={<div className="p-6 text-sm text-muted-foreground">Loading Move Predictor...</div>}>
      <PredictorPageInner />
    </Suspense>
  );
}
