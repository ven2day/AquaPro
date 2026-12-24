"use client";

import { useCallback, useEffect, useState } from "react";
import { getRecommendations, getWatchlist, openPaperTrade } from "@/lib/api";
import { Card, CardContent } from "@/components/ui/card";
import { Button, buttonVariants } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { TrendingUp, TrendingDown, Sparkles, ArrowRight, Bell, FlaskConical, AlertTriangle } from "lucide-react";
import Link from "next/link";
import { toast } from "sonner";
import { errorMessage, formatISTTime } from "@/lib/utils";
import { useVisibleInterval } from "@/hooks/useVisibleInterval";
import type { WatchlistItem } from "@/lib/types";
import {
  useRecommendationWorkflowStore,
  type CanonicalStrategyKey,
  type OrderBlockZone,
  type FlowConfluence,
  type RecommendationsPayload as StoreRecommendationsPayload,
} from "@/lib/store";
import {
  CanonicalSignalBadge,
  StockSourceBadges,
  StrategyTagPills,
  inferStrategyTags,
} from "@/components/signals/UnifiedSignalView";

// One signal behind a pick (backend/recommender.py _analyze_stock, plus the
// FII/DII, event and sector-concentration signals the _apply_* filters add).
type RecommendationSignal = {
  type: string;
  direction: "BULLISH" | "BEARISH" | "FADE" | "NEUTRAL";
  value: string;
  weight: number;
};

// One ranked stock (backend/recommender.py _analyze_stock + _apply_* filters).
type Recommendation = {
  ticker: string;
  symbol: string;
  price: number;
  change_pct: number;
  rsi: number | null;
  score: number;
  direction: "STRONG BUY" | "BUY" | "NEUTRAL" | "SELL" | "STRONG SELL";
  confidence: "HIGH" | "MEDIUM" | "LOW";
  success_probability: number;
  signals: RecommendationSignal[];
  strategy_tags?: CanonicalStrategyKey[];
  in_nifty100?: boolean;
  in_custom_csv?: boolean;
  csv_lists?: string[];
  bullish_signal_count: number;
  bearish_signal_count: number;
  near_support: number;
  near_resistance: number;
  market_bias_applied?: string;
  sector?: string;
  concentration_warning?: string | null;
  concentration_breach?: boolean;
  event_warning?: string;
  upcoming_events?: unknown[];
  order_block?: OrderBlockZone | null;
  flow_confluence?: FlowConfluence | null;
};

// GET /api/recommend/ (backend/recommender.py recommend).
type RecommendationsResponse = {
  universe: string;
  total_analyzed: number;
  total_with_signals: number;
  market_bias: unknown;
  today_market_events: unknown[];
  concentration_summary: unknown;
  active_regime: string | null;
  regime_weight_overrides_active: number;
  data_freshness?: {
    refreshed_at?: string | null;
    newest_fetched_at?: string | null;
    market_open?: boolean;
  };
  strong_buys: Recommendation[];
  buys: Recommendation[];
  sells: Recommendation[];
  strong_sells: Recommendation[];
};

export function TodayPicks({ universe: defaultUniverse = "nifty100_plus_csv" }: { universe?: string }) {
  const workflow = useRecommendationWorkflowStore();
  const universe = workflow.universe || defaultUniverse;
  const liveMode = workflow.liveMode;
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [data, setData] = useState<RecommendationsResponse | null>(null);
  const [lastRun, setLastRun] = useState<string | Date | null>(null);
  const [watchlistTickers, setWatchlistTickers] = useState<string[]>([]);

  // Show the spinner again when the universe prop changes (adjusting state
  // during render, so there's no extra render from an effect).
  const [prevUniverse, setPrevUniverse] = useState(universe);
  if (universe !== prevUniverse) {
    setPrevUniverse(universe);
    setLoading(true);
  }

  // Fetches picks; callers that need the spinner set `loading` first.
  const fetchData = useCallback(
    (opts?: { silent?: boolean }) => {
      setErrorMsg(null);
      return Promise.all([
        getRecommendations(universe, 2, false, "1d", true, undefined, liveMode) as Promise<RecommendationsResponse>,
        getWatchlist().catch(() => []) as Promise<WatchlistItem[]>,
      ])
        .then(([result, watchlist]) => {
          setData(result);
          setErrorMsg(null);
          const dataTs =
            result.data_freshness?.newest_fetched_at ||
            result.data_freshness?.refreshed_at ||
            new Date();
          setLastRun(dataTs);
          useRecommendationWorkflowStore.getState().setRecommendations(
            result as unknown as StoreRecommendationsPayload,
            { universe, minSignals: 2, source: "dashboard" },
          );

          const wlTickers: string[] = (watchlist || []).map((w) => w.ticker);
          setWatchlistTickers(wlTickers);

          // Alert for watchlist matches only on explicit/initial loads
          if (!opts?.silent) {
            const allPicks = [...(result.strong_buys || []), ...(result.buys || [])];
            const matches = allPicks.filter((p) => wlTickers.includes(p.ticker));
            if (matches.length > 0) {
              toast.success(`${matches.length} watchlist stock${matches.length > 1 ? "s" : ""} in Top Picks: ${matches.map((m) => m.ticker).join(", ")}`, {
                duration: 6000,
                icon: <Bell className="h-4 w-4" />,
              });
            }
          }
        })
        .catch((err) => {
          const msg = err instanceof Error ? err.message : "Failed to load top picks";
          setErrorMsg(msg);
          if (!opts?.silent) toast.error(msg);
        })
        .finally(() => setLoading(false));
    },
    [universe, liveMode],
  );

  useEffect(() => {
    fetchData();
  }, [fetchData]);

  useEffect(() => {
    const onRefreshed = () => {
      void fetchData({ silent: true });
    };
    window.addEventListener("aquapro:data-refreshed", onRefreshed);
    return () => window.removeEventListener("aquapro:data-refreshed", onRefreshed);
  }, [fetchData]);

  useVisibleInterval(() => {
    fetchData({ silent: true });
  }, liveMode ? 60_000 : null);

  const topPicks = data
    ? [...(data.strong_buys || []), ...(data.buys || [])].slice(0, 5)
    : [];
  const topSells = data
    ? [...(data.strong_sells || []), ...(data.sells || [])].slice(0, 3)
    : [];

  return (
    <>
      <Card className="py-0 border-border">
        <CardContent className="px-3 py-2.5">
          <div className="flex items-center justify-between mb-2">
            <div className="flex items-center gap-2">
              <div className="p-1.5 rounded-md bg-primary/10 text-primary border border-primary/20">
                <Sparkles className="h-4 w-4" />
              </div>
              <div>
                <h2 className="font-semibold text-base leading-tight">Today&apos;s Top Picks</h2>
                <p className="text-[11px] text-muted-foreground">
                  {lastRun
                    ? `Data ${formatISTTime(lastRun)} (${data?.data_freshness?.market_open ? "Live" : "EOD"})`
                    : "Loading..."} · {universe.toUpperCase()}
                  {data?.active_regime && (
                    <>
                      {" · "}
                      <span title={data.regime_weight_overrides_active > 0
                        ? `Recommender is using ${data.regime_weight_overrides_active} ${data.active_regime}-specific weight override(s)`
                        : `${data.active_regime} regime active. Visit Signal Performance to apply regime-specific weight overrides.`}>
                        <span className="font-medium">{data.active_regime}</span>
                        {data.regime_weight_overrides_active > 0 && (
                          <span className="text-purple-600 ml-1">⚡{data.regime_weight_overrides_active}</span>
                        )}
                      </span>
                    </>
                  )}
                </p>
              </div>
            </div>
            <div className="flex items-center gap-1.5 flex-wrap">
              <Link
                href="/recommendations"
                className={buttonVariants({ variant: "ghost", size: "sm" })}
              >
                Live Signals <ArrowRight className="h-3 w-3 ml-1" />
              </Link>
            </div>
          </div>

          {loading && !data && (
            <div className="space-y-1.5 py-1" aria-busy="true" aria-label="Loading top picks">
              {[0, 1, 2, 3, 4].map((rowIdx) => (
                <div
                  key={rowIdx}
                  className="flex items-center justify-between px-2.5 py-2 rounded-md border border-border/60 bg-muted/20 animate-pulse"
                >
                  <div className="flex items-center gap-2">
                    <div className="h-3.5 w-4 rounded bg-muted" />
                    <div className="h-4 w-24 rounded bg-muted" />
                    <div className="h-4 w-14 rounded bg-muted/80" />
                    <div className="h-4 w-20 rounded bg-muted/70 hidden sm:block" />
                  </div>
                  <div className="flex items-center gap-1.5">
                    <div className="h-6 w-12 rounded bg-muted" />
                    <div className="h-6 w-10 rounded bg-muted" />
                  </div>
                </div>
              ))}
            </div>
          )}

          {!loading && !data && errorMsg && (
            <div className="py-6 text-center space-y-2">
              <p className="text-xs text-rose-500">{errorMsg}</p>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-7 text-xs"
                onClick={() => {
                  setLoading(true);
                  void fetchData();
                }}
              >
                Retry Scan
              </Button>
            </div>
          )}

          {data && topPicks.length === 0 && (
            <div className="py-6 text-center">
              <p className="text-sm text-muted-foreground">
                No bullish BUY setups matched right now in {universe.toUpperCase()}.
              </p>
              <p className="text-xs text-muted-foreground mt-1">
                {topSells.length > 0
                  ? "See Exit & Caution Alerts below, or check Market Scan."
                  : "Try again later or check the Market Scan."}
              </p>
            </div>
          )}

          {data && topPicks.length > 0 && (
            <div className="space-y-1.5">
              <p className="text-[11px] font-semibold tracking-wider uppercase text-emerald-600 dark:text-emerald-400">
                Buy Opportunities
              </p>
              {topPicks.map((pick, i: number) => (
                <div
                  key={pick.ticker}
                  className="flex items-center justify-between px-2.5 py-1.5 rounded-md bg-emerald-500/[0.04] border border-emerald-500/20 hover:bg-emerald-500/[0.08] transition-colors"
                >
                  <div className="flex items-center gap-2 min-w-0">
                    <span className="text-xs font-semibold text-muted-foreground w-4">{i + 1}.</span>
                    <TrendingUp className="h-3.5 w-3.5 text-green-600 flex-shrink-0" />
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-1.5 flex-wrap text-xs">
                        <span className="font-semibold text-sm">{pick.ticker}</span>
                        <StockSourceBadges
                          inNifty100={pick.in_nifty100}
                          inCustomCsv={pick.in_custom_csv}
                          csvLists={pick.csv_lists}
                          inWatchlist={watchlistTickers.includes(pick.ticker)}
                        />
                        <span className="text-muted-foreground tabular-nums">₹{pick.price}</span>
                        <CanonicalSignalBadge direction={pick.direction} size="xs" />
                        <Badge variant="outline" className="h-4 px-1.5 text-[10px]">
                          {pick.success_probability}% odds
                        </Badge>
                        <StrategyTagPills tags={inferStrategyTags(pick.signals, pick.strategy_tags)} max={3} />
                        {pick.flow_confluence && pick.flow_confluence.total_checks > 0 && (
                          <Badge
                            variant="outline"
                            className={`h-4 px-1.5 text-[10px] font-mono ${
                              pick.flow_confluence.side === "BULL"
                                ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                                : pick.flow_confluence.side === "BEAR"
                                  ? "border-rose-500/40 bg-rose-500/10 text-rose-700 dark:text-rose-300"
                                  : "border-slate-400/40 text-muted-foreground"
                            }`}
                            title={`VWAP ₹${pick.flow_confluence.vwap ?? "-"} · POC ₹${pick.flow_confluence.poc ?? "-"} · Buy ${pick.flow_confluence.buy_pct ?? "-"}% · Book Imb ${pick.flow_confluence.book_imbalance_pct ?? "-"}%`}
                          >
                            Flow {pick.flow_confluence.label}
                          </Badge>
                        )}
                        {pick.order_block && (
                          <Badge
                            variant="outline"
                            className={`h-4 px-1.5 text-[10px] font-mono ${
                              pick.order_block.status === "IN_ZONE"
                                ? "border-emerald-500 bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                                : "border-sky-500/40 bg-sky-500/10 text-sky-700 dark:text-sky-300"
                            }`}
                            title={`${pick.order_block.bull ? "Bull" : "Bear"} OB ₹${pick.order_block.bot}–${pick.order_block.top} · OB SL ₹${pick.order_block.ob_sl ?? "-"}`}
                          >
                            {pick.order_block.bull ? "Bull" : "Bear"} OB {pick.order_block.status} Q{pick.order_block.quality}
                          </Badge>
                        )}
                      </div>
                    </div>
                  </div>
                  <div className="flex gap-1 shrink-0">
                    <Button
                      size="sm"
                      variant="ghost"
                      className="h-7 px-2 text-xs"
                      title="Open paper trade (simulated)"
                      onClick={async () => {
                        try {
                          await openPaperTrade({
                            ticker: pick.ticker,
                            source: "recommendation",
                            strategy: "Recommendation Engine (combined signals)",
                            signal: pick.direction,
                            score: pick.score,
                            confidence: pick.confidence,
                            success_probability: pick.success_probability,
                            triggered_signals: pick.signals,
                          });
                          toast.success(`${pick.ticker} tracked at ₹${pick.price}`, {
                            description: "Paper trade opened. Check P&L at 1/3/5/10 days on the Simulation page.",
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
                      <FlaskConical className="h-3 w-3 mr-1" /> Track
                    </Button>
                    <Link
                      href={`/analysis?ticker=${pick.ticker}`}
                      className={buttonVariants({ variant: "outline", size: "sm", className: "h-7 px-2 text-xs" })}
                    >
                      Analyze <ArrowRight className="h-3 w-3 ml-1" />
                    </Link>
                  </div>
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      {data && topSells.length > 0 && (
        <Card className="py-0 border-rose-200 dark:border-rose-900/70">
          <CardContent className="px-3 py-2.5">
            <div className="flex items-center justify-between mb-2">
              <div className="flex items-center gap-2">
                <div className="p-1 rounded-md bg-rose-100 dark:bg-rose-950/50">
                  <AlertTriangle className="h-4 w-4 text-rose-600 dark:text-rose-400" />
                </div>
                <div>
                  <h2 className="font-semibold text-sm leading-tight">Exit &amp; Caution Alerts</h2>
                  <p className="text-[11px] text-muted-foreground">
                    Bearish signals flagged to avoid or review exits · {universe.toUpperCase()}
                  </p>
                </div>
              </div>
              <Link
                href="/recommendations"
                className={buttonVariants({ variant: "ghost", size: "sm", className: "h-7 text-xs" })}
              >
                All Sells <ArrowRight className="h-3 w-3 ml-1" />
              </Link>
            </div>
            <div className="space-y-1.5">
              {topSells.map((pick) => (
                <div
                  key={pick.ticker}
                  className="flex items-center justify-between px-2.5 py-1.5 rounded-md bg-red-50/50 border border-red-100 dark:bg-red-950/20 dark:border-red-800/50"
                >
                  <div className="flex items-center gap-2 min-w-0">
                    <TrendingDown className="h-3.5 w-3.5 text-red-600 flex-shrink-0" />
                    <div className="flex items-center gap-1.5 flex-wrap text-xs">
                      <span className="font-semibold text-sm">{pick.ticker}</span>
                      <StockSourceBadges
                        inNifty100={pick.in_nifty100}
                        inCustomCsv={pick.in_custom_csv}
                        csvLists={pick.csv_lists}
                        inWatchlist={watchlistTickers.includes(pick.ticker)}
                      />
                      <span className="text-muted-foreground tabular-nums">₹{pick.price}</span>
                      <CanonicalSignalBadge direction={pick.direction} size="xs" />
                      <StrategyTagPills tags={inferStrategyTags(pick.signals, pick.strategy_tags)} max={2} />
                    </div>
                  </div>
                  <Link
                    href={`/analysis?ticker=${pick.ticker}`}
                    className={buttonVariants({ variant: "outline", size: "sm", className: "h-7 px-2 text-xs" })}
                  >
                    View
                  </Link>
                </div>
              ))}
            </div>
          </CardContent>
        </Card>
      )}
    </>
  );
}
