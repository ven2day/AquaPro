"use client";

import { useEffect, useRef, useState } from "react";
import dynamic from "next/dynamic";
import { getRecommendations, openPaperTrade, stagePaperOrder } from "@/lib/api";
import { Card, CardContent } from "@/components/ui/card";
import { Button, buttonVariants } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { HelpSection } from "@/components/HelpSection";
import { Loader2, TrendingUp, TrendingDown, Sparkles, ChevronDown, ChevronUp, Target, Search, FlaskConical, RefreshCw, Clock, AlertTriangle, CandlestickChart, type LucideIcon } from "lucide-react";
import Link from "next/link";
import { toast } from "sonner";
import { NextStep } from "@/components/NextStep";
import { DataFreshnessBanner } from "@/components/dashboard/DataFreshnessBanner";
import { UniversePicker } from "@/components/UniversePicker";

const StockChartDialog = dynamic(
  () => import("@/components/charts/StockChartDialog").then((m) => m.StockChartDialog),
  { ssr: false, loading: () => <div className="h-[400px] animate-pulse rounded-md bg-muted" /> },
);
import { statusColors, splitStatusColor, confidenceBadge, directionBg } from "@/lib/status-colors";
import { errorMessage, formatISTTime } from "@/lib/utils";
import {
  useRecommendationWorkflowStore,
  type RecommendationItem as Recommendation,
  type RecommendationsPayload as RecommendationsResponse,
} from "@/lib/store";

const recommendationsHelp = [
  {
    question: "What is this?",
    answer: "This is the CONSOLIDATED RECOMMENDATION ENGINE. Instead of you checking each scanner/strategy separately, this runs ALL signals for EVERY stock and combines them:\n\n  \u2022 Gap Up/Down detection\n  \u2022 Volume spike analysis\n  \u2022 Breakout detection\n  \u2022 Support/Resistance proximity\n  \u2022 RSI overbought/oversold\n  \u2022 Cyclical/seasonal patterns\n  \u2022 Trend (50/200 SMA alignment)\n\nEach signal has a weight based on historical win rate. Stocks are then ranked and classified: Strong Buy, Buy, Sell, Strong Sell.",
  },
  {
    question: "How does the scoring work?",
    answer: "Each signal adds or subtracts points:\n\nBullish signals (add points):\n  \u2022 Volume-confirmed breakout: +3.0 (historically best signal)\n  \u2022 Volume spike bullish: +2.0\n  \u2022 Near major support: +2.0\n  \u2022 Gap filled (reversal): +1.5\n  \u2022 RSI oversold: +1.5\n  \u2022 Cyclical bullish month: +1.5\n  \u2022 Strong uptrend: +1.0\n\nBearish signals (subtract points):\n  \u2022 Breakdown below support: -2.5\n  \u2022 Volume spike bearish: -2.0\n  \u2022 Near major resistance: -1.5\n  \u2022 Cyclical bearish month: -1.5\n  \u2022 RSI overbought: -1.0\n  \u2022 Strong downtrend: -1.0\n\nRatings:\n  \u2022 Score >=4: STRONG BUY (4+ aligned bullish signals)\n  \u2022 Score 2-4: BUY\n  \u2022 Score -2 to -4: SELL\n  \u2022 Score <=-4: STRONG SELL\n  \u2022 Otherwise: NEUTRAL (filtered out)",
  },
  {
    question: "How to use the recommendations?",
    answer: "Simple workflow:\n\n1. Run the recommender (takes ~30 sec for NIFTY 100)\n2. Focus on STRONG BUY / STRONG SELL first (highest confidence)\n3. Click \"View Signals\" on interesting ones to see WHY it's recommended\n4. Click \"Analyze\" to run Gemini AI analysis (~₹12-20 or Free Tier) on top 2-3 candidates\n5. Only take trades where AI agrees with the recommendation\n\nThe key benefit: you go from scanning 100 stocks manually to a ranked list of ~5-20 high-conviction trade ideas in 30 seconds.",
  },
  {
    question: "What does \"Confidence\" mean?",
    answer: "Confidence = number of aligned signals pointing the same direction:\n\n  \u2022 HIGH: 4+ signals aligned (very strong conviction, rare)\n  \u2022 MEDIUM: 2-3 signals aligned (good setups)\n  \u2022 LOW: 1 signal (only 1 indicator flashing, weak)\n\nAlways prefer HIGH confidence signals. A stock with Score +3 and 4 signals is better than Score +4 with only 1 signal.",
  },
  {
    question: "What is the % estimated success?",
    answer: "A rough probability estimate based on:\n  \u2022 Baseline: 50% (random chance)\n  \u2022 +4% per point of absolute score (up to +30%)\n  \u2022 +2% per aligned signal (up to +15%)\n  \u2022 Max: 85% (never 100% certain)\n\nInterpretation:\n  \u2022 >=70% = high probability setup (rare, take it)\n  \u2022 60-70% = good probability (worth considering)\n  \u2022 50-60% = barely better than coin flip\n\nThis is an estimate based on signal strength, NOT guaranteed. Actual win rates depend on market conditions. Always use Performance page to validate actual historical win rates.",
  },
  {
    question: "What does \"AI Analyze\" button do?",
    answer: "Clicking \"AI Analyze\" takes you to the full AI analysis pipeline:\n\n  \u2022 10 AI agents analyze the stock (market, social, news, fundamentals, bull/bear debate, trader, risk debate, portfolio manager)\n  \u2022 Reads actual news articles, checks P&L/balance sheet\n  \u2022 Returns specific entry price, stop-loss, target, position size, time horizon\n  \u2022 Takes 1-2 minutes per stock\n  \u2022 Costs ~₹12-20 per analysis (Google Gemini Flash+Pro, or ₹0 on AI Studio Free Tier)\n\nThis is MUCH deeper than the recommendation engine. Use it for your TOP 2-3 picks, not every recommendation.\n\nThink of it as:\n  \u2022 Recommendations = Quick filter (FREE, 30 sec for 100 stocks)\n  \u2022 AI Analyze = Expert opinion (Google Gemini deep analysis of ONE stock)",
  },
  {
    question: "How often should I run this?",
    answer: "Best practice:\n  \u2022 Once per day, 30 min after market open (9:45 AM) \u2014 captures gaps and opening moves\n  \u2022 Once more at 2 PM \u2014 for intraday or next-day swing trade ideas\n\nThe data is real-time from yfinance, so signals change as prices move. A stock that was \"Buy\" at 10 AM might be \"Neutral\" by 2 PM if the price ran up too much.\n\nIt's completely FREE to run \u2014 no API cost. So run it as often as you like.",
  },
];

const ratingStyles: Record<string, { color: string; bg: string; border: string; icon: LucideIcon }> = {
  "STRONG BUY": { color: "text-green-700 dark:text-green-300", bg: "bg-green-100 dark:bg-green-950/40", border: "border-green-300 dark:border-green-800", icon: TrendingUp },
  "BUY": { ...splitStatusColor(statusColors.bullish), color: "text-green-600 dark:text-green-300", icon: TrendingUp },
  "SELL": { ...splitStatusColor(statusColors.bearish), color: "text-red-600 dark:text-red-300", icon: TrendingDown },
  "STRONG SELL": { color: "text-red-700 dark:text-red-300", bg: "bg-red-100 dark:bg-red-950/40", border: "border-red-300 dark:border-red-800", icon: TrendingDown },
};

const confidenceStyles: Record<string, string> = {
  HIGH: "bg-blue-100 text-blue-800 border-blue-300 dark:bg-blue-950/40 dark:text-blue-300 dark:border-blue-800",
  MEDIUM: statusColors.caution,
  LOW: statusColors.neutral,
};

function RecommendationCard({
  rec,
  onInspectChart,
}: {
  rec: Recommendation;
  onInspectChart: (rec: Recommendation) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const style = ratingStyles[rec.direction] || ratingStyles.BUY;
  const Icon = style.icon;
  const cardInterval = (rec.interval === "2h" || rec.interval === "4h" ? rec.interval : "1d") as "1d" | "2h" | "4h";

  return (
    <Card className={`py-0 ${style.border}`}>
      <CardContent className="px-3.5 py-2.5">
        <div className="flex items-start justify-between">
          <div className="flex items-start gap-3">
            <div className={`p-2 rounded-lg ${style.bg}`}>
              <Icon className={`h-5 w-5 ${style.color}`} />
            </div>
            <div className="flex-1">
              <div className="flex items-center gap-2 flex-wrap">
                <h3 className="font-semibold text-lg">{rec.ticker}</h3>
                <span className={`text-sm ${rec.change_pct >= 0 ? "text-green-600" : "text-red-600"}`}>
                  ₹{rec.price} ({rec.change_pct >= 0 ? "+" : ""}{rec.change_pct}%)
                </span>
                <Badge className={`${style.bg} ${style.color} border`}>{rec.direction}</Badge>
                <Badge variant="outline" className={confidenceStyles[rec.confidence]}>
                  {rec.confidence} confidence
                </Badge>
                {rec.success_probability && (
                  <Badge variant="outline" className={confidenceBadge(rec.success_probability)}>
                    {rec.success_probability}% estimated success
                  </Badge>
                )}
                <Badge variant="outline" className="text-xs">
                  Score: {rec.score >= 0 ? "+" : ""}{rec.score}
                </Badge>
                {rec.interval && (
                  <Badge variant="outline" className="text-[11px] font-mono uppercase border-primary/40 text-primary">
                    {rec.interval}
                  </Badge>
                )}
                {rec.bar_status && rec.interval && rec.interval !== "1d" && (
                  <Badge
                    variant="outline"
                    className={`text-[10px] font-mono ${
                      rec.bar_status === "FORMING"
                        ? "border-amber-500/60 bg-amber-500/10 text-amber-600 dark:text-amber-400"
                        : "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-400"
                    }`}
                    title={
                      rec.bar_status === "FORMING"
                        ? "Live in-progress candle — signal can update until the candle closes"
                        : "Confirmed closed candle"
                    }
                  >
                    {rec.bar_status}
                  </Badge>
                )}
                {rec.horizon && (
                  <Badge variant="outline" className="text-[11px] border-primary/40 text-primary">
                    {rec.horizon === "BOTH" ? "Short & Long Term" : rec.horizon === "LONG_TERM" ? "Long-Term" : "Short-Term"}
                  </Badge>
                )}
              </div>
              <p className="text-xs text-muted-foreground mt-1">
                {rec.bullish_signal_count > 0 && <span className="text-green-600">{rec.bullish_signal_count} bullish signals</span>}
                {rec.bullish_signal_count > 0 && rec.bearish_signal_count > 0 && <span> / </span>}
                {rec.bearish_signal_count > 0 && <span className="text-red-600">{rec.bearish_signal_count} bearish signals</span>}
                {rec.rsi !== null && <span> / RSI: {rec.rsi}</span>}
                {rec.setup_type && <span> / {rec.setup_type}</span>}
                {(rec.latest_bar_date || rec.data_fetched_at) && (
                  <span className="ml-1.5 text-[11px] text-muted-foreground tabular-nums">
                    · Bar {rec.latest_bar_date || "—"}
                    {rec.data_fetched_at ? ` · Pulled ${formatISTTime(rec.data_fetched_at)}` : ""}
                    {rec.data_source ? ` (${rec.data_source})` : ""}
                  </span>
                )}
              </p>
              {rec.trade_plan && (
                <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] font-mono bg-muted/40 border border-border/60 rounded-md px-2.5 py-1">
                  <span className="text-foreground">
                    Entry Zone:{" "}
                    <strong>
                      {rec.trade_plan.entry_zone_low != null && rec.trade_plan.entry_zone_high != null
                        ? `₹${rec.trade_plan.entry_zone_low}–₹${rec.trade_plan.entry_zone_high}`
                        : `₹${rec.trade_plan.entry_limit}`}
                    </strong>
                  </span>
                  <span className="text-rose-600 dark:text-rose-400">
                    SL: <strong>₹{rec.trade_plan.stop_loss}</strong>
                  </span>
                  <span className="text-emerald-600 dark:text-emerald-400">
                    T1 (1.5R): <strong>₹{rec.trade_plan.target_1}</strong>
                  </span>
                  {rec.trade_plan.target_2 != null && (
                    <span className="text-emerald-700 dark:text-emerald-300">
                      T2 ({rec.trade_plan.rr_ratio}R): <strong>₹{rec.trade_plan.target_2}</strong>
                    </span>
                  )}
                  <span className="text-muted-foreground">
                    ATR ₹{rec.trade_plan.atr_14}
                  </span>
                </div>
              )}
            </div>
          </div>
          <div className="flex gap-1.5 flex-wrap justify-end">
            <Button variant="outline" size="sm" onClick={() => onInspectChart(rec)} title="Inspect 2H / 4H / 1D candles">
              <CandlestickChart className="h-3.5 w-3.5 mr-1" />
              Bars
            </Button>
            <Button variant="ghost" size="sm" onClick={() => setExpanded(!expanded)}>
              {expanded ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
              Signals
            </Button>
            <Button
              size="sm"
              variant="ghost"
              title={`Open ${cardInterval.toUpperCase()} paper trade to track +1/+3/+5/+10/+15/+30 trading days`}
              onClick={async () => {
                try {
                  const tp = rec.trade_plan;
                  const planNote = tp
                    ? `[${cardInterval.toUpperCase()} ${rec.bar_status || "CLOSED"}] Entry ₹${tp.entry_limit} · SL ₹${tp.stop_loss} · T1 ₹${tp.target_1}${tp.target_2 != null ? ` · T2 ₹${tp.target_2}` : ""}`
                    : undefined;
                  await openPaperTrade({
                    ticker: rec.ticker,
                    source: "recommendation",
                    strategy: `Recommendation Engine (${cardInterval.toUpperCase()})`,
                    signal: rec.direction,
                    timeframe: cardInterval,
                    score: rec.score,
                    confidence: rec.confidence,
                    success_probability: rec.success_probability,
                    triggered_signals: rec.signals,
                    stop_loss: tp?.stop_loss,
                    target_1: tp?.target_1,
                    target_2: tp?.target_2,
                    notes: planNote,
                  });
                  toast.success(`${rec.ticker} (${cardInterval.toUpperCase()}) tracked at ₹${rec.price}`, {
                    description: "Paper trade opened. Track +1/+3/+5/+10/+15/+30 trading days on Simulation.",
                    duration: 6000,
                    action: {
                      label: "View Simulation",
                      onClick: () => { window.location.href = "/simulation"; },
                    },
                  });
                } catch (e) {
                  toast.error(errorMessage(e, "Failed to track"));
                }
              }}
            >
              <FlaskConical className="h-3 w-3 mr-1" /> Track ({cardInterval.toUpperCase()})
            </Button>
            {rec.direction.includes("BUY") && (
              <Button
                size="sm"
                variant="outline"
                title="Queue virtual paper buy limit order for tomorrow 09:15 AM IST"
                onClick={async () => {
                  try {
                    const tp = rec.trade_plan;
                    await stagePaperOrder({
                      ticker: rec.ticker,
                      horizon: rec.horizon === "LONG_TERM" ? "LONG_TERM" : "SHORT_TERM",
                      order_type: "LIMIT",
                      limit_price: tp?.entry_limit ?? rec.price,
                      quantity: 10,
                      stop_loss: tp?.stop_loss,
                      target_price: tp?.target_1,
                      source: "recommendation",
                      notes: `${cardInterval.toUpperCase()} ${rec.setup_type || rec.direction}${tp?.target_2 ? ` | T2 ₹${tp.target_2}` : ""}`,
                    });
                    toast.success(`Staged ${rec.ticker} buy limit @ ₹${tp?.entry_limit ?? rec.price} for tomorrow (paper)`);
                  } catch (e) {
                    toast.error(errorMessage(e, "Failed to stage order"));
                  }
                }}
              >
                Stage Buy
              </Button>
            )}
            <Link
              href={`/analysis?ticker=${rec.ticker}`}
              title="Run full Gemini AI analysis (~₹0-20, takes 1-2 min)"
              className={buttonVariants({ variant: "outline", size: "sm" })}
            >
              <Target className="h-3 w-3 mr-1" /> AI Analyze
            </Link>
          </div>
        </div>

        {expanded && (
          <div className="mt-4 pt-4 border-t space-y-2">
            <p className="text-xs font-medium text-muted-foreground mb-2">WHY THIS RECOMMENDATION:</p>
            {rec.signals.map((s, i: number) => {
              const dirColor = directionBg(s.direction);
              return (
                <div key={i} className={`flex items-center justify-between p-2 rounded text-sm ${dirColor}`}>
                  <div className="flex items-center gap-2">
                    <Badge variant="outline" className="text-xs">{s.direction}</Badge>
                    <span>{s.type}</span>
                    <span className="text-muted-foreground">({s.value})</span>
                  </div>
                  <span className="text-xs font-mono">
                    {s.weight >= 0 ? "+" : ""}{s.weight} pts
                  </span>
                </div>
              );
            })}
            <div className="flex items-center justify-between pt-2 border-t">
              <span className="text-xs text-muted-foreground">60-bar range:</span>
              <span className="text-xs">
                Support: <span className="text-green-600">₹{rec.near_support}</span> • Resistance: <span className="text-red-600">₹{rec.near_resistance}</span>
              </span>
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

type LoadedFilterSnapshot = {
  universe: string;
  interval: "1d" | "2h" | "4h";
  minSignals: number;
  includeForming: boolean;
};

export default function RecommendationsPage() {
  const workflow = useRecommendationWorkflowStore();
  const [loading, setLoading] = useState(false);
  const [elapsedSeconds, setElapsedSeconds] = useState(0);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [chartRec, setChartRec] = useState<Recommendation | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const universe = workflow.universe;
  const minSignals = workflow.minSignals;
  const interval = workflow.interval;
  const includeForming = workflow.includeForming;
  const data = workflow.data;

  const [loadedFilter, setLoadedFilter] = useState<LoadedFilterSnapshot | null>(() =>
    data
      ? {
          universe,
          interval: (data.interval as "1d" | "2h" | "4h") || interval,
          minSignals,
          includeForming: data.include_forming ?? includeForming,
        }
      : null,
  );

  useEffect(() => {
    if (!loading) return;
    const id = setInterval(() => {
      setElapsedSeconds((s) => s + 1);
    }, 1000);
    return () => clearInterval(id);
  }, [loading]);

  useEffect(() => {
    return () => {
      abortRef.current?.abort();
    };
  }, []);

  const handleRun = async (forceRefresh = false) => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    const runSnapshot: LoadedFilterSnapshot = {
      universe,
      interval,
      minSignals,
      includeForming,
    };

    setErrorMsg(null);
    setElapsedSeconds(0);
    setLoading(true);
    try {
      const result = (await getRecommendations(
        runSnapshot.universe,
        runSnapshot.minSignals,
        forceRefresh,
        runSnapshot.interval,
        runSnapshot.includeForming,
        controller.signal,
      )) as RecommendationsResponse;
      workflow.setRecommendations(result, {
        ...runSnapshot,
        source: "recommendations",
      });
      setLoadedFilter(runSnapshot);
      if (forceRefresh && result.data_freshness) {
        toast.success(
          `Fresh ${runSnapshot.interval.toUpperCase()} scan complete (${result.data_freshness.analyzed_ok}/${result.data_freshness.total_symbols} symbols)`,
          { description: `Refreshed at ${result.data_freshness.refreshed_at_ist}` },
        );
      }
    } catch (e) {
      if ((e as { name?: string })?.name === "AbortError") {
        return;
      }
      const msg = errorMessage(e, "Failed to get recommendations");
      setErrorMsg(msg);
      toast.error(msg);
    } finally {
      if (abortRef.current === controller) {
        setLoading(false);
      }
    }
  };

  const filtersDirty = Boolean(
    data &&
      loadedFilter &&
      (loadedFilter.universe !== universe ||
        loadedFilter.interval !== interval ||
        loadedFilter.minSignals !== minSignals ||
        (interval !== "1d" && loadedFilter.includeForming !== includeForming)),
  );

  const totalRecs = data
    ? data.strong_buys.length + data.buys.length + data.sells.length + data.strong_sells.length
    : 0;
  const topPick = workflow.picks[0];

  return (
    <div className="p-3 sm:p-4 space-y-3">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <div className="flex flex-wrap items-baseline gap-2">
          <h1 className="text-lg sm:text-xl font-bold flex items-center gap-2">
            <Sparkles className="h-5 w-5 text-yellow-500" /> Recommendations
          </h1>
          <span className="text-xs text-muted-foreground">
            · AI-free unified signal engine (FREE · 2H / 4H intraday &amp; Daily 1D)
          </span>
        </div>
      </div>

      {/* Config */}
      <Card className="py-0">
        <CardContent className="px-3.5 py-2.5">
          <div className="flex gap-3 items-end flex-wrap">
            <div>
              <label className="text-xs text-muted-foreground mb-1 block">Universe</label>
              <UniversePicker
                variant="buttons"
                value={universe}
                onChange={(slug) => workflow.setUniverse(slug)}
                disabled={loading}
              />
            </div>
            <div>
              <label className="text-xs text-muted-foreground mb-1 block">Candle Timeframe</label>
              <div className="flex gap-1">
                {([
                  { value: "2h", label: "2H Candles" },
                  { value: "4h", label: "4H Candles" },
                  { value: "1d", label: "Daily 1D" },
                ] as const).map((tf) => (
                  <Button
                    key={tf.value}
                    type="button"
                    variant={interval === tf.value ? "default" : "outline"}
                    size="sm"
                    onClick={() => workflow.setInterval(tf.value)}
                    disabled={loading}
                  >
                    {tf.label}
                  </Button>
                ))}
              </div>
            </div>
            {interval !== "1d" && (
              <div>
                <label className="text-xs text-muted-foreground mb-1 block">Live Bar Mode</label>
                <Button
                  type="button"
                  variant={includeForming ? "secondary" : "outline"}
                  size="sm"
                  onClick={() => workflow.setIncludeForming(!includeForming)}
                  disabled={loading}
                  title="Include the currently forming intraday candle for early decision making before bar close"
                >
                  {includeForming ? "Include Forming Bar (Early)" : "Closed Bars Only"}
                </Button>
              </div>
            )}
            <div>
              <label className="text-xs text-muted-foreground mb-1 block">Min Signals</label>
              <div className="flex gap-1">
                {[1, 2, 3].map((n) => (
                  <Button
                    key={n}
                    variant={minSignals === n ? "default" : "outline"}
                    size="sm"
                    onClick={() => workflow.setMinSignals(n)}
                    disabled={loading}
                  >
                    {n}+
                  </Button>
                ))}
              </div>
            </div>
            <Button onClick={() => void handleRun(false)} disabled={loading}>
              {loading ? (
                <><Loader2 className="h-4 w-4 animate-spin mr-2" />Analyzing...</>
              ) : (
                <><Sparkles className="h-4 w-4 mr-2" />Get Recommendations</>
              )}
            </Button>
            <Button
              type="button"
              variant="outline"
              onClick={() => void handleRun(true)}
              disabled={loading}
              title="Bypass cache and pull fresh prices for ALL universe symbols"
            >
              <RefreshCw className={`h-4 w-4 mr-2 ${loading ? "animate-spin" : ""}`} />
              Force Fresh Data (All Symbols)
            </Button>
          </div>
          {loading && (
            <p className="text-xs text-muted-foreground mt-3 tabular-nums">
              Analyzing {universe.toUpperCase()} stocks on {interval.toUpperCase()} candles ({elapsedSeconds}s elapsed) — pulling OHLCV prices, computing signals &amp; entry/SL/target plans... (~20-60 seconds)
            </p>
          )}
        </CardContent>
      </Card>

      {errorMsg && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-destructive/40 bg-destructive/10 px-3.5 py-2 text-xs text-destructive">
          <span className="inline-flex items-center gap-1.5">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
            {errorMsg}
          </span>
          <Button type="button" size="sm" variant="outline" className="h-7 text-xs" onClick={() => void handleRun(false)}>
            Retry
          </Button>
        </div>
      )}

      <DataFreshnessBanner universeOverride={universe} showUniversePicker={false} />

      {data?.data_freshness && (
        <div
          className={`flex flex-wrap items-center justify-between gap-2 rounded-xl border px-3.5 py-2 text-xs tabular-nums ${
            (data.data_freshness.failed_count || 0) > 0 || (data.data_freshness.stale_count || 0) > 0
              ? "border-amber-500/40 bg-amber-500/5"
              : "border-border bg-card"
          }`}
        >
          <div className="flex flex-wrap items-center gap-3">
            <span className="inline-flex items-center gap-1 font-medium">
              <Clock className="h-3.5 w-3.5 text-primary" />
              Scan Refreshed: {data.data_freshness.refreshed_at_ist}
              {data.interval && (
                <Badge variant="outline" className="ml-1 text-[10px] font-mono uppercase">
                  {data.interval} {data.interval !== "1d" ? (data.include_forming ? "· Forming+Closed" : "· Closed") : ""}
                </Badge>
              )}
            </span>
            <span className="text-muted-foreground">
              Bars: {data.data_freshness.oldest_bar_date || "—"} – {data.data_freshness.newest_bar_date || "—"} (Expected ≥ {data.data_freshness.expected_trading_date})
            </span>
            <span className="text-muted-foreground">
              {data.data_freshness.analyzed_ok}/{data.data_freshness.total_symbols} OK · Live pulls: {data.data_freshness.live_fetches ?? 0} · Cache hits: {data.data_freshness.cache_hits ?? 0}
            </span>
          </div>
          {((data.data_freshness.failed_count || 0) > 0 || (data.data_freshness.stale_count || 0) > 0) && (
            <span className="inline-flex items-center gap-1 text-amber-600 dark:text-amber-400 font-medium">
              <AlertTriangle className="h-3.5 w-3.5" />
              {data.data_freshness.failed_count} failed · {data.data_freshness.stale_count} stale
            </span>
          )}
        </div>
      )}

      {filtersDirty && !loading && loadedFilter && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3.5 py-2 text-xs text-amber-700 dark:text-amber-300">
          <span className="inline-flex items-center gap-1.5 font-medium">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
            Showing {loadedFilter.universe.toUpperCase()} ({loadedFilter.interval.toUpperCase()}) results — filters changed. Click Get Recommendations to update.
          </span>
          <Button type="button" size="sm" variant="outline" className="h-7 text-xs" onClick={() => void handleRun(false)}>
            Get Recommendations
          </Button>
        </div>
      )}

      <div className={filtersDirty ? "space-y-3 opacity-60 transition-opacity" : "space-y-3 transition-opacity"}>
        {/* Summary */}
        {data && (
          <div className="grid grid-cols-2 md:grid-cols-5 gap-2.5">
            <Card className="py-0 border-green-300">
              <CardContent className="p-2 text-center">
                <p className="text-[11px] text-muted-foreground">Strong Buy</p>
                <p className="text-xl font-bold text-green-700">{data.strong_buys.length}</p>
              </CardContent>
            </Card>
            <Card className="py-0 border-green-200">
              <CardContent className="p-2 text-center">
                <p className="text-[11px] text-muted-foreground">Buy</p>
                <p className="text-xl font-bold text-green-600">{data.buys.length}</p>
              </CardContent>
            </Card>
            <Card className="py-0 border-red-200">
              <CardContent className="p-2 text-center">
                <p className="text-[11px] text-muted-foreground">Sell</p>
                <p className="text-xl font-bold text-red-600">{data.sells.length}</p>
              </CardContent>
            </Card>
            <Card className="py-0 border-red-300">
              <CardContent className="p-2 text-center">
                <p className="text-[11px] text-muted-foreground">Strong Sell</p>
                <p className="text-xl font-bold text-red-700">{data.strong_sells.length}</p>
              </CardContent>
            </Card>
            <Card className="py-0">
              <CardContent className="p-2 text-center">
                <p className="text-[11px] text-muted-foreground">Analyzed</p>
                <p className="text-xl font-bold">{data.total_analyzed} <span className="text-xs font-normal text-muted-foreground">({data.total_with_signals} sig)</span></p>
              </CardContent>
            </Card>
          </div>
        )}

        {/* Tabs */}
        {data && totalRecs > 0 && (
          <Tabs defaultValue="short_term_buys">
            <TabsList className="flex flex-wrap h-auto gap-1">
              <TabsTrigger value="short_term_buys">
                {data.interval && data.interval !== "1d" ? `Short-Term (${data.interval.toUpperCase()})` : "Short-Term Tomorrow"} ({data.short_term_buys?.length ?? 0})
              </TabsTrigger>
              <TabsTrigger value="long_term_buys">
                Long-Term Positional ({data.long_term_buys?.length ?? 0})
              </TabsTrigger>
              <TabsTrigger value="strong_buys">Strong Buy ({data.strong_buys.length})</TabsTrigger>
              <TabsTrigger value="buys">Buy ({data.buys.length})</TabsTrigger>
              <TabsTrigger value="sells">Sell ({data.sells.length})</TabsTrigger>
              <TabsTrigger value="strong_sells">Strong Sell ({data.strong_sells.length})</TabsTrigger>
            </TabsList>

            {(["short_term_buys", "long_term_buys", "strong_buys", "buys", "sells", "strong_sells"] as const).map((key) => {
              const list = data[key] || [];
              return (
                <TabsContent key={key} value={key} className="space-y-3">
                  {list.length === 0 ? (
                    <Card>
                      <CardContent className="p-8 text-center text-muted-foreground">
                        No {key.replace(/_/g, " ")} recommendations. Try lowering Min Signals or switching universe.
                      </CardContent>
                    </Card>
                  ) : (
                    list.map((rec) => (
                      <RecommendationCard
                        key={`${key}-${rec.ticker}`}
                        rec={rec}
                        onInspectChart={(item) => setChartRec(item)}
                      />
                    ))
                  )}
                </TabsContent>
              );
            })}
          </Tabs>
        )}

        {data && totalRecs === 0 && (
          <Card>
            <CardContent className="p-8 text-center">
              <p className="text-muted-foreground">No strong recommendations found today.</p>
              <p className="text-xs text-muted-foreground mt-2">
                The market might be in a neutral state. Try again later or switch to a different universe.
              </p>
            </CardContent>
          </Card>
        )}
      </div>

      {!data && !loading && (
        <Card className="h-[200px] flex items-center justify-center">
          <CardContent className="text-center">
            <p className="text-muted-foreground">Click &quot;Get Recommendations&quot; to scan all {universe.toUpperCase()} stocks and get ranked trade ideas.</p>
            <p className="text-xs text-muted-foreground mt-2">
              This replaces manual checking of Scanner + Strategies + Charts. One click, full analysis, ranked list.
            </p>
          </CardContent>
        </Card>
      )}

      {/* Next Step */}
      {data && totalRecs > 0 && topPick && (
        <NextStep
          title={`Deep-analyze top pick: ${topPick.ticker} (${topPick.direction})`}
          description={`Preloads ${topPick.ticker} into Google Gemini 10-agent Analysis (~₹0–20). All ${workflow.picks.length} ranked picks will also be ready to pick from in Run Analysis.`}
          href={`/analysis?ticker=${encodeURIComponent(topPick.ticker)}`}
          buttonText={`Analyze ${topPick.ticker}`}
          icon={Search}
        />
      )}

      <HelpSection title="How to Use Recommendations" items={recommendationsHelp} />

      <StockChartDialog
        open={chartRec !== null}
        onOpenChange={(open) => {
          if (!open) setChartRec(null);
        }}
        symbol={chartRec?.ticker ?? null}
        defaultInterval={(chartRec?.interval as "1d" | "2h" | "4h") || interval}
        defaultPeriod="3mo"
        subtitle={chartRec ? `${chartRec.direction} · Score ${chartRec.score >= 0 ? "+" : ""}${chartRec.score}` : undefined}
        supportResistance={
          chartRec
            ? { support: chartRec.near_support, resistance: chartRec.near_resistance }
            : undefined
        }
        tradePlanLines={
          chartRec?.trade_plan
            ? {
                entry: chartRec.trade_plan.entry_limit ?? chartRec.price,
                stopLoss: chartRec.trade_plan.stop_loss,
                target1: chartRec.trade_plan.target_1,
                target2: chartRec.trade_plan.target_2,
              }
            : chartRec
            ? { entry: chartRec.price }
            : undefined
        }
      />
    </div>
  );
}
