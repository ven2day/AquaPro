"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { getPerformanceAll, getRecommendations, getWatchlist } from "@/lib/api";
import {
  useRecommendationWorkflowStore,
  type CanonicalStrategyKey,
  type RecommendationInterval,
  type RecommendationItem,
  type RecommendationsPayload,
} from "@/lib/store";
import type { WatchlistItem } from "@/lib/types";
import type { PerformanceAllResponse } from "@/components/simulation/StrategyPerformancePanel";
import { useVisibleInterval } from "@/hooks/useVisibleInterval";
import { GlobalUniverseBar } from "@/components/GlobalUniverseBar";
import {
  CANONICAL_STRATEGIES,
  CANONICAL_STRATEGY_ORDER,
  UnifiedSignalTable,
  inferStrategyTags,
} from "@/components/signals/UnifiedSignalView";
import { HelpSection } from "@/components/HelpSection";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { errorMessage, formatISTTime } from "@/lib/utils";
import { toast } from "sonner";
import {
  ArrowRight,
  Award,
  BarChart3,
  Loader2,
  Search,
  Sparkles,
  Target,
} from "lucide-react";

const strategiesHelp = [
  {
    question: "Why are all strategies shown in one unified table now?",
    answer:
      "Previously, Breakout, Volume, Gap, Support/Resistance, and Cyclical strategies each had separate pages and different badge formats.\n\nNow every strategy evaluates your active list (NIFTY 100 + My CSV) using one shared signal score, conviction meter, and ATR Entry / Stop-Loss / Target plan — so you can compare strategies side by side without confusion.",
  },
  {
    question: "What does the 60-Day Win Rate badge on a strategy card mean?",
    answer:
      "Click \"Check 60-Day Win Rates\" to measure how often each strategy's historical signals were profitable 3 trading days later across your selected stock universe (₹0 AI cost). Strategies above 55% win rate have the strongest current market edge.",
  },
];

const PERF_KEY_MAP: Partial<Record<CanonicalStrategyKey, "gap" | "volume" | "breakout" | "sr_bounce">> = {
  breakout: "breakout",
  volume: "volume",
  sr_bounce: "sr_bounce",
  gap: "gap",
};

export default function StrategiesPage() {
  const workflow = useRecommendationWorkflowStore();
  const universe = workflow.universe || "nifty100_plus_csv";
  const interval = workflow.interval || "1d";
  const liveMode = workflow.liveMode;

  const [selectedStrategy, setSelectedStrategy] = useState<"all" | CanonicalStrategyKey>("all");
  const [payload, setPayload] = useState<RecommendationsPayload | null>(workflow.data);
  const [loading, setLoading] = useState<boolean>(!workflow.data);
  const [lastUpdated, setLastUpdated] = useState<string | null>(null);
  const [watchlistTickers, setWatchlistTickers] = useState<string[]>([]);

  const [perfData, setPerfData] = useState<PerformanceAllResponse | null>(null);
  const [measuringPerf, setMeasuringPerf] = useState(false);

  const fetchSignals = useCallback(
    (opts?: { forceRefresh?: boolean; silent?: boolean }) =>
      Promise.all([
        getRecommendations(
          universe,
          1,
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
          setWatchlistTickers((wl || []).map((w) => w.ticker));
        })
        .catch((e) => {
          if (!opts?.silent) toast.error(errorMessage(e, "Failed to load strategy signals"));
        })
        .finally(() => setLoading(false)),
    [universe, interval, liveMode],
  );

  useEffect(() => {
    void fetchSignals({ silent: true });
  }, [fetchSignals]);

  useVisibleInterval(
    () => {
      void fetchSignals({ silent: true });
    },
    liveMode ? 60_000 : null,
  );

  const handleMeasureWinRates = async () => {
    setMeasuringPerf(true);
    try {
      const res = (await getPerformanceAll(universe, 60)) as PerformanceAllResponse;
      setPerfData(res);
      toast.success("60-day historical win rates calculated across strategies");
    } catch (e) {
      toast.error(errorMessage(e, "Failed to measure 60-day win rates"));
    } finally {
      setMeasuringPerf(false);
    }
  };

  const allItems = useMemo<RecommendationItem[]>(() => {
    if (!payload) return [];
    const ranked = [
      ...(payload.strong_buys || []),
      ...(payload.buys || []),
      ...(payload.strong_sells || []),
      ...(payload.sells || []),
    ];
    const seen = new Set(ranked.map((r) => r.ticker));
    const extras = (payload.csv_stocks || []).filter(
      (c) => !seen.has(c.ticker) && (c.signals?.length || 0) > 0,
    );
    return [...ranked, ...extras];
  }, [payload]);

  const countsByStrategy = useMemo(() => {
    const map: Record<string, number> = {};
    for (const k of CANONICAL_STRATEGY_ORDER) map[k] = 0;
    for (const item of allItems) {
      const tags = inferStrategyTags(item.signals, item.strategy_tags);
      for (const t of tags) map[t] = (map[t] || 0) + 1;
    }
    return map;
  }, [allItems]);

  const visibleItems = useMemo(() => {
    if (selectedStrategy === "all") return allItems;
    return allItems.filter((item) =>
      inferStrategyTags(item.signals, item.strategy_tags).includes(selectedStrategy),
    );
  }, [allItems, selectedStrategy]);

  const activeMeta = selectedStrategy === "all" ? null : CANONICAL_STRATEGIES[selectedStrategy];

  return (
    <div className="p-3 sm:p-5 space-y-4 max-w-[1440px] mx-auto">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
        <div>
          <h1 className="text-xl sm:text-2xl font-bold tracking-tight flex items-center gap-2">
            <Target className="h-5 w-5 text-primary" />
            Strategies Explorer
          </h1>
          <p className="text-xs sm:text-sm text-muted-foreground mt-0.5">
            Click any strategy family below to see plain-English rules, 60-day win rates, and live matching stocks from NIFTY 100 + your CSV list.
          </p>
        </div>
        <Button
          type="button"
          variant="outline"
          size="sm"
          className="h-8 text-xs gap-1.5 self-start sm:self-auto"
          onClick={() => void handleMeasureWinRates()}
          disabled={measuringPerf}
        >
          {measuringPerf ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <Award className="h-3.5 w-3.5 text-amber-500" />
          )}
          {perfData ? "Refresh 60-Day Win Rates" : "Check 60-Day Win Rates (₹0)"}
        </Button>
      </div>

      {/* Global Universe + Timeframe + Live Auto-Refresh */}
      <GlobalUniverseBar
        universe={universe}
        onUniverseChange={(slug) => {
          setLoading(true);
          workflow.setUniverse(slug);
        }}
        interval={interval}
        onIntervalChange={(iv: RecommendationInterval) => {
          setLoading(true);
          workflow.setInterval(iv);
        }}
        liveMode={liveMode}
        onLiveModeChange={(v) => workflow.setLiveMode(v)}
        onRefresh={() => {
          setLoading(true);
          void fetchSignals({ forceRefresh: true });
        }}
        loading={loading}
        lastUpdatedLabel={lastUpdated}
        activeRegime={payload?.active_regime}
        breakdown={payload?.universe_breakdown}
      />

      {/* 8 Strategy Family Cards (including Dhan Catalyst & Movers + CAS Auction & BTST) */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
        {CANONICAL_STRATEGY_ORDER.map((key) => {
          const meta = CANONICAL_STRATEGIES[key];
          const Icon = meta.icon;
          const active = selectedStrategy === key;
          const count = countsByStrategy[key] || 0;
          const perfKey = PERF_KEY_MAP[key];
          const day3Stats = perfKey ? perfData?.strategies?.[perfKey]?.hold_periods?.day_3 : undefined;

          return (
            <Card
              key={key}
              onClick={() => setSelectedStrategy((cur) => (cur === key ? "all" : key))}
              className={`py-0 cursor-pointer transition-all ${
                active
                  ? "border-primary ring-1 ring-primary/30 shadow-sm"
                  : "hover:border-primary/40"
              }`}
            >
              <CardContent className="p-3.5 space-y-2">
                <div className="flex items-start justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <div className={`p-1.5 rounded-lg border ${meta.pillClass}`}>
                      <Icon className="h-4 w-4" />
                    </div>
                    <div>
                      <h3 className="font-semibold text-sm leading-tight">{meta.label}</h3>
                      <span className="text-[11px] text-muted-foreground">
                        {count} live stock{count === 1 ? "" : "s"} firing
                      </span>
                    </div>
                  </div>
                  {day3Stats ? (
                    <Badge
                      variant="outline"
                      className={`text-[10px] font-mono ${
                        day3Stats.win_rate >= 55
                          ? "border-emerald-500/40 text-emerald-600 dark:text-emerald-400"
                          : "text-muted-foreground"
                      }`}
                    >
                      3d Win: {day3Stats.win_rate}%
                    </Badge>
                  ) : (
                    <Badge variant="outline" className="text-[10px]">
                      {active ? "Selected" : "Filter"}
                    </Badge>
                  )}
                </div>
                <p className="text-xs text-muted-foreground leading-relaxed">{meta.description}</p>
              </CardContent>
            </Card>
          );
        })}
      </div>

      {/* Selected Strategy Plain-English Explainer Banner */}
      <Card className="py-0 bg-muted/25">
        <CardContent className="p-3.5 flex flex-col sm:flex-row sm:items-center justify-between gap-2">
          <div className="space-y-0.5">
            <div className="flex items-center gap-2">
              <Sparkles className="h-4 w-4 text-primary" />
              <span className="text-sm font-semibold">
                {activeMeta ? `${activeMeta.label} — Plain-English Rule` : "All Combined Strategies (Confluence View)"}
              </span>
              <Badge variant="secondary" className="text-[11px]">
                {visibleItems.length} stock{visibleItems.length === 1 ? "" : "s"}
              </Badge>
            </div>
            <p className="text-xs text-muted-foreground">
              {activeMeta
                ? activeMeta.howItWorks
                : "Showing stocks across NIFTY 100 + My CSV ranked by total multi-strategy confluence. Click any strategy card above to isolate a single strategy."}
            </p>
          </div>
          {selectedStrategy !== "all" && (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="h-7 text-xs shrink-0"
              onClick={() => setSelectedStrategy("all")}
            >
              Show All Strategies
            </Button>
          )}
        </CardContent>
      </Card>

      {/* Homogenized Live Signals Table for Selected Strategy */}
      {loading && !payload ? (
        <Card>
          <CardContent className="py-14 text-center space-y-2">
            <Loader2 className="h-6 w-6 animate-spin mx-auto text-primary" />
            <p className="text-xs text-muted-foreground">Loading live strategy matches...</p>
          </CardContent>
        </Card>
      ) : (
        <UnifiedSignalTable
          items={visibleItems}
          watchlistTickers={watchlistTickers}
          defaultInterval={interval}
          emptyTitle={
            activeMeta
              ? `No stocks currently triggering ${activeMeta.label}`
              : "No active strategy triggers right now"
          }
          emptyDescription="Select another strategy card above, switch timeframe (1D / 4H / 2H), or add tickers to your CSV list."
        />
      )}

      {/* Single-Stock Deep Calculators (Clean Secondary Strip) */}
      <div className="pt-2 space-y-2">
        <h2 className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
          Single-Stock Deep Calculators
        </h2>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
          <Link href="/strategies/support-resistance">
            <Card className="py-0 h-full hover:border-primary/40 transition-colors cursor-pointer">
              <CardContent className="p-3.5 flex items-center justify-between gap-3">
                <div className="flex items-center gap-2.5">
                  <Target className="h-4 w-4 text-violet-500 shrink-0" />
                  <div>
                    <p className="text-sm font-semibold">Pivot Points &amp; S1–S3 / R1–R3</p>
                    <p className="text-xs text-muted-foreground">Exact support &amp; resistance price zones for one stock</p>
                  </div>
                </div>
                <ArrowRight className="h-4 w-4 text-muted-foreground shrink-0" />
              </CardContent>
            </Card>
          </Link>

          <Link href="/strategies/cyclical">
            <Card className="py-0 h-full hover:border-primary/40 transition-colors cursor-pointer">
              <CardContent className="p-3.5 flex items-center justify-between gap-3">
                <div className="flex items-center gap-2.5">
                  <BarChart3 className="h-4 w-4 text-teal-500 shrink-0" />
                  <div>
                    <p className="text-sm font-semibold">Seasonal Buy Screener &amp; Sectors</p>
                    <p className="text-xs text-muted-foreground">What to buy now (5Y history), 2026 YTD &amp; sector rotation</p>
                  </div>
                </div>
                <ArrowRight className="h-4 w-4 text-muted-foreground shrink-0" />
              </CardContent>
            </Card>
          </Link>

          <Link href="/analysis">
            <Card className="py-0 h-full hover:border-primary/40 transition-colors cursor-pointer">
              <CardContent className="p-3.5 flex items-center justify-between gap-3">
                <div className="flex items-center gap-2.5">
                  <Search className="h-4 w-4 text-emerald-500 shrink-0" />
                  <div>
                    <p className="text-sm font-semibold">10-Agent AI Deep Analysis</p>
                    <p className="text-xs text-muted-foreground">Full fundamentals, news, Bull/Bear debate &amp; trade plan</p>
                  </div>
                </div>
                <ArrowRight className="h-4 w-4 text-muted-foreground shrink-0" />
              </CardContent>
            </Card>
          </Link>
        </div>
      </div>

      <HelpSection title="How Strategies & Live Signals Fit Together" items={strategiesHelp} />
    </div>
  );
}
