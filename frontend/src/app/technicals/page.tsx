"use client";

import { useEffect, useState } from "react";
import dynamic from "next/dynamic";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import {
  evaluateAquaProProtection,
  getAquaProCouncilWeights,
  getAquaProPortfolioProtection,
  getAquaProSavings,
  getSwingPrediction,
  getSwingScorecard,
  getSwingTopSetups,
  sweepAquaProSavings,
  trainSwingModel,
} from "@/lib/api";
import { toast } from "sonner";
import { ShieldCheck, Cpu, PiggyBank, Activity, Radar, TrendingUp, TrendingDown, Trophy, RefreshCw, Target } from "lucide-react";

const InteractiveStockChart = dynamic(
  () => import("@/components/charts/InteractiveStockChart").then((m) => m.InteractiveStockChart),
  { ssr: false, loading: () => <div className="h-[400px] animate-pulse rounded-md bg-muted" /> },
);

const LAYER_LABELS: Record<string, string> = {
  L1_CIRCUIT_BREAKER: "L1 · Circuit Breaker",
  L1_TRADE_CAP: "L1 · Daily Trade Cap",
  L2_NO_TRADE_ZONE: "L2 · Index No-Trade Zone",
  L3_DEEP_BEAR: "L3 · Deep Bear Caution",
  L3_REVERSAL: "L3 · Bear Reversal Watch",
  L4_SECTOR: "L4 · Sector Divergence Guard",
  L5_REVERSAL: "L5 · Early Reversal Trim",
  L6_TARGET: "L6 · Target Zone Profit-Take",
  L6_PROTECT: "L6 · Profit Protection Trail",
  L6_ACCUMULATE: "L6 · Dip Accumulation",
  L6_HOLD: "L6 · Trend Hold",
  L7_STRONG_BUY: "L7 · Strong Buy Confluence",
  L7_STRONG_SELL: "L7 · Strong Sell Risk",
  L8_DEFAULT: "L8 · Standard Guardrail",
};

function formatLayerLabel(layer?: string): string {
  if (!layer) return "Capital Guard";
  if (LAYER_LABELS[layer]) return LAYER_LABELS[layer];
  return layer
    .replace(/^L(\d+)_/, "L$1 · ")
    .toLowerCase()
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

type TechnicalPayload = {
  symbol: string;
  price: number;
  score: number;
  trend_bias: string;
  reversal_prob: number;
  signals?: { bull_pct?: number };
  rsi?: { value?: number };
  macd?: { signal?: string };
  supertrend?: { signal?: string };
  ichimoku?: { signal?: string };
  psar?: { signal?: string };
  adx?: { value?: number; signal?: string };
  stoch?: { k?: number; signal?: string };
  cci?: { value?: number };
  willr?: { value?: number };
  vwap?: { value?: number };
  bb?: { position?: number };
  obv?: { trend?: string };
  fibonacci?: { golden_ratio?: number };
  sr?: { support?: number; resistance?: number };
  trade_plan?: { sl_2atr?: number; target_1?: number; rr_ratio?: number };
};

type CouncilWeightRow = {
  model_id: string;
  configured?: boolean;
  weight: number;
  win_rate_pct?: number | null;
};

type PortfolioEvaluationItem = {
  position: { symbol: string; category?: string; pnl_pct: number };
  decision: { layer: string; action: string };
};

type EvalResult = {
  technicals: TechnicalPayload;
  position: Record<string, unknown>;
  market: { regime?: string };
  ai_council: { action?: string; confidence?: number } | null;
  decision: { layer?: string; action?: string; confidence?: number; reason?: string };
};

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

export default function TechnicalsGuardPage() {
  const [symbol, setSymbol] = useState("RELIANCE");
  const [avgBuy, setAvgBuy] = useState("");
  const [qty, setQty] = useState("");
  const [useCouncil, setUseCouncil] = useState(false);
  const [loading, setLoading] = useState(false);
  const [trainingModel, setTrainingModel] = useState(false);
  const [result, setResult] = useState<EvalResult | null>(null);
  const [swingPred, setSwingPred] = useState<SwingPredictionPayload | null>(null);
  const [scorecard, setScorecard] = useState<SwingScorecardPayload | null>(null);
  const [topSetups, setTopSetups] = useState<SwingTopSetupsPayload | null>(null);
  const [portfolioEval, setPortfolioEval] = useState<{
    holdings_count?: number;
    evaluations?: PortfolioEvaluationItem[];
  } | null>(null);
  const [councilWeights, setCouncilWeights] = useState<{ weights?: Record<string, CouncilWeightRow> } | null>(null);
  const [savings, setSavings] = useState<{ total_saved_inr?: number } | null>(null);
  const [sweepProfit, setSweepProfit] = useState("");

  async function loadSideData() {
    const [cwRes, svRes, pfRes, scRes, tsRes] = await Promise.allSettled([
      getAquaProCouncilWeights(),
      getAquaProSavings(),
      getAquaProPortfolioProtection(),
      getSwingScorecard(),
      getSwingTopSetups("nifty100_plus_csv", 8),
    ]);
    if (cwRes.status === "fulfilled") {
      setCouncilWeights(cwRes.value as { weights?: Record<string, CouncilWeightRow> });
    }
    if (svRes.status === "fulfilled") {
      setSavings(svRes.value as { total_saved_inr?: number });
    }
    if (pfRes.status === "fulfilled") {
      setPortfolioEval(pfRes.value as { holdings_count?: number; evaluations?: PortfolioEvaluationItem[] });
    }
    if (scRes.status === "fulfilled") {
      setScorecard(scRes.value as SwingScorecardPayload);
    }
    if (tsRes.status === "fulfilled") {
      setTopSetups(tsRes.value as SwingTopSetupsPayload);
    }
  }

  async function handleRetrainModel() {
    setTrainingModel(true);
    try {
      await trainSwingModel();
      toast.success("Hybrid LightGBM v2 retrained on latest 5Y NSE history!");
      const [sc, ts] = await Promise.allSettled([
        getSwingScorecard(),
        getSwingTopSetups("nifty100_plus_csv", 8),
      ]);
      if (sc.status === "fulfilled") setScorecard(sc.value as SwingScorecardPayload);
      if (ts.status === "fulfilled") setTopSetups(ts.value as SwingTopSetupsPayload);
      if (symbol) void handleAnalyze(symbol);
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Retrain failed");
    } finally {
      setTrainingModel(false);
    }
  }

  useEffect(() => {
    void loadSideData();
    const params = typeof window !== "undefined" ? new URLSearchParams(window.location.search) : null;
    const initialSym = (params?.get("symbol") || params?.get("ticker") || "RELIANCE").trim().toUpperCase() || "RELIANCE";
    setSymbol(initialSym);
    void (async () => {
      setLoading(true);
      try {
        const [evalRes, predRes] = await Promise.allSettled([
          evaluateAquaProProtection({
            symbol: initialSym,
            avg_buy: 0,
            quantity: 0,
            use_ai_council: false,
          }),
          getSwingPrediction(initialSym),
        ]);
        if (evalRes.status === "fulfilled") {
          setResult(evalRes.value as EvalResult);
        }
        if (predRes.status === "fulfilled") {
          setSwingPred(predRes.value as SwingPredictionPayload);
        }
      } catch {
        // initial load best effort
      } finally {
        setLoading(false);
      }
    })();
  }, []);

  async function handleAnalyze(overrideSym?: string) {
    const target = (overrideSym || symbol).trim().toUpperCase();
    if (!target) return;
    setLoading(true);
    try {
      const [evalRes, predRes] = await Promise.allSettled([
        evaluateAquaProProtection({
          symbol: target,
          avg_buy: avgBuy ? Number(avgBuy) : 0,
          quantity: qty ? Number(qty) : 0,
          use_ai_council: useCouncil,
        }),
        getSwingPrediction(target),
      ]);
      if (evalRes.status === "fulfilled") {
        setResult(evalRes.value as EvalResult);
      } else {
        throw evalRes.reason;
      }
      if (predRes.status === "fulfilled") {
        setSwingPred(predRes.value as SwingPredictionPayload);
      } else {
        setSwingPred(null);
      }
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to analyze symbol");
    } finally {
      setLoading(false);
    }
  }

  async function handleSweep() {
    const val = Number(sweepProfit);
    if (!val || val <= 0) {
      toast.error("Enter a positive realized profit in ₹");
      return;
    }
    try {
      await sweepAquaProSavings({
        symbol: symbol.trim().toUpperCase() || "PORTFOLIO",
        realized_profit_inr: val,
        notes: "Manual 50/50 savings sweep",
      });
      toast.success("50% swept to savings vault!");
      setSweepProfit("");
      setSavings((await getAquaProSavings()) as { total_saved_inr?: number });
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to record savings sweep");
    }
  }

  const tech = result?.technicals;
  const dec = result?.decision;
  const tp = tech?.trade_plan;
  const chartSymbol = (tech?.symbol || symbol || "RELIANCE").replace(/\.(NS|BO)$/i, "").toUpperCase();

  return (
    <div className="p-4 sm:p-6 space-y-6 max-w-7xl mx-auto">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold flex items-center gap-2">
            <ShieldCheck className="h-6 w-6 text-primary" />
            Technicals & 8-Layer Capital Guard
          </h1>
          <p className="text-sm text-muted-foreground">
            20+ Technical Indicators, reversal detection, ATR targets, AI Council consensus, and 50/50 savings sweep.
          </p>
        </div>
      </div>

      {/* Analyzer Bar */}
      <Card>
        <CardContent className="pt-6">
          <div className="grid grid-cols-1 md:grid-cols-6 gap-3 items-end">
            <div className="md:col-span-2">
              <label className="text-xs text-muted-foreground">NSE Symbol</label>
              <Input
                value={symbol}
                onChange={(e) => setSymbol(e.target.value.toUpperCase())}
                placeholder="RELIANCE, NHPC, TCS..."
              />
            </div>
            <div>
              <label className="text-xs text-muted-foreground">Avg Buy ₹ (optional)</label>
              <Input
                type="number"
                value={avgBuy}
                onChange={(e) => setAvgBuy(e.target.value)}
                placeholder="0.00"
              />
            </div>
            <div>
              <label className="text-xs text-muted-foreground">Quantity (optional)</label>
              <Input
                type="number"
                value={qty}
                onChange={(e) => setQty(e.target.value)}
                placeholder="0"
              />
            </div>
            <label className="flex items-center gap-2 text-sm pb-2 cursor-pointer">
              <input
                type="checkbox"
                checked={useCouncil}
                onChange={(e) => setUseCouncil(e.target.checked)}
              />
              Include AI Council
            </label>
            <Button onClick={() => handleAnalyze()} disabled={loading}>
              {loading ? "Analyzing..." : "Run 20+ Indicators"}
            </Button>
          </div>
        </CardContent>
      </Card>

      {/* 4-Module Cash Equity Move Predictor (always visible at top of results) */}
      {swingPred && (
        <Card className="border-primary/25">
          <CardHeader className="pb-3">
            <CardTitle className="flex flex-wrap items-center justify-between gap-2 text-base">
              <span className="flex items-center gap-2">
                <Radar className="h-5 w-5 text-primary" />
                Cash Swing Move Predictor (5D / 10D / 20D Advance Engine) — {swingPred.ticker}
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
                {swingPred.walk_forward?.cross_sectional_oos_top10_pct != null ? (
                  <Badge variant="secondary" className="font-mono" title="Purged Walk-Forward Cross-Sectional Top-Decile vs Bottom-Decile Accuracy">
                    OOS Top-10%: {swingPred.walk_forward.cross_sectional_oos_top10_pct}% · Bot-10% Dn: {swingPred.walk_forward.cross_sectional_oos_bot10_down_pct ?? "—"}%
                  </Badge>
                ) : (
                  swingPred.walk_forward?.accuracy_10d_pct != null && (
                    <Badge variant="secondary" className="font-mono">
                      Walk-Forward 10D Hit Rate: {swingPred.walk_forward.accuracy_10d_pct}% (n={swingPred.walk_forward.sample_count})
                    </Badge>
                  )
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
                    <div
                      className="h-full bg-emerald-500"
                      style={{ width: `${data.prob_up}%` }}
                    />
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

            {/* Triple-Barrier Execution Setup (+2.0 ATR vs -1.2 ATR within 12D) */}
            {swingPred.triple_barrier && (
              <div className="rounded-lg border border-primary/20 bg-primary/5 p-3 flex flex-wrap items-center justify-between gap-3 text-xs">
                <div className="flex items-center gap-2 font-semibold">
                  <Target className="h-4 w-4 text-primary" />
                  <span>Triple-Barrier Setup (+2.0 ATR before -1.2 ATR · 12 Trading Days)</span>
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

            {/* 4 Edge Module Breakdown */}
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 text-xs">
              {/* 1. NSE Cash Delivery */}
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
                          <span
                            key={pt.date}
                            className="rounded bg-muted px-1.5 py-0.5 text-[10px] font-mono"
                            title={`${pt.date}: Close ₹${pt.close}`}
                          >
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

              {/* 2. RS vs NIFTY 50 & Compression */}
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

              {/* 3. RSI/OBV/CMF Divergences */}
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
                        className={
                          d.direction === "BULLISH"
                            ? "text-emerald-700 dark:text-emerald-300"
                            : "text-rose-700 dark:text-rose-300"
                        }
                      >
                        <b>{d.indicator}:</b> {d.detail}
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="text-muted-foreground">No active RSI/OBV/CMF divergence.</p>
                )}
              </div>

              {/* 4. Daily SMC Structure */}
              <div className="rounded-lg border p-3 space-y-1.5">
                <div className="flex items-center justify-between">
                  <span className="font-semibold">4. Daily SMC Structure</span>
                  <Badge variant="outline" className="text-[10px] px-1.5 py-0">
                    {swingPred.smc_structure.smc_bias || "NEUTRAL"}
                  </Badge>
                </div>
                <div className="font-mono">
                  Structure:{" "}
                  <b>{swingPred.smc_structure.latest_bos_choch || "None"}</b>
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
          </CardContent>
        </Card>
      )}

      {/* Top High-Conviction Setups & Purged OOS / Live Model Scorecard */}
      {(topSetups || scorecard) && (
        <Card className="border-border">
          <CardHeader className="pb-3">
            <CardTitle className="flex flex-wrap items-center justify-between gap-2 text-base">
              <span className="flex items-center gap-2">
                <Trophy className="h-5 w-5 text-amber-500" />
                Top High-Conviction Setups &amp; Hybrid v2 Model Scorecard
              </span>
              <div className="flex flex-wrap items-center gap-2 text-xs">
                {scorecard?.model_meta && (
                  <Badge variant="outline" className="font-mono">
                    {scorecard.model_meta.stock_count} Stocks · {scorecard.model_meta.feature_count} Feats · Purge {scorecard.model_meta.purge_gap_bars}d
                  </Badge>
                )}
                <Button
                  size="sm"
                  variant="outline"
                  className="h-7 text-xs gap-1"
                  onClick={() => void handleRetrainModel()}
                  disabled={trainingModel}
                >
                  <RefreshCw className={`h-3 w-3 ${trainingModel ? "animate-spin" : ""}`} />
                  {trainingModel ? "Retraining v2..." : "Retrain v2 Model"}
                </Button>
              </div>
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-4">
            {/* OOS & Live Ledger KPI Summary */}
            <div className="grid grid-cols-2 md:grid-cols-4 gap-3 text-xs">
              <div className="rounded-lg border p-3 bg-muted/30">
                <div className="text-muted-foreground">Purged OOS 10D Top-10%</div>
                <div className="text-lg font-bold font-mono text-emerald-600 dark:text-emerald-400">
                  {scorecard?.model_meta?.oos_metrics?.d10?.top_10_win_rate_pct ?? "—"}%
                </div>
                <div className="text-[11px] font-mono text-muted-foreground">
                  Top-5%: {scorecard?.model_meta?.oos_metrics?.d10?.top_5_win_rate_pct ?? "—"}% · Spread{" "}
                  {scorecard?.model_meta?.oos_metrics?.d10?.long_short_spread_10d_pct != null
                    ? `+${scorecard.model_meta.oos_metrics.d10.long_short_spread_10d_pct}%`
                    : "—"}
                </div>
              </div>
              <div className="rounded-lg border p-3 bg-muted/30">
                <div className="text-muted-foreground">Purged OOS 10D Bot-10% Dn</div>
                <div className="text-lg font-bold font-mono text-rose-600 dark:text-rose-400">
                  {scorecard?.model_meta?.oos_metrics?.d10?.bottom_10_down_rate_pct ?? "—"}%
                </div>
                <div className="text-[11px] font-mono text-muted-foreground">
                  OOS n={scorecard?.model_meta?.oos_metrics?.d10?.oos_samples?.toLocaleString() ?? "—"} · AUC{" "}
                  {scorecard?.model_meta?.oos_metrics?.d10?.auc ?? "—"}
                </div>
              </div>
              <div className="rounded-lg border p-3 bg-muted/30">
                <div className="text-muted-foreground">Triple-Barrier Top-10%</div>
                <div className="text-lg font-bold font-mono">
                  {scorecard?.model_meta?.oos_metrics?.tb12?.top_10_win_rate_pct ?? "—"}%
                </div>
                <div className="text-[11px] font-mono text-muted-foreground">
                  Exp R: {scorecard?.model_meta?.oos_metrics?.tb12?.top_10_expectancy_r != null
                    ? `${scorecard.model_meta.oos_metrics.tb12.top_10_expectancy_r >= 0 ? "+" : ""}${scorecard.model_meta.oos_metrics.tb12.top_10_expectancy_r}R`
                    : "—"} (+2 / -1.2 ATR)
                </div>
              </div>
              <div className="rounded-lg border p-3 bg-muted/30">
                <div className="text-muted-foreground">Live Ledger Auto-Grader</div>
                <div className="text-lg font-bold font-mono">
                  {scorecard?.live_ledger?.hit_rate_10d_pct != null
                    ? `${scorecard.live_ledger.hit_rate_10d_pct}%`
                    : `${scorecard?.live_ledger?.total_logged ?? 0} Logged`}
                </div>
                <div className="text-[11px] font-mono text-muted-foreground">
                  {scorecard?.live_ledger?.graded_10d_count
                    ? `${scorecard.live_ledger.graded_10d_count} graded 10D · TB Avg ${scorecard.live_ledger.tb_avg_r ?? "—"}R`
                    : `${scorecard?.live_ledger?.total_logged ?? 0} live forecasts queued for +5/10/20D grading`}
                </div>
              </div>
            </div>

            {/* Bullish & Bearish High-Conviction Setup Lists */}
            {topSetups && (
              <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 text-xs">
                <div className="rounded-lg border p-3 space-y-2">
                  <div className="flex items-center justify-between font-semibold text-emerald-700 dark:text-emerald-300">
                    <span>Top Bullish High-Conviction Setups ({topSetups.bullish_setups?.length ?? 0})</span>
                    <span className="font-mono text-[10px] text-muted-foreground">Click ticker to analyze</span>
                  </div>
                  {topSetups.bullish_setups && topSetups.bullish_setups.length > 0 ? (
                    <div className="space-y-1.5">
                      {topSetups.bullish_setups.slice(0, 6).map((st) => (
                        <button
                          key={`bull-${st.ticker}`}
                          type="button"
                          onClick={() => {
                            setSymbol(st.ticker);
                            void handleAnalyze(st.ticker);
                          }}
                          className="w-full text-left flex flex-wrap items-center justify-between gap-2 rounded border px-2.5 py-1.5 hover:bg-emerald-500/10 transition-colors"
                        >
                          <div className="flex items-center gap-1.5">
                            <b className="font-mono">{st.ticker}</b>
                            <Badge variant="outline" className="text-[9px] h-4 px-1 border-emerald-500/40 text-emerald-700 dark:text-emerald-300">
                              {st.conviction_tier || st.forecast_bias}
                            </Badge>
                          </div>
                          <div className="font-mono text-[11px] flex items-center gap-2">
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
                      ))}
                    </div>
                  ) : (
                    <p className="text-muted-foreground">No high-conviction bullish setups in current chop regime.</p>
                  )}
                </div>

                <div className="rounded-lg border p-3 space-y-2">
                  <div className="flex items-center justify-between font-semibold text-rose-700 dark:text-rose-300">
                    <span>Top Bearish / Distribution Warnings ({topSetups.bearish_setups?.length ?? 0})</span>
                    <span className="font-mono text-[10px] text-muted-foreground">Click ticker to inspect</span>
                  </div>
                  {topSetups.bearish_setups && topSetups.bearish_setups.length > 0 ? (
                    <div className="space-y-1.5">
                      {topSetups.bearish_setups.slice(0, 6).map((st) => (
                        <button
                          key={`bear-${st.ticker}`}
                          type="button"
                          onClick={() => {
                            setSymbol(st.ticker);
                            void handleAnalyze(st.ticker);
                          }}
                          className="w-full text-left flex flex-wrap items-center justify-between gap-2 rounded border px-2.5 py-1.5 hover:bg-rose-500/10 transition-colors"
                        >
                          <div className="flex items-center gap-1.5">
                            <b className="font-mono">{st.ticker}</b>
                            <Badge variant="outline" className="text-[9px] h-4 px-1 border-rose-500/40 text-rose-700 dark:text-rose-300">
                              {st.conviction_tier || st.forecast_bias}
                            </Badge>
                          </div>
                          <div className="font-mono text-[11px] flex items-center gap-2">
                            <span className="text-rose-600 dark:text-rose-400 font-semibold">
                              10D DN {(100 - st.prob_up_10d).toFixed(1)}%
                            </span>
                            {st.hmm_state && <span className="text-muted-foreground">{st.hmm_state}</span>}
                          </div>
                        </button>
                      ))}
                    </div>
                  ) : (
                    <p className="text-muted-foreground">No strong bearish warnings across cached universe.</p>
                  )}
                </div>
              </div>
            )}

            {/* Top Feature Importances */}
            {scorecard?.model_meta?.top_features && scorecard.model_meta.top_features.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                <span className="font-semibold text-muted-foreground mr-1">Top Predictive Features:</span>
                {scorecard.model_meta.top_features.slice(0, 8).map((f) => (
                  <Badge key={f.feature} variant="outline" className="font-mono text-[10px] h-5">
                    {f.feature}: {f.importance_pct}%
                  </Badge>
                ))}
              </div>
            )}
          </CardContent>
        </Card>
      )}

      {tech && dec && (
        <>
          <InteractiveStockChart
            symbol={chartSymbol}
            height={420}
            supportResistance={tech?.sr ? { support: tech.sr.support, resistance: tech.sr.resistance } : undefined}
          />
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
          {/* Verdict Card */}
          <Card className="lg:col-span-2">
            <CardHeader>
              <CardTitle className="flex items-center justify-between">
                <span>
                  {tech.symbol} — ₹{tech.price}
                </span>
                <div className="flex items-center gap-2">
                  <Badge variant="outline" title={dec.layer}>{formatLayerLabel(dec.layer)}</Badge>
                  <Badge className="text-base px-3 py-1">
                    {dec.action} ({dec.confidence}%)
                  </Badge>
                </div>
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-4">
              <p className="text-sm">{dec.reason}</p>
              <div className="grid grid-cols-2 md:grid-cols-4 gap-3 text-sm">
                <div className="p-3 rounded-lg bg-muted/50">
                  <div className="text-xs text-muted-foreground">Composite Score</div>
                  <div className="text-lg font-bold">{tech.score} / 100</div>
                  <div className="text-xs text-muted-foreground">{tech.signals?.bull_pct}% bullish</div>
                </div>
                <div className="p-3 rounded-lg bg-muted/50">
                  <div className="text-xs text-muted-foreground">Trend & Regime</div>
                  <div className="text-lg font-bold">{tech.trend_bias}</div>
                  <div className="text-xs text-muted-foreground">Market: {result.market?.regime}</div>
                </div>
                <div className="p-3 rounded-lg bg-muted/50">
                  <div className="text-xs text-muted-foreground">Reversal Odds</div>
                  <div className="text-lg font-bold">{tech.reversal_prob}%</div>
                  <div className="text-xs text-muted-foreground">RSI: {tech.rsi?.value}</div>
                </div>
                <div className="p-3 rounded-lg bg-muted/50">
                  <div className="text-xs text-muted-foreground">ATR Trade Plan</div>
                  <div className="text-sm font-semibold">SL ₹{tp?.sl_2atr} | T1 ₹{tp?.target_1}</div>
                  <div className="text-xs text-muted-foreground">R:R 1:{tp?.rr_ratio}</div>
                </div>
              </div>

              {/* Indicator Matrix */}
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs">
                <div className="p-2 border rounded">MACD: <b>{tech.macd?.signal}</b></div>
                <div className="p-2 border rounded">Supertrend: <b>{tech.supertrend?.signal}</b></div>
                <div className="p-2 border rounded">Ichimoku: <b>{tech.ichimoku?.signal}</b></div>
                <div className="p-2 border rounded">Parabolic SAR: <b>{tech.psar?.signal}</b></div>
                <div className="p-2 border rounded">ADX: <b>{tech.adx?.value} ({tech.adx?.signal})</b></div>
                <div className="p-2 border rounded">Stochastic: <b>{tech.stoch?.k} ({tech.stoch?.signal})</b></div>
                <div className="p-2 border rounded">CCI / %R: <b>{tech.cci?.value} / {tech.willr?.value}</b></div>
                <div className="p-2 border rounded">VWAP: <b>₹{tech.vwap?.value}</b></div>
                <div className="p-2 border rounded">BB Pos: <b>{tech.bb?.position}%</b></div>
                <div className="p-2 border rounded">OBV: <b>{tech.obv?.trend}</b></div>
                <div className="p-2 border rounded">Fib 61.8%: <b>₹{tech.fibonacci?.golden_ratio}</b></div>
                <div className="p-2 border rounded">S / R: <b>₹{tech.sr?.support} / ₹{tech.sr?.resistance}</b></div>
              </div>
            </CardContent>
          </Card>

          {/* AI Council & 50/50 Savings */}
          <div className="space-y-4">
            <Card>
              <CardHeader>
                <CardTitle className="text-base flex items-center gap-2">
                  <Cpu className="h-4 w-4 text-purple-500" />
                  Self-Learning AI Council
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-2 text-xs">
                {result.ai_council && (
                  <div className="p-2 rounded bg-muted mb-2">
                    Consensus: <b>{result.ai_council.action}</b> ({result.ai_council.confidence}%)
                  </div>
                )}
                {councilWeights?.weights ? (
                  Object.values(councilWeights.weights).map((w: CouncilWeightRow) => (
                    <div key={w.model_id} className="flex justify-between items-center border-b pb-1">
                      <span>
                        {w.model_id} {w.configured ? "✓" : "(key unset)"}
                      </span>
                      <span className="font-mono">
                        w={w.weight.toFixed(2)} | WR={w.win_rate_pct ?? "—"}%
                      </span>
                    </div>
                  ))
                ) : (
                  <p className="text-muted-foreground">
                    Enable &quot;Include AI Council&quot; above to view multi-model weights and consensus.
                  </p>
                )}
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle className="text-base flex items-center gap-2">
                  <PiggyBank className="h-4 w-4 text-emerald-500" />
                  50/50 Profit-to-Savings Vault
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-3 text-sm">
                <div className="flex justify-between">
                  <span className="text-muted-foreground">Total Protected Savings:</span>
                  <span className="font-bold text-emerald-500">
                    ₹{(savings?.total_saved_inr ?? 0).toLocaleString("en-IN")}
                  </span>
                </div>
                <div className="flex gap-2">
                  <Input
                    type="number"
                    placeholder="Realized profit ₹"
                    value={sweepProfit}
                    onChange={(e) => setSweepProfit(e.target.value)}
                  />
                  <Button variant="secondary" onClick={handleSweep}>
                    Sweep 50%
                  </Button>
                </div>
              </CardContent>
            </Card>
          </div>
        </div>
        </>
      )}

      {/* Portfolio Shield */}
      {portfolioEval && (
        <Card>
          <CardHeader>
            <CardTitle className="text-base flex items-center gap-2">
              <Activity className="h-4 w-4 text-cyan-500" />
              Portfolio 8-Layer Guard ({portfolioEval.holdings_count} active holdings)
            </CardTitle>
          </CardHeader>
          <CardContent>
            {portfolioEval.evaluations?.length === 0 ? (
              <p className="text-sm text-muted-foreground">
                No saved positions yet. Add manual positions or sync DhanHQ v2 holdings in Equity Portfolio Analysis.
              </p>
            ) : (
              <div className="space-y-2 text-sm">
                {portfolioEval.evaluations?.map((item: PortfolioEvaluationItem) => (
                  <div
                    key={item.position.symbol}
                    className="flex flex-wrap justify-between items-center gap-2 p-2 rounded border"
                  >
                    <div>
                      <b>{item.position.symbol}</b> ({item.position.category}) —{" "}
                      <span className={item.position.pnl_pct >= 0 ? "text-emerald-500 font-mono" : "text-rose-500 font-mono"}>
                        {item.position.pnl_pct >= 0 ? "+" : ""}
                        {item.position.pnl_pct}%
                      </span>
                    </div>
                    <div className="flex items-center gap-2">
                      <Badge variant="outline" title={item.decision.layer}>{formatLayerLabel(item.decision.layer)}</Badge>
                      <Badge>{item.decision.action}</Badge>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </CardContent>
        </Card>
      )}
    </div>
  );
}
