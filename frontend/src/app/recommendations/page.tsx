"use client";

import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "next/navigation";
import { getRecommendations, getWatchlist } from "@/lib/api";
import {
  useRecommendationWorkflowStore,
  type CanonicalStrategyKey,
  type RecommendationInterval,
  type RecommendationItem,
  type RecommendationsPayload,
} from "@/lib/store";
import type { WatchlistItem } from "@/lib/types";
import { useVisibleInterval } from "@/hooks/useVisibleInterval";
import { GlobalUniverseBar } from "@/components/GlobalUniverseBar";
import {
  CANONICAL_STRATEGIES,
  CANONICAL_STRATEGY_ORDER,
  UnifiedSignalTable,
  inferStrategyTags,
} from "@/components/signals/UnifiedSignalView";
import { HelpSection } from "@/components/HelpSection";
import { SupportResistanceScreener, type SRVerdictFilter } from "@/components/signals/SupportResistanceScreener";
import { OrderBlocksTerminalView } from "@/components/orderblocks/OrderBlocksTerminalView";
import { ThresholdScannerView } from "@/components/signals/ThresholdScannerView";
import { DhanBrokerHubPanel } from "@/components/dhan/DhanBrokerHubPanel";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { errorMessage, formatISTTime } from "@/lib/utils";
import { toast } from "sonner";
import {
  FileSpreadsheet,
  Filter,
  Flame,
  Layers,
  Loader2,
  Radio,
  Search,
  Target,
  TrendingDown,
  TrendingUp,
  Zap,
} from "lucide-react";

type SourceFilter = "all" | "nifty50" | "nifty100" | "csv_all";
type DirectionFilter = "all" | "buys" | "strong_buys" | "sells";

const liveSignalsHelp = [
  {
    question: "How does Live Mode work for NIFTY 100 + My CSV?",
    answer:
      "By default, AquaPro merges all 100 NIFTY 100 stocks with every symbol in your uploaded CSV list(s) into one deduplicated universe.\n\nWhen Live Mode is ON, signals auto-refresh every 60 seconds while the tab is visible using live DhanHQ / cached market bars at ₹0 AI cost. Click \"+ Add CSV List\" or \"Edit CSV\" in the top bar anytime to add or update your own tickers.",
  },
  {
    question: "Why use \"My CSV — All Stocks\"?",
    answer:
      "The main signal feed only shows stocks with 2+ aligned strategy confirmations so you aren't flooded with noise.\n\nClicking \"My CSV — All Stocks\" shows EVERY ticker from your added CSV list — including neutral Hold/Watch stocks — with live price, conviction %, active strategy tags, and ATR Entry / Stop-Loss / Target levels.",
  },
  {
    question: "How are signals homogenized across the app?",
    answer:
      "Every view in AquaPro (Live Signals, Strategies, Today's Desk, and Simulation) uses one canonical signal format:\n  • Action: STRONG BUY, BUY, HOLD / WATCH, SELL, STRONG SELL\n  • Conviction: High / Medium / Watch + estimated win probability %\n  • 6 Strategy Families: Breakout, Volume Surge, Support / RSI, Opening Gap, Trend Alignment, Seasonality & Flow\n  • ATR Trade Plan: Entry Zone, Stop-Loss, Target 1 (1.5R), and Target 2.",
  },
];

type ScannerHubTab = "signals" | "sr" | "orderblocks" | "scanner" | "movers";

function normalizeScannerTab(raw: string | null): ScannerHubTab {
  if (raw === "sr" || raw === "support-resistance") return "sr";
  if (raw === "orderblocks" || raw === "ob") return "orderblocks";
  if (raw === "scanner" || raw === "threshold") return "scanner";
  if (raw === "movers" || raw === "cas" || raw === "cas_movers") return "movers";
  return "signals";
}

function LiveSignalsPageInner() {
  const searchParams = useSearchParams();
  const urlTab = searchParams.get("tab");
  const urlVerdictRaw = (searchParams.get("verdict") || "").toUpperCase();
  const initialSrVerdict: SRVerdictFilter =
    urlVerdictRaw === "BOTTOM_BUY" || urlVerdictRaw === "BUY_NOW" || urlVerdictRaw === "NEAR_SUPPORT" || urlVerdictRaw === "WAIT_PULLBACK"
      ? (urlVerdictRaw as SRVerdictFilter)
      : "ALL";
  const [manualTab, setManualTab] = useState<ScannerHubTab | null>(null);
  const [trackedUrlTab, setTrackedUrlTab] = useState<string | null>(urlTab);
  if (urlTab !== trackedUrlTab) {
    setTrackedUrlTab(urlTab);
    setManualTab(urlTab ? normalizeScannerTab(urlTab) : null);
  }
  const hubTab: ScannerHubTab = manualTab ?? normalizeScannerTab(urlTab);
  const setHubTab = (next: ScannerHubTab) => setManualTab(next);

  const workflow = useRecommendationWorkflowStore();
  const universe = workflow.universe || "nifty100_plus_csv";
  const interval = workflow.interval || "1d";
  const minSignals = workflow.minSignals || 2;
  const liveMode = workflow.liveMode;

  const [payload, setPayload] = useState<RecommendationsPayload | null>(workflow.data);
  const [loading, setLoading] = useState<boolean>(!workflow.data);
  const [lastUpdated, setLastUpdated] = useState<string | null>(null);
  const [watchlistTickers, setWatchlistTickers] = useState<string[]>([]);

  const [sourceFilter, setSourceFilter] = useState<SourceFilter>("all");
  const [directionFilter, setDirectionFilter] = useState<DirectionFilter>("all");
  const [strategyFilter, setStrategyFilter] = useState<"all" | CanonicalStrategyKey>("all");
  const [preMoveOnly, setPreMoveOnly] = useState(false);
  const [nearBottomSupportOnly, setNearBottomSupportOnly] = useState(false);
  const [tickerQuery, setTickerQuery] = useState("");

  const fetchSignals = useCallback(
    (opts?: { forceRefresh?: boolean; silent?: boolean }) =>
      Promise.all([
        getRecommendations(
          universe,
          minSignals,
          Boolean(opts?.forceRefresh),
          interval,
          true,
          undefined,
          liveMode,
        ) as Promise<RecommendationsPayload>,
        getWatchlist().catch(() => []) as Promise<WatchlistItem[]>,
      ])
        .then(([res, wl]) => {
          setPayload(res);
          const dataTs =
            res.data_freshness?.newest_fetched_at ||
            res.data_freshness?.refreshed_at ||
            new Date().toISOString();
          const mktTag = res.data_freshness?.market_open ? "Live" : "EOD";
          setLastUpdated(`Data ${formatISTTime(dataTs)} (${mktTag})`);
          useRecommendationWorkflowStore.getState().setRecommendations(res, {
            universe,
            minSignals,
            interval,
            includeForming: true,
            source: "recommendations",
            force: true,
          });
          setWatchlistTickers((wl || []).map((w) => w.ticker));
          if (opts?.forceRefresh && !opts?.silent) {
            toast.success(
              `Live scan refreshed: ${res.total_with_signals} active signals across ${res.total_analyzed} stocks`,
            );
          }
        })
        .catch((e) => {
          if (!opts?.silent) {
            toast.error(errorMessage(e, "Failed to load live signals"));
          }
        })
        .finally(() => setLoading(false)),
    [universe, minSignals, interval, liveMode],
  );

  useEffect(() => {
    if (hubTab !== "signals") return;
    void fetchSignals({ silent: true });
  }, [hubTab, fetchSignals]);

  useEffect(() => {
    const onRefreshed = () => {
      if (hubTab === "signals") {
        void fetchSignals({ silent: true });
      }
    };
    window.addEventListener("aquapro:data-refreshed", onRefreshed);
    return () => window.removeEventListener("aquapro:data-refreshed", onRefreshed);
  }, [hubTab, fetchSignals]);

  useVisibleInterval(
    () => {
      void fetchSignals({ silent: true });
    },
    hubTab === "signals" && liveMode ? 60_000 : null,
  );

  const handleUniverseChange = (nextSlug: string) => {
    setLoading(true);
    workflow.setUniverse(nextSlug);
  };

  const handleIntervalChange = (nextIv: RecommendationInterval) => {
    setLoading(true);
    workflow.setInterval(nextIv);
  };

  const allRankedSignals = useMemo<RecommendationItem[]>(() => {
    if (!payload) return [];
    return [
      ...(payload.strong_buys || []),
      ...(payload.buys || []),
      ...(payload.strong_sells || []),
      ...(payload.sells || []),
    ];
  }, [payload]);

  const csvAllStocks = useMemo<RecommendationItem[]>(() => {
    if (!payload) return [];
    if (payload.csv_stocks && payload.csv_stocks.length > 0) {
      return payload.csv_stocks;
    }
    return allRankedSignals.filter((r) => r.in_custom_csv);
  }, [payload, allRankedSignals]);

  const baseList = useMemo<RecommendationItem[]>(() => {
    if (sourceFilter === "csv_all") {
      return csvAllStocks;
    }
    if (sourceFilter === "nifty50") {
      return allRankedSignals.filter((r) => Boolean(r.in_nifty50));
    }
    if (sourceFilter === "nifty100") {
      return allRankedSignals.filter((r) => r.in_nifty100 !== false);
    }
    return allRankedSignals;
  }, [sourceFilter, csvAllStocks, allRankedSignals]);

  const strategyCounts = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const key of CANONICAL_STRATEGY_ORDER) counts[key] = 0;
    for (const item of baseList) {
      const tags = inferStrategyTags(item.signals, item.strategy_tags);
      for (const t of tags) {
        counts[t] = (counts[t] || 0) + 1;
      }
    }
    return counts;
  }, [baseList]);

  const isNearBottomSupport = useCallback((item: RecommendationItem): boolean => {
    const sup = Number(item.near_support || 0);
    const res = Number(item.near_resistance || 0);
    const price = Number(item.price || 0);
    if (!(sup > 0 && res > sup && price > 0)) return false;
    const distPct = ((price - sup) / price) * 100;
    const spanPct = ((res - sup) / sup) * 100;
    const rangePosPct = ((price - sup) / (res - sup)) * 100;
    return distPct >= -0.5 && distPct <= 3.0 && spanPct >= 8.0 && rangePosPct <= 30.0;
  }, []);

  const preMoveCount = useMemo(
    () => baseList.filter((item) => Boolean(item.swing_forecast?.is_pre_move)).length,
    [baseList],
  );

  const nearBottomSupportCount = useMemo(
    () => baseList.filter((item) => isNearBottomSupport(item)).length,
    [baseList, isNearBottomSupport],
  );

  const filteredItems = useMemo<RecommendationItem[]>(() => {
    const q = tickerQuery.trim().toUpperCase();
    return baseList.filter((item) => {
      if (q && !item.ticker.toUpperCase().includes(q) && !(item.sector || "").toUpperCase().includes(q)) {
        return false;
      }
      if (directionFilter === "buys" && !item.direction.includes("BUY")) return false;
      if (directionFilter === "strong_buys" && item.direction !== "STRONG BUY") return false;
      if (directionFilter === "sells" && !item.direction.includes("SELL")) return false;
      if (preMoveOnly && !item.swing_forecast?.is_pre_move) return false;
      if (nearBottomSupportOnly && !isNearBottomSupport(item)) return false;

      if (strategyFilter !== "all") {
        const tags = inferStrategyTags(item.signals, item.strategy_tags);
        if (!tags.includes(strategyFilter)) return false;
      }
      return true;
    });
  }, [baseList, tickerQuery, directionFilter, strategyFilter, preMoveOnly, nearBottomSupportOnly, isNearBottomSupport]);

  const buyCount = (payload?.strong_buys?.length || 0) + (payload?.buys?.length || 0);
  const sellCount = (payload?.strong_sells?.length || 0) + (payload?.sells?.length || 0);
  const csvBuyCount = csvAllStocks.filter((s) => s.direction.includes("BUY")).length;
  const csvSellCount = csvAllStocks.filter((s) => s.direction.includes("SELL")).length;

  return (
    <div className="p-2.5 sm:p-3.5 space-y-2.5 max-w-[1720px] mx-auto">
      {/* Compact Terminal Header */}
      <div className="rounded-md border border-border/80 bg-card/95 px-3 py-1.5 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 flex-wrap">
          <Radio className="h-4 w-4 text-primary shrink-0" />
          <h1 className="text-sm font-bold uppercase tracking-wider font-mono text-foreground">
            Signals &amp; Scanners
          </h1>
          <Badge variant="outline" className="text-[10px] font-mono border-primary/35 text-primary">
            LIVE · S/R · OB · SCAN · CAS
          </Badge>
        </div>
        <span className="text-[10px] font-mono text-muted-foreground hidden md:inline">
          Unified equity screeners · ₹0 AI cost
        </span>
      </div>

      <Tabs value={hubTab} onValueChange={(v) => setHubTab(normalizeScannerTab(v))}>
        <TabsList className="flex-wrap h-auto">
          <TabsTrigger value="signals" className="gap-1 text-[11px] font-mono uppercase tracking-wide">
            <Radio className="h-3 w-3" /> Signals
          </TabsTrigger>
          <TabsTrigger value="sr" className="gap-1 text-[11px] font-mono uppercase tracking-wide">
            <Target className="h-3 w-3" /> S/R Buy
          </TabsTrigger>
          <TabsTrigger value="orderblocks" className="gap-1 text-[11px] font-mono uppercase tracking-wide">
            <Layers className="h-3 w-3" /> Order Blocks
          </TabsTrigger>
          <TabsTrigger value="scanner" className="gap-1 text-[11px] font-mono uppercase tracking-wide">
            <Flame className="h-3 w-3" /> Thresholds
          </TabsTrigger>
          <TabsTrigger value="movers" className="gap-1 text-[11px] font-mono uppercase tracking-wide">
            <Zap className="h-3 w-3" /> Movers &amp; CAS
          </TabsTrigger>
        </TabsList>

        <TabsContent value="signals" className="space-y-2.5 mt-2">

      {/* Unified Universe + Timeframe + Live Auto-Refresh Bar */}
      <GlobalUniverseBar
        universe={universe}
        onUniverseChange={handleUniverseChange}
        interval={interval}
        onIntervalChange={handleIntervalChange}
        liveMode={liveMode}
        onLiveModeChange={(val) => workflow.setLiveMode(val)}
        loading={loading}
        lastUpdatedLabel={lastUpdated}
        activeRegime={payload?.active_regime}
        breakdown={payload?.universe_breakdown}
      />

      {/* Flush 4-Cell Hairline KPI Ribbon */}
      <div className="grid grid-cols-2 lg:grid-cols-4 divide-y lg:divide-y-0 lg:divide-x divide-border/70 rounded-md border border-border/80 bg-card/95 overflow-hidden font-mono tabular-nums">
        <div className="px-3 py-2">
          <div className="text-[10px] uppercase tracking-wider text-muted-foreground">Universe</div>
          <div className="text-lg font-bold text-foreground leading-tight mt-0.5">
            {payload?.total_analyzed ?? "—"} <span className="text-[10px] font-normal text-muted-foreground">syms</span>
          </div>
          <div className="text-[10px] text-muted-foreground mt-0.5">
            {payload?.universe_breakdown
              ? `${payload.universe_breakdown.nifty100_symbols} N100 · ${payload.universe_breakdown.custom_csv_symbols} CSV`
              : `${interval.toUpperCase()} TF`}
          </div>
        </div>

        <button
          type="button"
          className={`px-3 py-2 text-left transition-colors ${
            directionFilter === "buys" ? "bg-emerald-500/10" : "hover:bg-muted/30"
          }`}
          onClick={() => setDirectionFilter((cur) => (cur === "buys" ? "all" : "buys"))}
        >
          <div className="flex items-center justify-between text-[10px] uppercase tracking-wider text-muted-foreground">
            <span>Buy Signals</span>
            <TrendingUp className="h-3.5 w-3.5 text-emerald-500" />
          </div>
          <div className="text-lg font-bold text-emerald-500 leading-tight mt-0.5">{buyCount}</div>
          <div className="text-[10px] text-muted-foreground mt-0.5">
            {payload?.strong_buys?.length || 0} strong · {payload?.buys?.length || 0} buy
          </div>
        </button>

        <button
          type="button"
          className={`px-3 py-2 text-left transition-colors ${
            directionFilter === "sells" ? "bg-rose-500/10" : "hover:bg-muted/30"
          }`}
          onClick={() => setDirectionFilter((cur) => (cur === "sells" ? "all" : "sells"))}
        >
          <div className="flex items-center justify-between text-[10px] uppercase tracking-wider text-muted-foreground">
            <span>Sell / Short</span>
            <TrendingDown className="h-3.5 w-3.5 text-rose-500" />
          </div>
          <div className="text-lg font-bold text-rose-500 leading-tight mt-0.5">{sellCount}</div>
          <div className="text-[10px] text-muted-foreground mt-0.5">
            {payload?.strong_sells?.length || 0} strong · {payload?.sells?.length || 0} sell
          </div>
        </button>

        <button
          type="button"
          className={`px-3 py-2 text-left transition-colors ${
            sourceFilter === "csv_all" ? "bg-cyan-500/10" : "hover:bg-muted/30"
          }`}
          onClick={() => setSourceFilter((cur) => (cur === "csv_all" ? "all" : "csv_all"))}
        >
          <div className="flex items-center justify-between text-[10px] uppercase tracking-wider text-muted-foreground">
            <span>My CSV</span>
            <FileSpreadsheet className="h-3.5 w-3.5 text-cyan-500" />
          </div>
          <div className="text-lg font-bold text-foreground leading-tight mt-0.5">{csvAllStocks.length}</div>
          <div className="text-[10px] text-muted-foreground mt-0.5">
            {csvAllStocks.length > 0
              ? `${csvBuyCount} buy · ${csvSellCount} sell · ${Math.max(0, csvAllStocks.length - csvBuyCount - csvSellCount)} watch`
              : "Add CSV in top bar"}
          </div>
        </button>
      </div>

      {/* Unified Filter Bar */}
      <Card className="py-0">
        <CardContent className="p-2.5 space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-[11px] font-medium text-muted-foreground inline-flex items-center gap-1 mr-1">
                <Filter className="h-3 w-3" /> Show:
              </span>
              <Button
                type="button"
                size="sm"
                variant={sourceFilter === "all" ? "default" : "outline"}
                className="h-7 text-xs"
                onClick={() => setSourceFilter("all")}
              >
                All Signals ({allRankedSignals.length})
              </Button>
              <Button
                type="button"
                size="sm"
                variant={sourceFilter === "nifty50" ? "default" : "outline"}
                className="h-7 text-xs"
                onClick={() => setSourceFilter("nifty50")}
              >
                NIFTY 50 ({allRankedSignals.filter((r) => Boolean(r.in_nifty50)).length})
              </Button>
              <Button
                type="button"
                size="sm"
                variant={sourceFilter === "nifty100" ? "default" : "outline"}
                className="h-7 text-xs"
                onClick={() => setSourceFilter("nifty100")}
              >
                NIFTY 100 ({allRankedSignals.filter((r) => r.in_nifty100 !== false).length})
              </Button>
              <Button
                type="button"
                size="sm"
                variant={sourceFilter === "csv_all" ? "default" : "outline"}
                className="h-7 text-xs gap-1"
                onClick={() => setSourceFilter("csv_all")}
              >
                <FileSpreadsheet className="h-3 w-3" />
                My CSV ({csvAllStocks.length})
              </Button>
            </div>

            <div className="flex flex-wrap items-center gap-1.5">
              {(
                [
                  ["all", "All Actions"],
                  ["buys", "Buys"],
                  ["strong_buys", "Strong Buy"],
                  ["sells", "Sells"],
                ] as const
              ).map(([key, lbl]) => (
                <Button
                  key={key}
                  type="button"
                  size="sm"
                  variant={directionFilter === key ? "secondary" : "ghost"}
                  className="h-7 px-2.5 text-xs"
                  onClick={() => setDirectionFilter(key)}
                >
                  {lbl}
                </Button>
              ))}
              <div className="relative w-40 sm:w-48">
                <Search className="h-3.5 w-3.5 text-muted-foreground absolute left-2.5 top-1/2 -translate-y-1/2" />
                <Input
                  value={tickerQuery}
                  onChange={(e) => setTickerQuery(e.target.value)}
                  placeholder="Filter symbol..."
                  className="h-7 pl-8 text-xs"
                />
              </div>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-1.5 pt-1 border-t border-border/60">
            <span className="text-[11px] font-medium text-muted-foreground mr-1">Strategy:</span>
            <Button
              type="button"
              size="sm"
              variant={strategyFilter === "all" ? "default" : "outline"}
              className="h-6 px-2.5 text-[11px]"
              onClick={() => setStrategyFilter("all")}
            >
              All Combined
            </Button>
            {CANONICAL_STRATEGY_ORDER.map((k) => {
              const meta = CANONICAL_STRATEGIES[k];
              const count = strategyCounts[k] || 0;
              return (
                <Button
                  key={k}
                  type="button"
                  size="sm"
                  variant={strategyFilter === k ? "default" : "outline"}
                  className="h-6 px-2.5 text-[11px] gap-1"
                  onClick={() => setStrategyFilter((cur) => (cur === k ? "all" : k))}
                  title={meta.description}
                >
                  {meta.shortLabel}
                  <span className="opacity-70 font-mono">({count})</span>
                </Button>
              );
            })}
            <Button
              type="button"
              size="sm"
              variant={preMoveOnly ? "default" : "outline"}
              className="h-6 px-2.5 text-[11px] gap-1 border-primary/45"
              onClick={() => setPreMoveOnly((cur) => !cur)}
              title="Show pre-move setups: Silent Delivery Accumulation, TTM Squeeze, VCP Coil, Divergences, or Liquidity Sweeps"
            >
              Pre-Move / Squeeze
              <span className="opacity-70 font-mono">({preMoveCount})</span>
            </Button>
            <Button
              type="button"
              size="sm"
              variant={nearBottomSupportOnly ? "default" : "outline"}
              className="h-6 px-2.5 text-[11px] gap-1 border-emerald-500/45"
              onClick={() => setNearBottomSupportOnly((cur) => !cur)}
              title="Only stocks within 3% of a structural bottom floor (bottom 30% of range, >= 8% swing span — excludes mid-range & sideways)"
            >
              Near Bottom Support
              <span className="opacity-70 font-mono">({nearBottomSupportCount})</span>
            </Button>
          </div>
        </CardContent>
      </Card>

      {/* Main Signal Table */}
      {loading && !payload ? (
        <Card>
          <CardContent className="py-16 text-center space-y-2">
            <Loader2 className="h-7 w-7 animate-spin mx-auto text-primary" />
            <p className="text-sm font-medium">
              Scanning {universe === "nifty100_plus_csv" ? "NIFTY 100 + My CSV" : universe.toUpperCase()} ({interval.toUpperCase()})...
            </p>
            <p className="text-xs text-muted-foreground">
              Evaluating all 6 strategy families and ATR trade plans at ₹0 AI cost.
            </p>
          </CardContent>
        </Card>
      ) : (
        <UnifiedSignalTable
          items={filteredItems}
          watchlistTickers={watchlistTickers}
          defaultInterval={interval}
          emptyTitle={
            sourceFilter === "csv_all" && csvAllStocks.length === 0
              ? "No custom CSV list added yet"
              : "No stocks match your selected filters"
          }
          emptyDescription={
            sourceFilter === "csv_all" && csvAllStocks.length === 0
              ? "Click \"+ Add CSV List\" in the Active List bar above to upload a .csv file or paste your NSE/BSE symbols."
              : "Try clearing the Strategy or Direction filter, or click Refresh Now to pull latest bars."
          }
        />
      )}

      <HelpSection title="Understanding Unified Live Signals" items={liveSignalsHelp} />
        </TabsContent>

        <TabsContent value="sr" className="mt-2">
          <SupportResistanceScreener initialVerdict={initialSrVerdict} />
        </TabsContent>

        <TabsContent value="orderblocks" className="mt-2">
          <OrderBlocksTerminalView />
        </TabsContent>

        <TabsContent value="scanner" className="mt-2">
          <ThresholdScannerView />
        </TabsContent>

        <TabsContent value="movers" className="mt-2">
          <DhanBrokerHubPanel defaultTab={urlTab === "cas" ? "cas" : "movers"} />
        </TabsContent>
      </Tabs>
    </div>
  );
}

export default function LiveSignalsPage() {
  return (
    <Suspense fallback={<div className="p-6 text-sm text-muted-foreground">Loading Signals &amp; Scanners...</div>}>
      <LiveSignalsPageInner />
    </Suspense>
  );
}
