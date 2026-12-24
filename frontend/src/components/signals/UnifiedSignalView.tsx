"use client";

import { Fragment, useMemo, useState } from "react";
import dynamic from "next/dynamic";
import Link from "next/link";
import { openPaperTrade, stagePaperOrder } from "@/lib/api";
import type {
  CanonicalStrategyKey,
  RecommendationInterval,
  RecommendationItem,
  RecommendationSignal,
} from "@/lib/store";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

import { PositionSizeCalculator } from "@/components/PositionSizeCalculator";

const StockChartDialog = dynamic(
  () => import("@/components/charts/StockChartDialog").then((m) => m.StockChartDialog),
  { ssr: false, loading: () => <div className="h-[400px] animate-pulse rounded-md bg-muted" /> },
);
import { errorMessage } from "@/lib/utils";
import { toast } from "sonner";
import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  ArrowUpRight,
  BarChart3,
  Calculator,
  CandlestickChart,
  ChevronDown,
  ChevronRight,
  Clock,
  FileSpreadsheet,
  FlaskConical,
  Layers,
  Newspaper,
  Radar,
  Radio,
  Search,
  Star,
  Target,
  TrendingDown,
  TrendingUp,
  Volume2,
  Zap,
  type LucideIcon,
} from "lucide-react";

export interface CanonicalStrategyMeta {
  key: CanonicalStrategyKey;
  label: string;
  shortLabel: string;
  description: string;
  howItWorks: string;
  icon: LucideIcon;
  pillClass: string;
}

export const CANONICAL_STRATEGIES: Record<CanonicalStrategyKey, CanonicalStrategyMeta> = {
  breakout: {
    key: "breakout",
    label: "20-Bar Breakout",
    shortLabel: "Breakout",
    description: "Price breaking above 20-bar resistance (or below support) with momentum.",
    howItWorks:
      "Triggers when price pushes past its 20-bar high (bullish) or 20-bar low (bearish). Highest historical edge (+3.0 weight) when confirmed by 1.5x+ volume.",
    icon: TrendingUp,
    pillClass:
      "border-emerald-500/35 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
  },
  volume: {
    key: "volume",
    label: "Volume Surge",
    shortLabel: "Volume",
    description: "Institutional participation with 2x+ average 20-bar trading volume.",
    howItWorks:
      "Detects unusual 2.0x+ volume spikes compared to the 20-bar average, scored bullish on up-candles and bearish on distribution down-candles.",
    icon: Volume2,
    pillClass:
      "border-sky-500/35 bg-sky-500/10 text-sky-700 dark:text-sky-300",
  },
  sr_bounce: {
    key: "sr_bounce",
    label: "Support & Reversal",
    shortLabel: "Support / RSI",
    description: "Bounce near 60-bar support / oversold RSI, or rejection near resistance.",
    howItWorks:
      "Identifies stocks trading within 2% of major 60-bar support/resistance levels or showing extreme RSI (<30 oversold / >70 overbought).",
    icon: Target,
    pillClass:
      "border-violet-500/35 bg-violet-500/10 text-violet-700 dark:text-violet-300",
  },
  gap: {
    key: "gap",
    label: "Opening Gap",
    shortLabel: "Gap",
    description: "2%+ opening gap continuations, gap-fill reversals, or fade warnings.",
    howItWorks:
      "Measures 2%+ opening gaps against previous close. Filled gaps and gap-down reversals add bullish conviction; overextended unfilled gaps flag fade risk.",
    icon: ArrowUpRight,
    pillClass:
      "border-amber-500/35 bg-amber-500/10 text-amber-700 dark:text-amber-300",
  },
  trend: {
    key: "trend",
    label: "Trend Alignment",
    shortLabel: "Trend",
    description: "50/200 SMA alignment and 20>50>200 Golden Stack positional trend.",
    howItWorks:
      "Confirms multi-month trend structure when price stacks cleanly above (or below) the 50-day and 200-day moving averages.",
    icon: Layers,
    pillClass:
      "border-indigo-500/35 bg-indigo-500/10 text-indigo-700 dark:text-indigo-300",
  },
  seasonal: {
    key: "seasonal",
    label: "Seasonality & Flow",
    shortLabel: "Seasonal / Flow",
    description: "Historical monthly seasonality combined with FII/DII institutional flow.",
    howItWorks:
      "Blends historical calendar-month tendencies with live FII/DII net institutional cash flow bias.",
    icon: BarChart3,
    pillClass:
      "border-teal-500/35 bg-teal-500/10 text-teal-700 dark:text-teal-300",
  },
  dhan_catalyst: {
    key: "dhan_catalyst",
    label: "Dhan Catalyst & Movers",
    shortLabel: "Dhan Intel",
    description: "DhanHQ v2 Sentiment News, NSE Movers, F&O OI Buildup, 24-Tech & ROE Quality.",
    howItWorks:
      "Combines live Dhan sentiment-tagged news headlines (+1.5 boost / -1.75 risk veto), NSE Top Gainers & Volume Shockers, F&O OI buildup, 24-indicator consensus (with Pivot R1/S1 price calibration), and Company ROE + institutional shareholding quality.",
    icon: Zap,
    pillClass:
      "border-orange-500/40 bg-orange-500/10 text-orange-700 dark:text-orange-300",
  },
  cas_auction: {
    key: "cas_auction",
    label: "CAS Auction & BTST",
    shortLabel: "CAS / BTST",
    description: "3:15–3:30 PM IST Closing Auction Order-Book Imbalance & Next-Open Prediction.",
    howItWorks:
      "Streams NSE Closing Auction Session 5-level bid/ask depth and Indicative Equilibrium Price (IEP). Heavy buy/sell order-book imbalance (>=1.35x) generates BTST next-morning gap-up or distribution alerts.",
    icon: Radio,
    pillClass:
      "border-fuchsia-500/40 bg-fuchsia-500/10 text-fuchsia-700 dark:text-fuchsia-300",
  },
};

export const CANONICAL_STRATEGY_ORDER: CanonicalStrategyKey[] = [
  "breakout",
  "volume",
  "sr_bounce",
  "gap",
  "trend",
  "seasonal",
  "dhan_catalyst",
  "cas_auction",
];

export function inferStrategyTags(
  signals?: ReadonlyArray<{ type?: string } | string> | null,
  existing?: ReadonlyArray<CanonicalStrategyKey> | null,
): CanonicalStrategyKey[] {
  if (existing && existing.length > 0) {
    return CANONICAL_STRATEGY_ORDER.filter((k) => existing.includes(k));
  }
  const found = new Set<CanonicalStrategyKey>();
  for (const raw of signals || []) {
    const t = typeof raw === "string" ? raw : String(raw?.type || "");
    const lower = t.toLowerCase();
    if (lower.startsWith("cas auction") || lower.includes("btst")) {
      found.add("cas_auction");
    } else if (lower.startsWith("dhan ")) {
      found.add("dhan_catalyst");
      if (lower.includes("volume shocker")) found.add("volume");
      if (lower.includes("24-tech")) found.add("trend");
    } else if (lower.includes("breakout") || lower.includes("breakdown")) {
      found.add("breakout");
      if (lower.includes("volume confirmed")) found.add("volume");
    } else if (lower.includes("volume")) {
      found.add("volume");
    } else if (lower.startsWith("gap ") || lower === "gap") {
      found.add("gap");
      if (lower.includes("reversal")) found.add("sr_bounce");
    } else if (
      lower.includes("support") ||
      lower.includes("resistance") ||
      lower.includes("rsi") ||
      lower.includes("sr_bounce")
    ) {
      found.add("sr_bounce");
    } else if (
      lower.includes("uptrend") ||
      lower.includes("downtrend") ||
      lower.includes("golden stack") ||
      lower.includes("sma")
    ) {
      found.add("trend");
    } else if (lower.includes("cyclical") || lower.includes("fii/dii") || lower.includes("seasonal")) {
      found.add("seasonal");
    }
  }
  return CANONICAL_STRATEGY_ORDER.filter((k) => found.has(k));
}

export function normalizeCanonicalDirection(
  raw?: string | null,
): "STRONG BUY" | "BUY" | "NEUTRAL" | "SELL" | "STRONG SELL" {
  const s = (raw || "").trim().toUpperCase();
  if (s === "STRONG BUY" || s === "STRONG_BUY") return "STRONG BUY";
  if (s === "BUY" || s === "LONG" || s === "UP" || s === "BULLISH") return "BUY";
  if (s === "STRONG SELL" || s === "STRONG_SELL") return "STRONG SELL";
  if (s === "SELL" || s === "SHORT" || s === "DOWN" || s === "BEARISH") return "SELL";
  return "NEUTRAL";
}

export function CanonicalSignalBadge({
  direction,
  size = "sm",
}: {
  direction?: string | null;
  size?: "xs" | "sm";
}) {
  const norm = normalizeCanonicalDirection(direction);
  const sizeCls = size === "xs" ? "text-[10px] px-1.5 py-0 h-5" : "text-[11px] px-2 py-0.5";

  if (norm === "STRONG BUY") {
    return (
      <Badge
        variant="outline"
        className={`font-semibold tracking-tight border-emerald-500/50 bg-emerald-500/15 text-emerald-800 dark:text-emerald-300 ${sizeCls}`}
      >
        <TrendingUp className="h-3 w-3 mr-1 shrink-0" />
        STRONG BUY
      </Badge>
    );
  }
  if (norm === "BUY") {
    return (
      <Badge
        variant="outline"
        className={`font-semibold tracking-tight border-emerald-500/35 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300 ${sizeCls}`}
      >
        <TrendingUp className="h-3 w-3 mr-1 shrink-0" />
        BUY
      </Badge>
    );
  }
  if (norm === "STRONG SELL") {
    return (
      <Badge
        variant="outline"
        className={`font-semibold tracking-tight border-rose-500/50 bg-rose-500/15 text-rose-800 dark:text-rose-300 ${sizeCls}`}
      >
        <TrendingDown className="h-3 w-3 mr-1 shrink-0" />
        STRONG SELL
      </Badge>
    );
  }
  if (norm === "SELL") {
    return (
      <Badge
        variant="outline"
        className={`font-semibold tracking-tight border-rose-500/35 bg-rose-500/10 text-rose-700 dark:text-rose-300 ${sizeCls}`}
      >
        <TrendingDown className="h-3 w-3 mr-1 shrink-0" />
        SELL
      </Badge>
    );
  }
  return (
    <Badge
      variant="outline"
      className={`font-medium tracking-tight border-border bg-muted/60 text-muted-foreground ${sizeCls}`}
    >
      HOLD / WATCH
    </Badge>
  );
}

export function ConvictionMeter({
  confidence,
  probability,
  score,
}: {
  confidence?: string | null;
  probability?: number | null;
  score?: number | null;
}) {
  const conf = (confidence || "LOW").toUpperCase();
  const prob = probability != null && probability > 0 ? Math.round(probability) : 50;
  const barWidth = Math.max(18, Math.min(100, Math.round(((prob - 45) / 40) * 100)));
  const tone =
    conf === "HIGH" || prob >= 70
      ? {
          label: "High",
          text: "text-emerald-700 dark:text-emerald-300",
          bar: "bg-emerald-500",
        }
      : conf === "MEDIUM" || prob >= 60
        ? {
            label: "Medium",
            text: "text-amber-700 dark:text-amber-300",
            bar: "bg-amber-500",
          }
        : {
            label: "Watch",
            text: "text-muted-foreground",
            bar: "bg-slate-400 dark:bg-slate-500",
          };

  return (
    <div
      className="min-w-[96px] space-y-1"
      title={`Conviction: ${conf}${score != null ? ` · Raw Score ${score >= 0 ? "+" : ""}${score}` : ""} · Est. Win Odds ${prob}%`}
    >
      <div className="flex items-center justify-between gap-1.5 text-xs">
        <span className={`font-semibold ${tone.text}`}>{tone.label}</span>
        <span className="font-mono text-[11px] text-muted-foreground tabular-nums">{prob}%</span>
      </div>
      <div className="h-1.5 w-full rounded-full bg-muted overflow-hidden">
        <div className={`h-full rounded-full ${tone.bar}`} style={{ width: `${barWidth}%` }} />
      </div>
    </div>
  );
}

export function StrategyTagPills({
  tags,
  max = 4,
}: {
  tags: CanonicalStrategyKey[];
  max?: number;
}) {
  if (!tags || tags.length === 0) {
    return <span className="text-xs text-muted-foreground">No active trigger</span>;
  }
  const visible = tags.slice(0, max);
  const extra = tags.length - visible.length;

  return (
    <div className="flex flex-wrap items-center gap-1">
      {visible.map((k) => {
        const meta = CANONICAL_STRATEGIES[k];
        if (!meta) return null;
        return (
          <Badge
            key={k}
            variant="outline"
            className={`text-[10px] px-1.5 py-0 h-5 font-medium ${meta.pillClass}`}
            title={meta.description}
          >
            {meta.shortLabel}
          </Badge>
        );
      })}
      {extra > 0 && (
        <Badge variant="outline" className="text-[10px] px-1.5 py-0 h-5 text-muted-foreground">
          +{extra}
        </Badge>
      )}
    </div>
  );
}

export function StockSourceBadges({
  inNifty100,
  inCustomCsv,
  csvLists,
  inWatchlist,
}: {
  inNifty100?: boolean;
  inCustomCsv?: boolean;
  csvLists?: string[];
  inWatchlist?: boolean;
}) {
  return (
    <div className="inline-flex flex-wrap items-center gap-1">
      {inCustomCsv && (
        <Badge
          variant="outline"
          className="h-4 px-1.5 text-[10px] border-cyan-500/45 bg-cyan-500/10 text-cyan-700 dark:text-cyan-300 font-medium"
          title={csvLists && csvLists.length > 0 ? `In CSV list: ${csvLists.join(", ")}` : "In your added CSV list"}
        >
          <FileSpreadsheet className="h-2.5 w-2.5 mr-0.5" />
          {csvLists && csvLists.length === 1 ? csvLists[0] : "My CSV"}
        </Badge>
      )}
      {inNifty100 && (
        <Badge
          variant="outline"
          className="h-4 px-1.5 text-[10px] border-border bg-muted/50 text-muted-foreground"
        >
          N100
        </Badge>
      )}
      {inWatchlist && (
        <Badge
          variant="outline"
          className="h-4 px-1 text-[10px] border-amber-400/50 bg-amber-500/10 text-amber-700 dark:text-amber-300"
          title="On your Watchlist"
        >
          <Star className="h-2.5 w-2.5 fill-current" />
        </Badge>
      )}
    </div>
  );
}

function summarizePlainly(rec: RecommendationItem): string {
  if (rec.plain_summary) return rec.plain_summary;
  const sigs = rec.signals || [];
  if (sigs.length === 0) return "No multi-strategy trigger on latest candle — neutral watch.";
  return sigs
    .slice(0, 3)
    .map((s: RecommendationSignal) => (s.value && s.value.length <= 32 ? `${s.type} (${s.value})` : s.type))
    .join(" · ");
}

type SortKey = "score" | "ticker" | "price" | "change_pct" | "probability";

interface UnifiedSignalTableProps {
  items: RecommendationItem[];
  watchlistTickers?: string[];
  defaultInterval?: RecommendationInterval;
  emptyTitle?: string;
  emptyDescription?: string;
  compact?: boolean;
}

export function UnifiedSignalTable({
  items,
  watchlistTickers = [],
  defaultInterval = "1d",
  emptyTitle = "No signals match your current filters",
  emptyDescription = "Try switching strategy or direction filters, or add symbols to your CSV list.",
  compact = false,
}: UnifiedSignalTableProps) {
  const [expandedTicker, setExpandedTicker] = useState<string | null>(null);
  const [sortKey, setSortKey] = useState<SortKey>("score");
  const [sortDir, setSortDir] = useState<"asc" | "desc">("desc");
  const [chartItem, setChartItem] = useState<RecommendationItem | null>(null);
  const [sizeItem, setSizeItem] = useState<RecommendationItem | null>(null);
  const [trackingTicker, setTrackingTicker] = useState<string | null>(null);

  const wlSet = useMemo(() => new Set(watchlistTickers.map((t) => t.toUpperCase())), [watchlistTickers]);

  const sortedItems = useMemo(() => {
    const arr = [...items];
    const cmpNullLast = (av: number | null | undefined, bv: number | null | undefined, desc: boolean) => {
      const aOk = av != null && Number.isFinite(av);
      const bOk = bv != null && Number.isFinite(bv);
      if (!aOk && !bOk) return 0;
      if (!aOk) return 1;
      if (!bOk) return -1;
      return desc ? (bv as number) - (av as number) : (av as number) - (bv as number);
    };
    arr.sort((a, b) => {
      if (sortKey === "ticker") {
        const cmp = a.ticker.localeCompare(b.ticker);
        return sortDir === "asc" ? cmp : -cmp;
      }
      if (sortKey === "price") return cmpNullLast(a.price, b.price, sortDir === "desc");
      if (sortKey === "change_pct") return cmpNullLast(a.change_pct, b.change_pct, sortDir === "desc");
      if (sortKey === "probability") return cmpNullLast(a.success_probability, b.success_probability, sortDir === "desc");
      return cmpNullLast(Math.abs(a.score ?? 0), Math.abs(b.score ?? 0), sortDir === "desc");
    });
    return arr;
  }, [items, sortKey, sortDir]);

  const toggleSort = (key: SortKey) => {
    if (sortKey === key) {
      setSortDir((d) => (d === "desc" ? "asc" : "desc"));
    } else {
      setSortKey(key);
      setSortDir(key === "ticker" ? "asc" : "desc");
    }
  };

  const renderSortIcon = (key: SortKey) => {
    if (sortKey !== key) return <ArrowUpDown className="h-3 w-3 opacity-40" />;
    return sortDir === "asc" ? <ArrowUp className="h-3 w-3 text-primary" /> : <ArrowDown className="h-3 w-3 text-primary" />;
  };

  const handleTrackPaper = async (rec: RecommendationItem) => {
    const recDir = String(rec.direction || "");
    if (!recDir || recDir === "NEUTRAL" || recDir === "WAIT_PULLBACK" || recDir === "AVOID_KNIFE") {
      toast.info(`Skipped ${rec.ticker}: signal is ${recDir || "NEUTRAL"}`);
      return;
    }
    const iv = (rec.interval || defaultInterval) as RecommendationInterval;
    setTrackingTicker(rec.ticker);
    try {
      const tp = rec.trade_plan;
      const sigLabel = rec.direction;
      const planNote = tp
        ? `[${iv.toUpperCase()} ${rec.bar_status || "CLOSED"}] Entry ₹${tp.entry_limit} · SL ₹${tp.stop_loss} · T1 ₹${tp.target_1}${tp.target_2 != null ? ` · T2 ₹${tp.target_2}` : ""}`
        : undefined;
      await openPaperTrade({
        ticker: rec.ticker,
        source: "recommendation",
        strategy: `Unified Signal (${iv.toUpperCase()})`,
        signal: sigLabel,
        timeframe: iv,
        score: rec.score,
        confidence: rec.confidence,
        success_probability: rec.success_probability,
        triggered_signals: rec.signals,
        stop_loss: tp?.stop_loss,
        target_1: tp?.target_1,
        target_2: tp?.target_2,
        notes: planNote,
      });
      toast.success(`Paper trade opened: ${rec.ticker} (${iv.toUpperCase()}) @ ₹${rec.price}`, {
        description: "Tracked across +1, +5, +15, and +30 trading days in Simulation.",
      });
    } catch (e) {
      toast.error(errorMessage(e, "Failed to open paper trade"));
    } finally {
      setTrackingTicker(null);
    }
  };

  const handleQueueNextOpen = async (rec: RecommendationItem) => {
    const recDir = String(rec.direction || "");
    if (!recDir || recDir === "NEUTRAL" || recDir === "AVOID_KNIFE") {
      toast.info(`Cannot queue ${rec.ticker}: signal is ${recDir || "NEUTRAL"}`);
      return;
    }
    const iv = (rec.interval || defaultInterval) as RecommendationInterval;
    setTrackingTicker(rec.ticker);
    try {
      const tp = rec.trade_plan;
      const entry = tp?.entry_limit ?? rec.price;
      const qty = entry > 0 ? Math.max(1, Math.floor(50000 / entry)) : 1;
      await stagePaperOrder({
        ticker: rec.ticker,
        horizon: rec.horizon === "LONG_TERM" ? "LONG_TERM" : "SHORT_TERM",
        order_type: "LIMIT",
        limit_price: entry,
        quantity: qty,
        stop_loss: tp?.stop_loss,
        target_price: tp?.target_1,
        source: "recommendation",
        notes: `${iv.toUpperCase()} ${rec.setup_type || rec.direction}`,
      });
      toast.success(`Queued ${rec.ticker} (${qty} sh) paper limit @ ₹${entry} for next open`);
    } catch (e) {
      toast.error(errorMessage(e, "Failed to queue paper order"));
    } finally {
      setTrackingTicker(null);
    }
  };

  if (sortedItems.length === 0) {
    return (
      <Card className="border-dashed">
        <CardContent className="py-10 text-center space-y-1.5">
          <p className="text-sm font-medium">{emptyTitle}</p>
          <p className="text-xs text-muted-foreground max-w-md mx-auto">{emptyDescription}</p>
        </CardContent>
      </Card>
    );
  }

  const chartInterval = (chartItem?.interval || defaultInterval) as RecommendationInterval;

  return (
    <>
      <div className="rounded-xl border border-border bg-card overflow-hidden shadow-xs">
        <div className="overflow-x-auto">
          <Table>
            <TableHeader>
              <TableRow className="bg-muted/35 hover:bg-muted/35">
                <TableHead className="w-8 px-2" />
                <TableHead>
                  <button
                    type="button"
                    onClick={() => toggleSort("ticker")}
                    className="inline-flex items-center gap-1 text-xs font-semibold hover:text-foreground"
                  >
                    Stock &amp; List {renderSortIcon("ticker")}
                  </button>
                </TableHead>
                <TableHead className="text-right">
                  <div className="inline-flex items-center justify-end gap-1.5 ml-auto">
                    <button
                      type="button"
                      onClick={() => toggleSort("price")}
                      className="inline-flex items-center gap-0.5 text-xs font-semibold hover:text-foreground"
                    >
                      Price {renderSortIcon("price")}
                    </button>
                    <button
                      type="button"
                      onClick={() => toggleSort("change_pct")}
                      className="inline-flex items-center gap-0.5 text-[10px] font-mono text-muted-foreground hover:text-foreground"
                    >
                      1D% {renderSortIcon("change_pct")}
                    </button>
                  </div>
                </TableHead>
                <TableHead>
                  <button
                    type="button"
                    onClick={() => toggleSort("score")}
                    className="inline-flex items-center gap-1 text-xs font-semibold hover:text-foreground"
                  >
                    Signal {renderSortIcon("score")}
                  </button>
                </TableHead>
                <TableHead>
                  <button
                    type="button"
                    onClick={() => toggleSort("probability")}
                    className="inline-flex items-center gap-1 text-xs font-semibold hover:text-foreground"
                  >
                    Conviction {renderSortIcon("probability")}
                  </button>
                </TableHead>
                <TableHead className="min-w-[220px]">
                  <span className="text-xs font-semibold">Strategies Triggered</span>
                </TableHead>
                {!compact && (
                  <TableHead className="min-w-[195px]">
                    <span className="text-xs font-semibold">Trade Plan (ATR)</span>
                  </TableHead>
                )}
                <TableHead className="text-right">
                  <span className="text-xs font-semibold">Actions</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {sortedItems.map((rec) => {
                const isOpen = expandedTicker === rec.ticker;
                const tags = inferStrategyTags(rec.signals, rec.strategy_tags);
                const tp = rec.trade_plan;
                const ivLabel = (rec.interval || defaultInterval || "1d").toUpperCase();

                return (
                  <Fragment key={`${rec.ticker}-${ivLabel}`}>
                    <TableRow
                      className="cursor-pointer hover:bg-muted/30 transition-colors"
                      onClick={() => setExpandedTicker(isOpen ? null : rec.ticker)}
                    >
                      <TableCell className="px-2 text-muted-foreground">
                        {isOpen ? (
                          <ChevronDown className="h-3.5 w-3.5" />
                        ) : (
                          <ChevronRight className="h-3.5 w-3.5" />
                        )}
                      </TableCell>
                      <TableCell>
                        <div className="space-y-0.5">
                          <div className="flex items-center gap-1.5 flex-wrap">
                            <span className="font-semibold text-sm tracking-tight">{rec.ticker}</span>
                            <StockSourceBadges
                              inNifty100={rec.in_nifty100}
                              inCustomCsv={rec.in_custom_csv}
                              csvLists={rec.csv_lists}
                              inWatchlist={wlSet.has(rec.ticker.toUpperCase())}
                            />
                            {rec.bar_status === "FORMING" && ivLabel !== "1D" && (
                              <Badge
                                variant="outline"
                                className="h-4 px-1 text-[9px] font-mono border-amber-500/50 text-amber-600 dark:text-amber-400"
                                title="Live forming intraday bar"
                              >
                                LIVE BAR
                              </Badge>
                            )}
                            {rec.dhan_intel?.btst_signal === "BULLISH_BTST" && (
                              <Badge
                                variant="outline"
                                className="h-4 px-1.5 text-[9px] font-semibold border-fuchsia-500/50 bg-fuchsia-500/10 text-fuchsia-700 dark:text-fuchsia-300"
                                title={`CAS Closing Auction Buy/Sell ${rec.dhan_intel.cas_buy_sell_ratio ?? "—"}x${rec.dhan_intel.cas_iep ? ` · IEP ₹${rec.dhan_intel.cas_iep}` : ""}`}
                              >
                                BTST+
                              </Badge>
                            )}
                            {rec.dhan_intel?.btst_signal === "BEARISH_CLOSE" && (
                              <Badge
                                variant="outline"
                                className="h-4 px-1.5 text-[9px] font-semibold border-rose-500/50 bg-rose-500/10 text-rose-700 dark:text-rose-300"
                                title={`CAS Closing Auction Sell Pressure (${rec.dhan_intel.cas_buy_sell_ratio ?? "—"}x)`}
                              >
                                CAS SELL
                              </Badge>
                            )}
                            {rec.dhan_intel?.news_sentiment === "POSITIVE" && (
                              <Badge
                                variant="outline"
                                className="h-4 px-1 text-[9px] border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                                title={rec.dhan_intel.latest_headline || "Positive Dhan news catalyst"}
                              >
                                <Newspaper className="h-2.5 w-2.5 mr-0.5" />
                                News+
                              </Badge>
                            )}
                            {rec.dhan_intel?.news_sentiment === "NEGATIVE" && (
                              <Badge
                                variant="outline"
                                className="h-4 px-1 text-[9px] border-rose-500/40 bg-rose-500/10 text-rose-700 dark:text-rose-300"
                                title={rec.dhan_intel.latest_headline || "Negative Dhan news risk"}
                              >
                                <Newspaper className="h-2.5 w-2.5 mr-0.5" />
                                News-
                              </Badge>
                            )}
                          </div>
                          {rec.sector && (
                            <p className="text-[11px] text-muted-foreground">{rec.sector}</p>
                          )}
                        </div>
                      </TableCell>

                      <TableCell className="text-right tabular-nums">
                        <div className="font-semibold text-sm">
                          {rec.price != null && Number.isFinite(rec.price)
                            ? `₹${rec.price.toLocaleString("en-IN")}`
                            : "—"}
                        </div>
                        <div
                          className={`text-[11px] font-medium ${
                            (rec.change_pct ?? 0) >= 0
                              ? "text-emerald-600 dark:text-emerald-400"
                              : "text-rose-600 dark:text-rose-400"
                          }`}
                        >
                          {rec.change_pct != null && Number.isFinite(rec.change_pct)
                            ? `${rec.change_pct >= 0 ? "+" : ""}${rec.change_pct}%`
                            : "—"}
                        </div>
                      </TableCell>

                      <TableCell>
                        <div className="space-y-0.5">
                          <CanonicalSignalBadge direction={rec.direction} />
                          <div className="text-[10px] text-muted-foreground font-mono">
                            {ivLabel} · Score {rec.score >= 0 ? "+" : ""}
                            {rec.score}
                          </div>
                          {rec.swing_forecast?.prob_up_10d != null && (
                            <div
                              className={`text-[10px] font-mono font-semibold flex items-center gap-1 flex-wrap ${
                                rec.swing_forecast.prob_up_10d >= 56
                                  ? "text-emerald-600 dark:text-emerald-400"
                                  : rec.swing_forecast.prob_up_10d <= 44
                                    ? "text-rose-600 dark:text-rose-400"
                                    : "text-muted-foreground"
                              }`}
                              title={rec.swing_forecast.advance_signal || "Walk-forward 10D move probability"}
                            >
                              <span>
                                10D {rec.swing_forecast.prob_up_10d >= 50 ? `UP ${rec.swing_forecast.prob_up_10d}%` : `DN ${100 - rec.swing_forecast.prob_up_10d}%`}
                                {rec.swing_forecast.hmm_state ? ` · ${rec.swing_forecast.hmm_state.slice(0, 5)}` : ""}
                              </span>
                              {rec.swing_forecast.conviction_tier?.includes("HIGH CONVICTION") && (
                                <span
                                  className={`rounded px-1 py-0 text-[9px] font-bold border ${
                                    rec.swing_forecast.conviction_tier.includes("UP")
                                      ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                                      : "border-rose-500/40 bg-rose-500/15 text-rose-700 dark:text-rose-300"
                                  }`}
                                >
                                  {rec.swing_forecast.conviction_tier.includes("UP") ? "HIGH CONV" : "HIGH RISK"}
                                </span>
                              )}
                            </div>
                          )}
                        </div>
                      </TableCell>

                      <TableCell>
                        <ConvictionMeter
                          confidence={rec.confidence}
                          probability={rec.success_probability}
                          score={rec.score}
                        />
                      </TableCell>

                      <TableCell>
                        <div className="space-y-1 max-w-md">
                          <StrategyTagPills tags={tags} />
                          {(rec.order_block ||
                            (rec.flow_confluence && rec.flow_confluence.total_checks > 0) ||
                            (rec.swing_forecast && rec.swing_forecast.early_drivers && rec.swing_forecast.early_drivers.length > 0)) && (
                            <div className="flex flex-wrap items-center gap-1">
                              {rec.swing_forecast?.early_drivers?.slice(0, 3).map((drv) => (
                                <Badge
                                  key={drv}
                                  variant="outline"
                                  className={`h-4 px-1.5 text-[10px] font-mono ${
                                    drv.includes("Bear") || drv.includes("Dist") || drv.includes("Laggard")
                                      ? "border-rose-500/40 bg-rose-500/10 text-rose-700 dark:text-rose-300"
                                      : "border-primary/40 bg-primary/10 text-primary"
                                  }`}
                                >
                                  {drv}
                                </Badge>
                              ))}
                              {rec.order_block && (
                                <Badge
                                  variant="outline"
                                  className={`h-4 px-1.5 text-[10px] font-mono ${
                                    rec.order_block.status === "IN_ZONE"
                                      ? "border-emerald-500 bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                                      : rec.order_block.bull
                                        ? "border-sky-500/40 bg-sky-500/10 text-sky-700 dark:text-sky-300"
                                        : "border-rose-500/40 bg-rose-500/10 text-rose-700 dark:text-rose-300"
                                  }`}
                                  title={`${rec.order_block.bull ? "Bull" : "Bear"} OB ₹${rec.order_block.bot}–${rec.order_block.top} · OB SL ₹${rec.order_block.ob_sl ?? "-"}`}
                                >
                                  {rec.order_block.bull ? "Bull" : "Bear"} OB ₹{rec.order_block.bot}–{rec.order_block.top} · {rec.order_block.status} · Q{rec.order_block.quality}
                                </Badge>
                              )}
                              {rec.flow_confluence && rec.flow_confluence.total_checks > 0 && (
                                <Badge
                                  variant="outline"
                                  className={`h-4 px-1.5 text-[10px] font-mono ${
                                    rec.flow_confluence.side === "BULL"
                                      ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                                      : rec.flow_confluence.side === "BEAR"
                                        ? "border-rose-500/40 bg-rose-500/10 text-rose-700 dark:text-rose-300"
                                        : "border-slate-400/40 text-muted-foreground"
                                  }`}
                                  title={`VWAP ₹${rec.flow_confluence.vwap ?? "-"} · POC ₹${rec.flow_confluence.poc ?? "-"} · Buy ${rec.flow_confluence.buy_pct ?? "-"}% · Book Imb ${rec.flow_confluence.book_imbalance_pct ?? "-"}%`}
                                >
                                  Flow {rec.flow_confluence.label}
                                  {rec.flow_confluence.strength_score != null ? ` · ${rec.flow_confluence.strength_score}` : ""}
                                </Badge>
                              )}
                            </div>
                          )}
                          <p className="text-[11px] text-muted-foreground line-clamp-1">
                            {summarizePlainly(rec)}
                          </p>
                        </div>
                      </TableCell>

                      {!compact && (
                        <TableCell>
                          {tp ? (
                            <div className="text-[11px] font-mono tabular-nums space-y-0.5">
                              <div>
                                <span className="text-muted-foreground">Entry:</span>{" "}
                                <span className="font-semibold">₹{tp.entry_limit}</span>
                              </div>
                              <div className="flex items-center gap-2">
                                <span className="text-rose-600 dark:text-rose-400">
                                  SL ₹{tp.stop_loss}
                                </span>
                                <span className="text-emerald-600 dark:text-emerald-400">
                                  T1 ₹{tp.target_1}
                                </span>
                              </div>
                              {tp.ob_stop_loss != null && (
                                <div className="text-[10px] text-amber-600 dark:text-amber-400">
                                  OB SL ₹{tp.ob_stop_loss}
                                </div>
                              )}
                              {rec.dhan_intel?.predicted_next_open != null && (
                                <div
                                  className="text-[10px] text-primary font-medium"
                                  title={rec.dhan_intel.prediction_basis || "Projected next session opening price"}
                                >
                                  Est Open: ₹{rec.dhan_intel.predicted_next_open}
                                </div>
                              )}
                            </div>
                          ) : (
                            <span className="text-xs text-muted-foreground">—</span>
                          )}
                        </TableCell>
                      )}

                      <TableCell
                        className="text-right"
                        onClick={(e) => {
                          e.stopPropagation();
                        }}
                      >
                        <div className="inline-flex items-center justify-end gap-1">
                          <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            className="h-7 px-2 text-xs gap-1"
                            title="Inspect interactive 2H / 4H / 1D candlestick chart with Entry/SL/Target lines"
                            onClick={() => setChartItem(rec)}
                          >
                            <CandlestickChart className="h-3.5 w-3.5" />
                            Chart
                          </Button>
                          <Button
                            type="button"
                            variant="outline"
                            size="icon-sm"
                            className="h-7 w-7"
                            title="Calculate position size from ATR stop & capital risk %"
                            aria-label={`Calculate position size for ${rec.ticker}`}
                            onClick={() => setSizeItem(rec)}
                          >
                            <Calculator className="h-3.5 w-3.5" />
                          </Button>
                          <Link
                            href={`/predictor?symbol=${encodeURIComponent(rec.ticker)}`}
                            title="Open 5D / 10D / 20D Cash Swing Move Predictor"
                            className={buttonVariants({
                              variant: "outline",
                              size: "sm",
                              className: "h-7 px-2 text-xs gap-1 border-primary/35 text-primary hover:bg-primary/10",
                            })}
                          >
                            <Radar className="h-3.5 w-3.5" />
                            Predict
                          </Link>
                          <Button
                            type="button"
                            variant="secondary"
                            size="sm"
                            className="h-7 px-2 text-xs gap-1"
                            disabled={trackingTicker === rec.ticker}
                            title="Open virtual paper trade at current price (₹0 risk)"
                            onClick={() => void handleTrackPaper(rec)}
                          >
                            <FlaskConical className="h-3.5 w-3.5" />
                            Paper
                          </Button>
                          {!compact && (
                            <Link
                              href={`/analysis?ticker=${encodeURIComponent(rec.ticker)}`}
                              title="Run 10-agent AI Deep Analysis on this stock"
                              className={buttonVariants({
                                variant: "ghost",
                                size: "sm",
                                className: "h-7 px-2 text-xs gap-1",
                              })}
                            >
                              <Search className="h-3.5 w-3.5" />
                              AI
                            </Link>
                          )}
                        </div>
                      </TableCell>
                    </TableRow>

                    {isOpen && (
                      <TableRow className="bg-muted/20 hover:bg-muted/20">
                        <TableCell colSpan={compact ? 7 : 8} className="p-3.5 whitespace-normal">
                          <div className="grid grid-cols-1 lg:grid-cols-12 gap-3 text-xs">
                            <div className="lg:col-span-7 space-y-2">
                              <div className="flex flex-wrap items-center justify-between gap-2">
                                <p className="font-semibold text-foreground">
                                  Why {rec.ticker} is rated {rec.direction === "NEUTRAL" ? "HOLD / WATCH" : rec.direction}
                                </p>
                                <span className="text-[11px] text-muted-foreground font-mono">
                                  {[
                                    rec.rsi != null ? `RSI(14): ${rec.rsi}` : null,
                                    rec.near_support != null ? `Support ₹${rec.near_support}` : null,
                                    rec.near_resistance != null ? `Resistance ₹${rec.near_resistance}` : null,
                                  ]
                                    .filter(Boolean)
                                    .join(" · ") || "—"}
                                </span>
                              </div>

                              {rec.signals && rec.signals.length > 0 ? (
                                <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5">
                                  {rec.signals.map((sig, idx) => {
                                    const pos = sig.direction === "BULLISH";
                                    const neg = sig.direction === "BEARISH" || sig.direction === "FADE";
                                    return (
                                      <div
                                        key={`${sig.type}-${idx}`}
                                        className={`flex items-center justify-between gap-2 rounded-md border px-2.5 py-1.5 ${
                                          pos
                                            ? "border-emerald-500/30 bg-emerald-500/5"
                                            : neg
                                              ? "border-rose-500/30 bg-rose-500/5"
                                              : "border-border bg-background"
                                        }`}
                                      >
                                        <div className="min-w-0">
                                          <div className="font-medium truncate">{sig.type}</div>
                                          {sig.value && (
                                            <div className="text-[11px] text-muted-foreground truncate">
                                              {sig.value}
                                            </div>
                                          )}
                                        </div>
                                        <span
                                          className={`font-mono text-[11px] font-semibold shrink-0 ${
                                            sig.weight > 0
                                              ? "text-emerald-600 dark:text-emerald-400"
                                              : sig.weight < 0
                                                ? "text-rose-600 dark:text-rose-400"
                                                : "text-muted-foreground"
                                          }`}
                                        >
                                          {sig.weight >= 0 ? "+" : ""}
                                          {sig.weight}
                                        </span>
                                      </div>
                                    );
                                  })}
                                </div>
                              ) : (
                                <p className="text-muted-foreground">
                                  No individual strategy threshold is firing on the latest {ivLabel} candle.
                                </p>
                              )}

                              {(rec.order_block || rec.flow_confluence) && (
                                <div className="rounded-lg border border-sky-500/25 bg-sky-500/5 p-2.5 space-y-1.5">
                                  <div className="flex items-center justify-between gap-2 flex-wrap">
                                    <span className="font-semibold text-[11px] text-sky-700 dark:text-sky-300">
                                      Order Block Zone &amp; Flow Confluence
                                    </span>
                                    {rec.flow_confluence && rec.flow_confluence.total_checks > 0 && (
                                      <span className="font-mono text-[11px] font-semibold">
                                        Flow: {rec.flow_confluence.label}
                                        {rec.flow_confluence.strength_score != null
                                          ? ` · Strength ${rec.flow_confluence.strength_score}/100`
                                          : ""}
                                      </span>
                                    )}
                                  </div>
                                  <div className="flex flex-wrap gap-1.5 text-[11px]">
                                    {rec.order_block && (
                                      <Badge variant="outline" className="text-[10px] h-5 font-mono">
                                        {rec.order_block.bull ? "Bull" : "Bear"} OB ₹{rec.order_block.bot}–{rec.order_block.top} · {rec.order_block.status} · Q{rec.order_block.quality}/100
                                        {rec.order_block.quality_notes && rec.order_block.quality_notes.length > 0
                                          ? ` (${rec.order_block.quality_notes.join(", ")})`
                                          : ""}
                                      </Badge>
                                    )}
                                    {rec.flow_confluence?.vwap != null && (
                                      <Badge variant="outline" className="text-[10px] h-5 font-mono">
                                        VWAP ₹{rec.flow_confluence.vwap}
                                      </Badge>
                                    )}
                                    {rec.flow_confluence?.poc != null && (
                                      <Badge variant="outline" className="text-[10px] h-5 font-mono">
                                        POC ₹{rec.flow_confluence.poc}
                                      </Badge>
                                    )}
                                    {rec.flow_confluence?.buy_pct != null && (
                                      <Badge variant="outline" className="text-[10px] h-5 font-mono">
                                        Buy {rec.flow_confluence.buy_pct}%
                                      </Badge>
                                    )}
                                    {rec.flow_confluence?.book_imbalance_pct != null && (
                                      <Badge variant="outline" className="text-[10px] h-5 font-mono">
                                        Book Imb {rec.flow_confluence.book_imbalance_pct >= 0 ? "+" : ""}
                                        {rec.flow_confluence.book_imbalance_pct}%
                                      </Badge>
                                    )}
                                  </div>
                                  {rec.flow_confluence?.checks && rec.flow_confluence.checks.length > 0 && (
                                    <div className="flex flex-wrap gap-1">
                                      {rec.flow_confluence.checks.map((chk) => (
                                        <span
                                          key={chk.key}
                                          className={`rounded px-1.5 py-0.5 text-[10px] font-mono ${
                                            chk.dir > 0
                                              ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                                              : chk.dir < 0
                                                ? "bg-rose-500/15 text-rose-700 dark:text-rose-300"
                                                : "bg-muted text-muted-foreground"
                                          }`}
                                        >
                                          {chk.dir > 0 ? "▲" : chk.dir < 0 ? "▼" : "•"} {chk.label}
                                        </span>
                                      ))}
                                    </div>
                                  )}
                                </div>
                              )}

                              {rec.dhan_intel && (
                                <div className="rounded-lg border border-orange-500/25 bg-orange-500/5 p-2.5 space-y-1.5">
                                  <div className="flex items-center justify-between gap-2 flex-wrap">
                                    <span className="font-semibold text-[11px] flex items-center gap-1 text-orange-700 dark:text-orange-300">
                                      <Zap className="h-3 w-3" />
                                      DhanHQ v2 Multi-Stream Intelligence &amp; Price Projection
                                    </span>
                                    {rec.dhan_intel.predicted_next_open != null && (
                                      <span className="font-mono text-[11px] font-semibold text-foreground">
                                        Est. Next Open: ₹{rec.dhan_intel.predicted_next_open}
                                        {rec.dhan_intel.predicted_price_range
                                          ? ` · Range ₹${rec.dhan_intel.predicted_price_range[0]}–₹${rec.dhan_intel.predicted_price_range[1]}`
                                          : ""}
                                      </span>
                                    )}
                                  </div>
                                  <div className="flex flex-wrap gap-1.5 text-[11px]">
                                    {rec.dhan_intel.mover_tags && rec.dhan_intel.mover_tags.length > 0 && (
                                      <Badge variant="outline" className="text-[10px] h-5">
                                        Movers: {rec.dhan_intel.mover_tags.join(", ")}
                                      </Badge>
                                    )}
                                    {rec.dhan_intel.tech_total_votes != null && rec.dhan_intel.tech_total_votes > 0 && (
                                      <Badge variant="outline" className="text-[10px] h-5">
                                        24-Tech: {rec.dhan_intel.tech_bullish_count}B / {rec.dhan_intel.tech_bearish_count}S
                                        {rec.dhan_intel.adx_14 != null ? ` · ADX ${rec.dhan_intel.adx_14}` : ""}
                                      </Badge>
                                    )}
                                    {(rec.dhan_intel.pivot_r1 != null || rec.dhan_intel.pivot_s1 != null) && (
                                      <Badge variant="outline" className="text-[10px] h-5 font-mono">
                                        Pivots: {rec.dhan_intel.pivot_s1 != null ? `S1 ₹${rec.dhan_intel.pivot_s1}` : ""}
                                        {rec.dhan_intel.pivot_s1 != null && rec.dhan_intel.pivot_r1 != null ? " · " : ""}
                                        {rec.dhan_intel.pivot_r1 != null ? `R1 ₹${rec.dhan_intel.pivot_r1}` : ""}
                                      </Badge>
                                    )}
                                    {(rec.dhan_intel.roe != null || rec.dhan_intel.pe_ratio != null) && (
                                      <Badge variant="outline" className="text-[10px] h-5">
                                        {rec.dhan_intel.roe != null ? `ROE ${rec.dhan_intel.roe}%` : ""}
                                        {rec.dhan_intel.roe != null && rec.dhan_intel.pe_ratio != null ? " · " : ""}
                                        {rec.dhan_intel.pe_ratio != null ? `P/E ${rec.dhan_intel.pe_ratio}` : ""}
                                        {rec.dhan_intel.institutional_holding_pct != null
                                          ? ` · Backing ${rec.dhan_intel.institutional_holding_pct}%`
                                          : ""}
                                      </Badge>
                                    )}
                                    {rec.dhan_intel.cas_active && (
                                      <Badge
                                        variant="outline"
                                        className="text-[10px] h-5 border-fuchsia-500/40 text-fuchsia-700 dark:text-fuchsia-300 font-mono"
                                      >
                                        CAS {rec.dhan_intel.cas_iep != null ? `IEP ₹${rec.dhan_intel.cas_iep}` : ""} · B/S{" "}
                                        {rec.dhan_intel.cas_buy_sell_ratio ?? "—"}x
                                      </Badge>
                                    )}
                                  </div>
                                  {rec.dhan_intel.latest_headline && (
                                    <p className="text-[11px] text-muted-foreground truncate">
                                      <span className="font-medium text-foreground">News ({rec.dhan_intel.news_sentiment}):</span>{" "}
                                      {rec.dhan_intel.latest_headline}
                                    </p>
                                  )}
                                  {rec.dhan_intel.prediction_basis && (
                                    <p className="text-[10px] text-muted-foreground">
                                      Projection basis: {rec.dhan_intel.prediction_basis}
                                    </p>
                                  )}
                                </div>
                              )}

                              {rec.swing_forecast && (
                                <div className="rounded-lg border border-primary/25 bg-primary/5 p-2.5 space-y-1.5">
                                  <div className="flex items-center justify-between gap-2 flex-wrap">
                                    <div className="flex items-center gap-1.5 flex-wrap">
                                      <span className="font-semibold text-[11px] text-primary">
                                        Cash Equity Advance Predictor (5D / 10D / 20D)
                                      </span>
                                      {rec.swing_forecast.conviction_tier && (
                                        <Badge
                                          variant="outline"
                                          className={`text-[9px] h-4 px-1.5 font-semibold ${
                                            rec.swing_forecast.conviction_tier.includes("HIGH CONVICTION UP")
                                              ? "border-emerald-500/50 bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                                              : rec.swing_forecast.conviction_tier.includes("HIGH CONVICTION DOWN")
                                                ? "border-rose-500/50 bg-rose-500/15 text-rose-700 dark:text-rose-300"
                                                : rec.swing_forecast.conviction_tier.includes("SKIP")
                                                  ? "border-muted-foreground/30 text-muted-foreground"
                                                  : "border-primary/40 text-primary"
                                          }`}
                                        >
                                          {rec.swing_forecast.conviction_tier}
                                        </Badge>
                                      )}
                                      {rec.swing_forecast.model_version === "lgbm_v2" && (
                                        <Badge variant="secondary" className="text-[9px] h-4 px-1.5 font-mono">
                                          Hybrid LGBM v2
                                        </Badge>
                                      )}
                                    </div>
                                    <Link
                                      href={`/predictor?symbol=${encodeURIComponent(rec.ticker)}`}
                                      className="text-[10px] font-semibold text-primary hover:underline"
                                      onClick={(e) => e.stopPropagation()}
                                    >
                                      Open Full Predictor →
                                    </Link>
                                  </div>
                                  <div className="flex flex-wrap gap-1.5 text-[11px] font-mono">
                                    {rec.swing_forecast.prob_up_5d != null && (
                                      <Badge variant="outline" className="text-[10px] h-5">
                                        5D Up: {rec.swing_forecast.prob_up_5d}%
                                      </Badge>
                                    )}
                                    {rec.swing_forecast.prob_up_10d != null && (
                                      <Badge variant="outline" className="text-[10px] h-5">
                                        10D Up: {rec.swing_forecast.prob_up_10d}%
                                        {rec.swing_forecast.expected_10d_median_pct != null
                                          ? ` (Med ${rec.swing_forecast.expected_10d_median_pct >= 0 ? "+" : ""}${rec.swing_forecast.expected_10d_median_pct}%)`
                                          : ""}
                                      </Badge>
                                    )}
                                    {rec.swing_forecast.prob_up_20d != null && (
                                      <Badge variant="outline" className="text-[10px] h-5">
                                        20D Up: {rec.swing_forecast.prob_up_20d}%
                                      </Badge>
                                    )}
                                    {rec.swing_forecast.triple_barrier?.target_price != null && (
                                      <Badge
                                        variant="outline"
                                        className={`text-[10px] h-5 ${
                                          (rec.swing_forecast.triple_barrier.expected_r ?? 0) >= 0.15
                                            ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                                            : ""
                                        }`}
                                        title="+2.0 ATR target vs -1.2 ATR stop within 12 trading days"
                                      >
                                        TB12: {rec.swing_forecast.triple_barrier.prob_target_first}% · T ₹{rec.swing_forecast.triple_barrier.target_price} / S ₹{rec.swing_forecast.triple_barrier.stop_price}
                                        {rec.swing_forecast.triple_barrier.expected_r != null
                                          ? ` · ${rec.swing_forecast.triple_barrier.expected_r >= 0 ? "+" : ""}${rec.swing_forecast.triple_barrier.expected_r}R`
                                          : ""}
                                      </Badge>
                                    )}
                                    {rec.swing_forecast.hmm_state && (
                                      <Badge variant="outline" className="text-[10px] h-5">
                                        HMM: {rec.swing_forecast.hmm_state} ({rec.swing_forecast.hmm_confidence_pct ?? 50}%)
                                      </Badge>
                                    )}
                                    {rec.swing_forecast.oos_top10_win_pct != null ? (
                                      <Badge variant="outline" className="text-[10px] h-5" title="Purged Walk-Forward Cross-Sectional Top-Decile Hit Rate">
                                        OOS Top-10%: {rec.swing_forecast.oos_top10_win_pct}%
                                      </Badge>
                                    ) : (
                                      rec.swing_forecast.wf_accuracy_10d_pct != null && (
                                        <Badge variant="outline" className="text-[10px] h-5">
                                          WF Hit: {rec.swing_forecast.wf_accuracy_10d_pct}%
                                        </Badge>
                                      )
                                    )}
                                    {rec.swing_forecast.deliv_pct != null && (
                                      <Badge variant="outline" className="text-[10px] h-5">
                                        Deliv: {rec.swing_forecast.deliv_pct}% ({rec.swing_forecast.deliv_zscore ?? 0}σ)
                                      </Badge>
                                    )}
                                    {rec.swing_forecast.mansfield_rs_pct != null && (
                                      <Badge variant="outline" className="text-[10px] h-5">
                                        RS: {rec.swing_forecast.mansfield_rs_pct >= 0 ? "+" : ""}
                                        {rec.swing_forecast.mansfield_rs_pct}%
                                      </Badge>
                                    )}
                                    {rec.swing_forecast.vcp_score != null && (
                                      <Badge variant="outline" className="text-[10px] h-5">
                                        VCP: {rec.swing_forecast.vcp_score}/100
                                        {rec.swing_forecast.squeeze_on ? " · Squeeze ON" : ""}
                                      </Badge>
                                    )}
                                  </div>
                                  {rec.swing_forecast.advance_signal && (
                                    <p className="text-[10px] text-muted-foreground">
                                      {rec.swing_forecast.advance_signal}
                                    </p>
                                  )}
                                </div>
                              )}
                            </div>

                            <div className="lg:col-span-5 rounded-lg border border-border bg-background p-3 space-y-2.5">
                              <div className="flex items-center justify-between">
                                <span className="font-semibold">Suggested Trade Plan (ATR-Based)</span>
                                {rec.horizon && (
                                  <Badge variant="outline" className="text-[10px]">
                                    {rec.horizon === "BOTH"
                                      ? "Swing & Positional"
                                      : rec.horizon === "LONG_TERM"
                                        ? "Positional"
                                        : "Short-Term Swing"}
                                  </Badge>
                                )}
                              </div>
                              {tp ? (
                                <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 font-mono text-xs tabular-nums">
                                  <div className="rounded border border-border p-2">
                                    <div className="text-[10px] text-muted-foreground font-sans">Entry Zone</div>
                                    <div className="font-semibold">₹{tp.entry_limit}</div>
                                  </div>
                                  <div className="rounded border border-rose-500/30 bg-rose-500/5 p-2">
                                    <div className="text-[10px] text-rose-600 dark:text-rose-400 font-sans">Stop Loss</div>
                                    <div className="font-semibold text-rose-600 dark:text-rose-400">₹{tp.stop_loss}</div>
                                    {tp.ob_stop_loss != null && (
                                      <div className="text-[10px] text-amber-600 dark:text-amber-400 mt-0.5">
                                        OB SL ₹{tp.ob_stop_loss}
                                      </div>
                                    )}
                                  </div>
                                  <div className="rounded border border-emerald-500/30 bg-emerald-500/5 p-2">
                                    <div className="text-[10px] text-emerald-600 dark:text-emerald-400 font-sans">Target 1</div>
                                    <div className="font-semibold text-emerald-600 dark:text-emerald-400">₹{tp.target_1}</div>
                                  </div>
                                  <div className="rounded border border-emerald-500/30 bg-emerald-500/5 p-2">
                                    <div className="text-[10px] text-emerald-600 dark:text-emerald-400 font-sans">
                                      Target 2 ({tp.rr_ratio}R)
                                    </div>
                                    <div className="font-semibold text-emerald-600 dark:text-emerald-400">
                                      {tp.target_2 != null ? `₹${tp.target_2}` : "—"}
                                    </div>
                                  </div>
                                </div>
                              ) : (
                                <p className="text-muted-foreground">No ATR trade plan available.</p>
                              )}

                              <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                                <span className="text-[11px] text-muted-foreground">
                                  {rec.latest_bar_date ? `Bar: ${rec.latest_bar_date}` : ""}
                                  {rec.data_source ? ` · Source: ${rec.data_source}` : ""}
                                </span>
                                <div className="flex flex-wrap items-center gap-1.5">
                                  <Button
                                    type="button"
                                    variant="outline"
                                    size="sm"
                                    className="h-7 text-xs gap-1"
                                    onClick={() => setSizeItem(rec)}
                                  >
                                    <Calculator className="h-3 w-3" />
                                    Size Trade
                                  </Button>
                                  {rec.direction.includes("BUY") && (
                                    <Button
                                      type="button"
                                      variant="outline"
                                      size="sm"
                                      className="h-7 text-xs gap-1"
                                      disabled={trackingTicker === rec.ticker}
                                      onClick={() => void handleQueueNextOpen(rec)}
                                    >
                                      <Clock className="h-3 w-3" />
                                      Queue Next Open
                                    </Button>
                                  )}
                                  <Link
                                    href={`/analysis?ticker=${encodeURIComponent(rec.ticker)}`}
                                    className={buttonVariants({
                                      size: "sm",
                                      className: "h-7 text-xs gap-1",
                                    })}
                                  >
                                    <Search className="h-3 w-3" />
                                    Deep AI Analysis
                                  </Link>
                                </div>
                              </div>
                            </div>
                          </div>
                        </TableCell>
                      </TableRow>
                    )}
                  </Fragment>
                );
              })}
            </TableBody>
          </Table>
        </div>
      </div>

      {chartItem && (
        <StockChartDialog
          open
          onOpenChange={(open) => {
            if (!open) setChartItem(null);
          }}
          symbol={chartItem.ticker}
          defaultInterval={chartInterval}
          defaultPeriod={chartInterval === "1d" ? "6mo" : "3mo"}
          subtitle={`${chartItem.direction} · Score ${chartItem.score >= 0 ? "+" : ""}${chartItem.score} · ${chartItem.confidence} conviction`}
          supportResistance={{ support: chartItem.near_support, resistance: chartItem.near_resistance }}
          tradePlanLines={
            chartItem.trade_plan
              ? {
                  entry: chartItem.trade_plan.entry_limit,
                  stopLoss: chartItem.trade_plan.stop_loss,
                  target1: chartItem.trade_plan.target_1,
                  target2: chartItem.trade_plan.target_2 ?? null,
                }
              : undefined
          }
        />
      )}

      <PositionSizeCalculator
        open={Boolean(sizeItem)}
        onClose={() => setSizeItem(null)}
        ticker={sizeItem?.ticker}
        defaultEntry={sizeItem?.trade_plan?.entry_limit ?? sizeItem?.price}
        defaultSL={sizeItem?.trade_plan?.stop_loss}
        defaultTarget={sizeItem?.trade_plan?.target_1}
      />
    </>
  );
}
