"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import dynamic from "next/dynamic";
import Link from "next/link";
import { getDecisionBoard, getSupportResistanceScan, openPaperTrade } from "@/lib/api";
import {
  DecisionVerdictBadge,
  type DecisionBoardPayload,
} from "@/components/decision/DecisionVerdictBadge";
import { useRecommendationWorkflowStore } from "@/lib/store";
import { PositionSizeCalculator } from "@/components/PositionSizeCalculator";
import { useVisibleInterval } from "@/hooks/useVisibleInterval";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { errorMessage } from "@/lib/utils";
import { toast } from "sonner";
import {
  AlertTriangle,
  ArrowDownUp,
  ArrowDownWideNarrow,
  ArrowUpNarrowWide,
  Calculator,
  CheckCircle2,
  Clock,
  ExternalLink,
  Info,
  Loader2,
  RefreshCw,
  Search,
  ShieldCheck,
  Target,
  TrendingUp,
} from "lucide-react";

const InteractiveStockChart = dynamic(
  () => import("@/components/charts/InteractiveStockChart").then((m) => m.InteractiveStockChart),
  { ssr: false, loading: () => <div className="h-[420px] animate-pulse rounded-lg bg-muted" /> },
);

type PeriodMode = "1mo" | "3mo" | "6mo" | "1y" | "2y";
export type SRVerdictFilter =
  | "ALL"
  | "BOTTOM_BUY"
  | "CONFIRMED_BOTTOM"
  | "PULLBACK_BUY"
  | "WATCH_FLOOR"
  | "FALLING_KNIFE"
  | "BUY_NOW"
  | "NEAR_SUPPORT"
  | "WAIT_PULLBACK";
type SortKey =
  | "buy_score"
  | "bottom_score"
  | "dist_bottom"
  | "dist_1y_low"
  | "dist_support"
  | "upside_r1"
  | "rr_ratio"
  | "support_strength"
  | "shares_affordable"
  | "price"
  | "change_pct"
  | "ticker"
  | "sector";

interface SRZone {
  level: number;
  zone_low?: number;
  zone_high?: number;
  strength: number;
  score?: number;
  distance_pct: number;
  last_touch_date?: string | null;
  volume_confirmed?: boolean;
  role_flipped?: boolean;
  confluence?: string[];
}

interface SRScanItem {
  ticker: string;
  symbol: string;
  name: string;
  sector: string;
  price: number;
  prev_close: number;
  chg_pct: number;
  buy_score: number;
  bottom_score?: number;
  is_bottom_support?: boolean;
  is_confirmed_bottom?: boolean;
  is_pullback_buy?: boolean;
  entry_timing?: "BOTTOM_CONFIRMED" | "PULLBACK_BUY" | "WATCH_FLOOR" | "WAIT_PULLBACK" | "FALLING_KNIFE" | "NEUTRAL" | string;
  bottom_grade?: "TRUE_BOTTOM" | "NEAR_BOTTOM" | "MID_RANGE" | "SIDEWAYS" | "BROKEN_SUPPORT" | "FALLING_KNIFE" | string;
  turnaround?: {
    confirmed?: boolean;
    confirm_count?: number;
    triggers?: string[];
    trigger_details?: string[];
  };
  breakdown_risk?: {
    score?: number;
    grade?: "LOW" | "WATCH" | "FALLING_KNIFE" | string;
    reasons?: string[];
  };
  extension?: {
    is_extended?: boolean;
    score?: number;
    reasons?: string[];
    pullback_limit?: number | null;
  };
  sector_quadrant?: string | null;
  deliv_zscore?: number | null;
  deliv_tag?: string | null;
  bottom_support?: number | null;
  dist_bottom_pct?: number | null;
  range_pos_1y_pct?: number | null;
  dist_1y_low_pct?: number | null;
  drawdown_1y_high_pct?: number | null;
  low_1y?: number | null;
  high_1y?: number | null;
  is_sideways_or_midrange?: boolean;
  bottom_exclusion_reason?: string | null;
  verdict: "BUY_NOW" | "NEAR_SUPPORT" | "WAIT_PULLBACK" | string;
  verdict_label: string;
  support_s1: number | null;
  dist_s1_pct: number | null;
  support_strength: number;
  support_confluence: string[];
  resistance_r1: number | null;
  upside_r1_pct: number | null;
  resistance_strength: number;
  supports: SRZone[];
  resistances: SRZone[];
  pivot_points?: {
    pivot: number;
    r1: number;
    r2: number;
    r3: number;
    s1: number;
    s2: number;
    s3: number;
  } | null;
  volume_profile?: {
    poc?: number | null;
    vwap?: number | null;
  };
  best_bull_ob?: {
    bot: number;
    top: number;
    mid: number;
    status: string;
    quality: number;
    dist_pct?: number | null;
    ob_sl?: number | null;
  } | null;
  trade_plan: {
    entry: number;
    ideal_entry: number;
    stop_loss: number;
    target_1: number;
    target_2: number;
    risk_pct: number;
    rr_ratio: number;
  };
  metrics: {
    rsi14?: number | null;
    sma20?: number | null;
    sma50?: number | null;
    sma200?: number | null;
    atr14: number;
    volume_ratio: number;
    trend: string;
    period_high: number;
    period_low: number;
  };
  report: {
    headline: string;
    causes: string[];
    caution_notes: string[];
  };
  purchasable_shares?: number;
  capital_used?: number;
  est_risk_inr?: number;
  est_profit_r1_inr?: number;
}

interface SRScanResponse {
  universe: string;
  period: PeriodMode;
  budget: number;
  sectors: string[];
  counts: {
    total: number;
    true_bottom?: number;
    confirmed_bottom?: number;
    pullback_buy?: number;
    watch_floor?: number;
    falling_knife?: number;
    extended?: number;
    buy_now: number;
    near_support: number;
    wait_pullback: number;
  };
  generated_at_ist: string;
  items: SRScanItem[];
}

function fmtInr(v: number | null | undefined, decimals = 2): string {
  if (v == null || !Number.isFinite(v)) return "—";
  return `₹${v.toLocaleString("en-IN", { minimumFractionDigits: decimals, maximumFractionDigits: decimals })}`;
}

function verdictBadgeClass(verdict: string): string {
  if (verdict === "BUY_NOW") {
    return "border-emerald-500/45 bg-emerald-500/15 text-emerald-700 dark:text-emerald-300";
  }
  if (verdict === "NEAR_SUPPORT") {
    return "border-sky-500/45 bg-sky-500/15 text-sky-700 dark:text-sky-300";
  }
  return "border-amber-500/45 bg-amber-500/15 text-amber-700 dark:text-amber-300";
}

function describeRsi(rsi: number | null | undefined): { label: string; cls: string } {
  if (rsi == null || !Number.isFinite(rsi)) return { label: "—", cls: "text-muted-foreground" };
  if (rsi < 30) return { label: `${rsi.toFixed(0)} (Oversold — Bounce Zone)`, cls: "text-emerald-600 dark:text-emerald-400" };
  if (rsi <= 58) return { label: `${rsi.toFixed(0)} (Healthy — Room to Rise)`, cls: "text-emerald-600 dark:text-emerald-400" };
  if (rsi <= 70) return { label: `${rsi.toFixed(0)} (Warming Up)`, cls: "text-amber-600 dark:text-amber-400" };
  return { label: `${rsi.toFixed(0)} (Overbought — Stretched)`, cls: "text-rose-600 dark:text-rose-400" };
}

function bottomGradeBadge(item: SRScanItem): { label: string; cls: string } {
  if (item.breakdown_risk?.grade === "FALLING_KNIFE" || item.bottom_grade === "FALLING_KNIFE") {
    return {
      label: `Knife ${Math.round(item.breakdown_risk?.score ?? 0)}`,
      cls: "border-rose-500/60 bg-rose-500/20 text-rose-500 font-bold",
    };
  }
  if (item.is_confirmed_bottom) {
    return {
      label: `Bottom Turn ${item.turnaround?.confirm_count ?? 2}/5`,
      cls: "border-emerald-500/60 bg-emerald-500/20 text-emerald-500 font-bold",
    };
  }
  if (item.is_pullback_buy) {
    return {
      label: `Pullback ${item.turnaround?.confirm_count ?? 2}/5`,
      cls: "border-sky-500/50 bg-sky-500/15 text-sky-400 font-bold",
    };
  }
  if (item.is_bottom_support || item.bottom_grade === "TRUE_BOTTOM") {
    return {
      label: "Watch Floor",
      cls: "border-emerald-500/45 bg-emerald-500/10 text-emerald-500",
    };
  }
  if (item.extension?.is_extended) {
    return {
      label: `Extended ${Math.round(item.extension.score ?? 0)}`,
      cls: "border-amber-500/50 bg-amber-500/15 text-amber-500",
    };
  }
  if (item.bottom_grade === "NEAR_BOTTOM") {
    return {
      label: "Near Bottom",
      cls: "border-sky-500/45 bg-sky-500/10 text-sky-400",
    };
  }
  if (item.bottom_grade === "BROKEN_SUPPORT") {
    return {
      label: "Broken Floor",
      cls: "border-rose-500/45 bg-rose-500/10 text-rose-500",
    };
  }
  if (item.bottom_grade === "SIDEWAYS") {
    return {
      label: "Sideways",
      cls: "border-border bg-muted/60 text-muted-foreground",
    };
  }
  return {
    label: "Mid-Range",
    cls: "border-amber-500/35 bg-amber-500/10 text-amber-500",
  };
}

export function SupportResistanceScreener({
  initialVerdict = "ALL",
}: {
  initialVerdict?: SRVerdictFilter;
} = {}) {
  const activeUniverse = useRecommendationWorkflowStore((s) => s.universe) || "nifty100_plus_csv";

  const [period, setPeriod] = useState<PeriodMode>("2y");
  const [budgetText, setBudgetText] = useState<string>("50000");
  const [maxPriceText, setMaxPriceText] = useState<string>("");
  const [maxDistPct, setMaxDistPct] = useState<number | null>(null);
  const [searchText, setSearchText] = useState<string>("");
  const [verdictFilter, setVerdictFilter] = useState<SRVerdictFilter>(initialVerdict);
  const [sectorFilter, setSectorFilter] = useState<string>("ALL");
  const [sortBy, setSortBy] = useState<SortKey>(initialVerdict === "BOTTOM_BUY" ? "bottom_score" : "buy_score");
  const [order, setOrder] = useState<"asc" | "desc">("desc");
  const [onlyAffordable, setOnlyAffordable] = useState<boolean>(true);
  const [trackedInitialVerdict, setTrackedInitialVerdict] = useState<SRVerdictFilter>(initialVerdict);

  if (trackedInitialVerdict !== initialVerdict) {
    setTrackedInitialVerdict(initialVerdict);
    setVerdictFilter(initialVerdict);
    if (initialVerdict === "BOTTOM_BUY") {
      setSortBy("bottom_score");
      setOrder("desc");
    }
  }

  const [data, setData] = useState<SRScanResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [refreshing, setRefreshing] = useState<boolean>(false);
  const [fetchError, setFetchError] = useState<string | null>(null);
  const [selectedTicker, setSelectedTicker] = useState<string | null>(null);
  const [sizeItem, setSizeItem] = useState<SRScanItem | null>(null);
  const [paperBusy, setPaperBusy] = useState<boolean>(false);
  const [deskMap, setDeskMap] = useState<DecisionBoardPayload["verdicts_map"]>({});

  const isBottomMode =
    verdictFilter === "BOTTOM_BUY" ||
    verdictFilter === "CONFIRMED_BOTTOM" ||
    verdictFilter === "WATCH_FLOOR";

  const abortRef = useRef<AbortController | null>(null);
  const seqRef = useRef(0);
  const hasDataRef = useRef(false);

  const budgetVal = useMemo(() => {
    const n = Number(budgetText);
    return Number.isFinite(n) && n > 0 ? n : 0;
  }, [budgetText]);

  const maxPriceVal = useMemo(() => {
    const n = Number(maxPriceText);
    return Number.isFinite(n) && n > 0 ? n : null;
  }, [maxPriceText]);

  const fetchScan = useCallback(
    async (forceRefresh = false, silent = false) => {
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;
      const reqSeq = ++seqRef.current;

      if (!silent) {
        setFetchError(null);
        if (forceRefresh || hasDataRef.current) setRefreshing(true);
        if (!hasDataRef.current) setLoading(true);
      }

      try {
        const res = (await getSupportResistanceScan(
          {
            universe: activeUniverse,
            period,
            budget: 50000,
            sort_by: "buy_score",
            order: "desc",
            force_refresh: forceRefresh,
          },
          controller.signal,
        )) as SRScanResponse;
        if (reqSeq !== seqRef.current) return;
        hasDataRef.current = true;
        setData(res);
        setFetchError(null);
      } catch (e) {
        if (controller.signal.aborted || reqSeq !== seqRef.current) return;
        const msg = errorMessage(e, "Failed to scan Support & Resistance levels");
        setFetchError(msg);
        if (!silent) toast.error(msg);
      } finally {
        if (reqSeq === seqRef.current && !silent) {
          setLoading(false);
          setRefreshing(false);
        }
      }
    },
    [activeUniverse, period],
  );

  useEffect(() => {
    void fetchScan(false);
    return () => {
      abortRef.current?.abort();
    };
  }, [fetchScan]);

  useEffect(() => {
    let active = true;
    void getDecisionBoard(activeUniverse, budgetVal || 50000, false)
      .then((res) => {
        if (active) setDeskMap((res as DecisionBoardPayload)?.verdicts_map || {});
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [activeUniverse, budgetVal]);

  useVisibleInterval(() => {
    if (hasDataRef.current) void fetchScan(false, true);
  }, 30_000);

  useEffect(() => {
    const onRefreshed = () => {
      if (hasDataRef.current) void fetchScan(false, true);
    };
    window.addEventListener("aquapro:data-refreshed", onRefreshed);
    return () => window.removeEventListener("aquapro:data-refreshed", onRefreshed);
  }, [fetchScan]);

  const processedRows = useMemo(() => {
    const raw = data?.items || [];
    const q = searchText.trim().toUpperCase();

    const filtered: SRScanItem[] = [];
    for (const it of raw) {
      if (q) {
        const hit =
          it.ticker.toUpperCase().includes(q) ||
          it.name.toUpperCase().includes(q) ||
          it.sector.toUpperCase().includes(q);
        if (!hit) continue;
      }
      if (sectorFilter !== "ALL" && it.sector.toLowerCase() !== sectorFilter.toLowerCase()) continue;
      if (verdictFilter === "BOTTOM_BUY") {
        if (!it.is_bottom_support) continue;
      } else if (verdictFilter === "CONFIRMED_BOTTOM") {
        if (!it.is_confirmed_bottom) continue;
      } else if (verdictFilter === "PULLBACK_BUY") {
        if (!it.is_pullback_buy) continue;
      } else if (verdictFilter === "WATCH_FLOOR") {
        if (it.entry_timing !== "WATCH_FLOOR") continue;
      } else if (verdictFilter === "FALLING_KNIFE") {
        if (it.breakdown_risk?.grade !== "FALLING_KNIFE") continue;
      } else if (verdictFilter !== "ALL" && it.verdict !== verdictFilter) {
        continue;
      }
      if (maxDistPct !== null) {
        const dVal = isBottomMode ? it.dist_bottom_pct : it.dist_s1_pct;
        if (dVal == null || dVal > maxDistPct || dVal < -0.5) continue;
      }
      if (maxPriceVal !== null && it.price > maxPriceVal) continue;

      const shares = budgetVal > 0 && it.price > 0 ? Math.floor(budgetVal / it.price) : 0;
      if (onlyAffordable && budgetVal > 0 && shares < 1) continue;

      const sl = it.trade_plan?.stop_loss ?? it.price;
      const t1 = it.trade_plan?.target_1 ?? it.price;
      filtered.push({
        ...it,
        purchasable_shares: shares,
        capital_used: Math.round(shares * it.price * 100) / 100,
        est_risk_inr: Math.round(shares * Math.max(0, it.price - sl) * 100) / 100,
        est_profit_r1_inr: Math.round(shares * Math.max(0, t1 - it.price) * 100) / 100,
      });
    }

    const desc = order === "desc";
    const cmpOptNum = (a: number | null | undefined, b: number | null | undefined) => {
      const av = a != null && Number.isFinite(a) ? a : null;
      const bv = b != null && Number.isFinite(b) ? b : null;
      if (av === null && bv === null) return 0;
      if (av === null) return 1;
      if (bv === null) return -1;
      return desc ? bv - av : av - bv;
    };

    return filtered.sort((a, b) => {
      if (sortBy === "ticker") {
        const c = a.ticker.localeCompare(b.ticker);
        return desc ? -c : c;
      }
      if (sortBy === "sector") {
        const c = a.sector.localeCompare(b.sector) || a.ticker.localeCompare(b.ticker);
        return desc ? -c : c;
      }
      let res = 0;
      switch (sortBy) {
        case "bottom_score":
          res = cmpOptNum(a.bottom_score, b.bottom_score);
          break;
        case "dist_bottom":
          res = cmpOptNum(a.dist_bottom_pct, b.dist_bottom_pct);
          break;
        case "dist_1y_low":
          res = cmpOptNum(a.dist_1y_low_pct, b.dist_1y_low_pct);
          break;
        case "dist_support":
          res = cmpOptNum(a.dist_s1_pct, b.dist_s1_pct);
          break;
        case "upside_r1":
          res = cmpOptNum(a.upside_r1_pct, b.upside_r1_pct);
          break;
        case "rr_ratio":
          res = cmpOptNum(a.trade_plan?.rr_ratio, b.trade_plan?.rr_ratio);
          break;
        case "support_strength":
          res = cmpOptNum(a.support_strength, b.support_strength);
          break;
        case "shares_affordable":
          res = cmpOptNum(a.purchasable_shares, b.purchasable_shares);
          break;
        case "price":
          res = cmpOptNum(a.price, b.price);
          break;
        case "change_pct":
          res = cmpOptNum(a.chg_pct, b.chg_pct);
          break;
        default:
          res = cmpOptNum(a.buy_score, b.buy_score);
      }
      if (res !== 0) return res;
      return (b.buy_score ?? 0) - (a.buy_score ?? 0);
    });
  }, [data?.items, searchText, sectorFilter, verdictFilter, isBottomMode, maxDistPct, maxPriceVal, budgetVal, onlyAffordable, sortBy, order]);

  const selectedItem = useMemo(() => {
    if (!selectedTicker) return null;
    const hit = processedRows.find((r) => r.ticker === selectedTicker);
    if (hit) return hit;
    const raw = data?.items.find((r) => r.ticker === selectedTicker);
    if (!raw) return null;
    const shares = budgetVal > 0 && raw.price > 0 ? Math.floor(budgetVal / raw.price) : 0;
    const sl = raw.trade_plan?.stop_loss ?? raw.price;
    const t1 = raw.trade_plan?.target_1 ?? raw.price;
    return {
      ...raw,
      purchasable_shares: shares,
      capital_used: Math.round(shares * raw.price * 100) / 100,
      est_risk_inr: Math.round(shares * Math.max(0, raw.price - sl) * 100) / 100,
      est_profit_r1_inr: Math.round(shares * Math.max(0, t1 - raw.price) * 100) / 100,
    };
  }, [selectedTicker, processedRows, data?.items, budgetVal]);

  const handleSortHeader = (key: SortKey) => {
    if (sortBy === key) {
      setOrder((prev) => (prev === "desc" ? "asc" : "desc"));
    } else {
      setSortBy(key);
      // Closest to support & lowest price default ascending; scores/upside default descending
      setOrder(
        key === "dist_support" || key === "dist_bottom" || key === "dist_1y_low" || key === "ticker" || key === "sector"
          ? "asc"
          : "desc",
      );
    }
  };

  const handleOpenPaper = async (item: SRScanItem) => {
    setPaperBusy(true);
    try {
      await openPaperTrade({
        ticker: item.ticker,
        source: "support_resistance_scanner",
        strategy: `Support Bounce (${period.toUpperCase()})`,
        signal: "BUY",
        timeframe: "1d",
        score: Math.round(item.buy_score) / 10,
        confidence: item.buy_score >= 70 ? "HIGH" : item.buy_score >= 50 ? "MEDIUM" : "LOW",
        success_probability: Math.min(86, Math.max(48, Math.round(item.buy_score))),
        stop_loss: item.trade_plan.stop_loss,
        target_1: item.trade_plan.target_1,
        target_2: item.trade_plan.target_2,
        notes: item.report.headline,
      });
      toast.success(`Opened BUY Paper Trade for ${item.ticker}`, {
        description: `SL ${fmtInr(item.trade_plan.stop_loss)} · T1 ${fmtInr(item.trade_plan.target_1)}`,
      });
    } catch (e) {
      toast.error(errorMessage(e, `Failed to open paper trade for ${item.ticker}`));
    } finally {
      setPaperBusy(false);
    }
  };

  const sortArrow = (key: SortKey) => {
    if (sortBy !== key) return <ArrowDownUp className="h-3 w-3 opacity-35 inline ml-1" />;
    return order === "desc" ? (
      <ArrowDownWideNarrow className="h-3 w-3 text-primary inline ml-1" />
    ) : (
      <ArrowUpNarrowWide className="h-3 w-3 text-primary inline ml-1" />
    );
  };

  return (
    <div className="p-3 sm:p-5 max-w-[1460px] mx-auto space-y-3">
      {/* Page Header */}
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-2.5">
        <div>
          <div className="flex items-center gap-2 flex-wrap">
            <h1 className="text-xl sm:text-2xl font-bold tracking-tight flex items-center gap-2">
              <Target className="h-5 w-5 text-emerald-500" />
              Support &amp; Resistance Buy Screener
            </h1>
            <Badge variant="outline" className="font-mono text-xs">
              {activeUniverse}
            </Badge>
            <Badge variant="outline" className="text-[11px] border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300">
              Purchase / Buy-Only Focus
            </Badge>
          </div>
          <p className="text-xs text-muted-foreground mt-0.5">
            Finds stocks you can purchase near strong Support floors with clear upside to Resistance. Click any stock for the simple report &amp; chart.
          </p>
        </div>

        <div className="flex items-center gap-2 flex-wrap">
          <div className="inline-flex rounded-lg border border-border bg-muted/40 p-0.5">
            {(["1mo", "3mo", "6mo", "1y", "2y"] as PeriodMode[]).map((p) => (
              <button
                key={p}
                type="button"
                onClick={() => setPeriod(p)}
                className={`px-2.5 py-1 rounded-md text-xs font-mono font-medium transition-colors ${
                  period === p
                    ? "bg-background text-foreground shadow-xs"
                    : "text-muted-foreground hover:text-foreground"
                }`}
              >
                {p.toUpperCase()}
              </button>
            ))}
          </div>

          <Button
            type="button"
            variant="outline"
            size="sm"
            className="h-8 text-xs gap-1.5"
            disabled={refreshing}
            onClick={() => void fetchScan(true)}
          >
            <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
            {refreshing ? "Scanning…" : "Refresh"}
          </Button>
        </div>
      </div>

      {/* Summary Verdict Filter Pills */}
      {loading && !data ? (
        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-2" aria-busy="true">
          {[0, 1, 2, 3, 4].map((idx) => (
            <div key={idx} className="rounded-xl border border-border bg-card p-2.5 space-y-2 animate-pulse">
              <div className="h-3 w-24 rounded bg-muted" />
              <div className="h-6 w-12 rounded bg-muted" />
            </div>
          ))}
        </div>
      ) : data && (
        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-2">
          <button
            type="button"
            onClick={() => setVerdictFilter("ALL")}
            className={`rounded-xl border p-2.5 text-left transition-all ${
              verdictFilter === "ALL"
                ? "border-primary bg-primary/5 ring-1 ring-primary/30"
                : "border-border bg-card hover:bg-muted/40"
            }`}
          >
            <div className="text-[11px] text-muted-foreground font-medium">All Universe Stocks</div>
            <div className="text-lg font-bold tabular-nums">{data.counts.total}</div>
          </button>

          <button
            type="button"
            onClick={() => {
              setVerdictFilter("CONFIRMED_BOTTOM");
              setSortBy("bottom_score");
              setOrder("desc");
            }}
            title="True bottom support + >=2 closed-bar turnaround confirmations + LOW falling-knife risk + NOT extended"
            className={`rounded-md border p-2 text-left transition-all ${
              verdictFilter === "CONFIRMED_BOTTOM"
                ? "border-emerald-500 bg-emerald-500/15 ring-1 ring-emerald-500/50"
                : "border-emerald-500/30 bg-emerald-500/[0.04] hover:bg-emerald-500/10"
            }`}
          >
            <div className="text-[10px] uppercase tracking-wide text-emerald-500 font-semibold flex items-center gap-1">
              <CheckCircle2 className="h-3 w-3" /> Bottom Turn
            </div>
            <div className="flex items-baseline gap-1.5">
              <span className="text-lg font-bold tabular-nums text-emerald-500">
                {data.counts.confirmed_bottom ?? 0}
              </span>
              <span className="text-[10px] text-muted-foreground">{data.counts.true_bottom ?? 0} floors</span>
            </div>
          </button>

          <button
            type="button"
            onClick={() => {
              setVerdictFilter("PULLBACK_BUY");
              setSortBy("buy_score");
              setOrder("desc");
            }}
            title="Healthy stocks above 200-SMA pulling back 8-24% off highs onto SMA50/200 or Bull OB with >=2 confirmations"
            className={`rounded-md border p-2 text-left transition-all ${
              verdictFilter === "PULLBACK_BUY"
                ? "border-sky-500 bg-sky-500/15 ring-1 ring-sky-500/50"
                : "border-sky-500/30 bg-sky-500/[0.04] hover:bg-sky-500/10"
            }`}
          >
            <div className="text-[10px] uppercase tracking-wide text-sky-400 font-semibold flex items-center gap-1">
              <TrendingUp className="h-3 w-3" /> Pullback Buy
            </div>
            <div className="text-lg font-bold tabular-nums text-sky-400">
              {data.counts.pullback_buy ?? 0}
            </div>
          </button>

          <button
            type="button"
            onClick={() => setVerdictFilter("WAIT_PULLBACK")}
            className={`rounded-md border p-2 text-left transition-all ${
              verdictFilter === "WAIT_PULLBACK"
                ? "border-amber-500 bg-amber-500/10 ring-1 ring-amber-500/40"
                : "border-border bg-card hover:bg-muted/40"
            }`}
          >
            <div className="text-[10px] uppercase tracking-wide text-amber-500 font-semibold flex items-center gap-1">
              <Clock className="h-3 w-3" /> Extended / Wait
            </div>
            <div className="flex items-baseline gap-1.5">
              <span className="text-lg font-bold tabular-nums text-amber-500">
                {data.counts.wait_pullback}
              </span>
              <span className="text-[10px] text-muted-foreground">{data.counts.extended ?? 0} top-risk</span>
            </div>
          </button>

          <button
            type="button"
            onClick={() => setVerdictFilter("FALLING_KNIFE")}
            title="Stocks scoring >=60/100 breakdown risk — blocked from Bottom Buy & Long Signals"
            className={`rounded-md border p-2 text-left transition-all ${
              verdictFilter === "FALLING_KNIFE"
                ? "border-rose-500 bg-rose-500/15 ring-1 ring-rose-500/50"
                : "border-rose-500/30 bg-rose-500/[0.04] hover:bg-rose-500/10"
            }`}
          >
            <div className="text-[10px] uppercase tracking-wide text-rose-500 font-semibold flex items-center gap-1">
              <AlertTriangle className="h-3 w-3" /> Falling Knives
            </div>
            <div className="text-lg font-bold tabular-nums text-rose-500">
              {data.counts.falling_knife ?? 0}
            </div>
          </button>
        </div>
      )}

      {/* Controls Bar: Budget (Shares I Can Buy), Max Price, Search, Sector, Full Sorting & Ordering */}
      <Card>
        <CardContent className="p-3 grid grid-cols-2 sm:flex sm:flex-wrap items-end gap-2.5">
          <div className="col-span-2 w-full sm:w-[180px]">
            <label className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground block mb-1">
              Search Stock
            </label>
            <div className="relative">
              <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-muted-foreground" />
              <Input
                value={searchText}
                onChange={(e) => setSearchText(e.target.value)}
                placeholder="Ticker, name, sector"
                className="h-8 pl-8 text-xs"
              />
            </div>
          </div>

          <div className="w-full sm:w-[140px]">
            <label className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground block mb-1">
              My Buy Budget (₹)
            </label>
            <Input
              type="number"
              min={0}
              step={5000}
              value={budgetText}
              onChange={(e) => setBudgetText(e.target.value)}
              className="h-8 text-xs font-mono"
            />
          </div>

          <div className="w-full sm:w-[125px]">
            <label className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground block mb-1">
              Max Share Price (₹)
            </label>
            <Input
              type="number"
              min={0}
              placeholder="Any price"
              value={maxPriceText}
              onChange={(e) => setMaxPriceText(e.target.value)}
              className="h-8 text-xs font-mono"
            />
          </div>

          <div className="w-full sm:w-[140px]">
            <label className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground block mb-1">
              Max % Above Sup
            </label>
            <select
              value={maxDistPct == null ? "" : String(maxDistPct)}
              onChange={(e) => setMaxDistPct(e.target.value ? Number(e.target.value) : null)}
              className="h-8 w-full rounded-md border border-input bg-background px-2 text-xs outline-none"
            >
              <option value="">Any distance</option>
              <option value="1.5">&le; 1.5% above</option>
              <option value="2.5">&le; 2.5% above</option>
              <option value="4">&le; 4.0% above</option>
            </select>
          </div>

          <div className="w-full sm:w-[160px]">
            <label className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground block mb-1">
              Sector
            </label>
            <select
              value={sectorFilter}
              onChange={(e) => setSectorFilter(e.target.value)}
              className="h-8 w-full rounded-md border border-input bg-background px-2 text-xs outline-none"
            >
              <option value="ALL">All Sectors</option>
              {(data?.sectors || []).map((sec) => (
                <option key={sec} value={sec}>
                  {sec}
                </option>
              ))}
            </select>
          </div>

          <div className="w-full sm:w-[195px]">
            <label className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground block mb-1">
              Sort By
            </label>
            <select
              value={sortBy}
              onChange={(e) => {
                const key = e.target.value as SortKey;
                setSortBy(key);
                setOrder(
                  key === "dist_support" || key === "dist_bottom" || key === "dist_1y_low" || key === "ticker" || key === "sector"
                    ? "asc"
                    : "desc",
                );
              }}
              className="h-8 w-full rounded-md border border-input bg-background px-2 text-xs outline-none"
            >
              <option value="buy_score">Best Buy Score (0–100)</option>
              <option value="bottom_score">True Bottom Score (0–100)</option>
              <option value="dist_bottom">Closest to Bottom Floor (%)</option>
              <option value="dist_1y_low">Closest to 1Y Low (%)</option>
              <option value="dist_support">Closest to S1 (%)</option>
              <option value="upside_r1">Upside to Resistance (%)</option>
              <option value="rr_ratio">Best Risk:Reward (R:R)</option>
              <option value="support_strength">Strongest Support (Touches)</option>
              <option value="shares_affordable">Shares I Can Purchase</option>
              <option value="price">Share Price (₹)</option>
              <option value="change_pct">Today % Change</option>
              <option value="ticker">Ticker (A–Z)</option>
              <option value="sector">Sector</option>
            </select>
          </div>

          <div>
            <label className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground block mb-1">
              Order
            </label>
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="h-8 text-xs gap-1.5 font-mono"
              onClick={() => setOrder((prev) => (prev === "desc" ? "asc" : "desc"))}
            >
              {order === "desc" ? (
                <>
                  <ArrowDownWideNarrow className="h-3.5 w-3.5" /> High → Low
                </>
              ) : (
                <>
                  <ArrowUpNarrowWide className="h-3.5 w-3.5" /> Low → High
                </>
              )}
            </Button>
          </div>

          <label className="inline-flex items-center gap-1.5 h-8 px-2 text-xs cursor-pointer select-none">
            <input
              type="checkbox"
              checked={onlyAffordable}
              onChange={(e) => setOnlyAffordable(e.target.checked)}
              className="rounded border-border"
            />
            <span>Only stocks I can afford (&ge;1 share)</span>
          </label>

          <div className="col-span-2 sm:col-span-1 sm:ml-auto text-xs text-muted-foreground font-mono flex items-center gap-2">
            <span>
              Showing <strong className="text-foreground">{processedRows.length}</strong> setups
              {data?.generated_at_ist ? ` · ${data.generated_at_ist.slice(11, 19)} IST` : ""}
            </span>
            {refreshing && <Loader2 className="h-3.5 w-3.5 animate-spin text-primary" />}
          </div>
        </CardContent>
      </Card>

      {data && fetchError && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-700 dark:text-rose-300">
          <span className="flex items-center gap-1.5">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
            {fetchError} (showing last loaded scan)
          </span>
          <Button size="sm" variant="outline" className="h-6 px-2 text-[11px]" onClick={() => void fetchScan(true)}>
            Retry
          </Button>
        </div>
      )}

      {/* Main Content */}
      {loading && !data ? (
        <Card className="overflow-hidden py-0" aria-busy="true">
          <div className="p-3 border-b border-border bg-muted/30 flex items-center justify-between">
            <span className="text-xs font-mono text-muted-foreground">
              Scanning {activeUniverse.toUpperCase()} Support &amp; Resistance zones…
            </span>
            <Loader2 className="h-3.5 w-3.5 animate-spin text-primary" />
          </div>
          <div className="divide-y divide-border/60">
            {[0, 1, 2, 3, 4, 5, 6, 7].map((idx) => (
              <div key={idx} className="px-4 py-3 grid grid-cols-7 gap-3 animate-pulse items-center">
                <div className="col-span-2 space-y-1.5">
                  <div className="h-3.5 w-24 rounded bg-muted" />
                  <div className="h-2.5 w-36 rounded bg-muted/70" />
                </div>
                <div className="h-3.5 w-16 rounded bg-muted ml-auto" />
                <div className="h-3.5 w-14 rounded bg-muted ml-auto" />
                <div className="h-5 w-20 rounded bg-muted" />
                <div className="h-3.5 w-16 rounded bg-muted ml-auto" />
                <div className="h-3.5 w-16 rounded bg-muted ml-auto" />
              </div>
            ))}
          </div>
        </Card>
      ) : !data && fetchError ? (
        <Card className="border-rose-500/40 bg-rose-500/[0.04]">
          <CardContent className="py-10 text-center space-y-3">
            <AlertTriangle className="h-7 w-7 text-rose-500 mx-auto" />
            <div className="text-sm font-semibold">Failed to load Support &amp; Resistance screener</div>
            <p className="text-xs text-muted-foreground max-w-md mx-auto">{fetchError}</p>
            <Button size="sm" onClick={() => void fetchScan(true)}>
              Retry Scan
            </Button>
          </CardContent>
        </Card>
      ) : processedRows.length === 0 ? (
        <Card>
          <CardContent className="py-10 text-center space-y-2">
            <p className="text-sm text-muted-foreground">No buy candidates match your current filters.</p>
            <Button
              size="sm"
              variant="outline"
              onClick={() => {
                setSearchText("");
                setMaxPriceText("");
                setMaxDistPct(null);
                setSectorFilter("ALL");
                setVerdictFilter("ALL");
                setOnlyAffordable(false);
              }}
            >
              Reset Filters
            </Button>
          </CardContent>
        </Card>
      ) : (
        <Card className={`overflow-hidden py-0 transition-opacity ${refreshing && data ? "opacity-70" : ""}`}>
          <div className="overflow-x-auto max-h-[72vh]">
            <Table className="min-w-[760px]">
              <TableHeader className="sticky top-0 z-10 bg-card">
                <TableRow className="bg-muted/40">
                  <TableHead className="text-xs cursor-pointer" onClick={() => handleSortHeader("ticker")}>
                    Stock {sortArrow("ticker")}
                  </TableHead>
                  <TableHead className="text-xs text-right cursor-pointer" onClick={() => handleSortHeader("price")}>
                    Price {sortArrow("price")}
                  </TableHead>
                  <TableHead className="text-xs text-right cursor-pointer" onClick={() => handleSortHeader("shares_affordable")}>
                    Shares to Buy {sortArrow("shares_affordable")}
                  </TableHead>
                  <TableHead className="text-xs cursor-pointer" onClick={() => handleSortHeader(isBottomMode ? "bottom_score" : "buy_score")}>
                    Buy Verdict {sortArrow(isBottomMode ? "bottom_score" : "buy_score")}
                  </TableHead>
                  <TableHead className="text-xs">Desk Call</TableHead>
                  <TableHead className="text-xs text-right cursor-pointer" onClick={() => handleSortHeader(isBottomMode ? "dist_bottom" : "dist_support")}>
                    {isBottomMode ? "Bottom Floor" : "Support (S1)"} {sortArrow(isBottomMode ? "dist_bottom" : "dist_support")}
                  </TableHead>
                  <TableHead className="text-xs text-right cursor-pointer" onClick={() => handleSortHeader("upside_r1")}>
                    Resistance (R1) {sortArrow("upside_r1")}
                  </TableHead>
                  <TableHead className="text-xs text-right cursor-pointer" onClick={() => handleSortHeader("rr_ratio")}>
                    R:R &amp; SL {sortArrow("rr_ratio")}
                  </TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {processedRows.map((it) => {
                  const grade = bottomGradeBadge(it);
                  const chg = Number.isFinite(it.chg_pct) ? it.chg_pct : 0;
                  return (
                  <TableRow
                    key={it.ticker}
                    onClick={() => setSelectedTicker(it.ticker)}
                    title={`Open full Buy Report & Support/Resistance Chart for ${it.ticker}`}
                    className="cursor-pointer hover:bg-muted/50 transition-colors"
                  >
                    <TableCell className="py-2">
                      <div className="font-bold text-xs sm:text-sm">{it.ticker}</div>
                      <div className="text-[11px] text-muted-foreground truncate max-w-[165px]">
                        {it.name} · {it.sector}
                      </div>
                    </TableCell>

                    <TableCell className="py-2 text-right font-mono tabular-nums">
                      <div className="text-xs sm:text-sm font-semibold">{fmtInr(it.price)}</div>
                      <div
                        className={`text-[11px] ${
                          chg >= 0
                            ? "text-emerald-600 dark:text-emerald-400"
                            : "text-rose-600 dark:text-rose-400"
                        }`}
                      >
                        {Number.isFinite(it.chg_pct) ? `${it.chg_pct >= 0 ? "+" : ""}${it.chg_pct.toFixed(2)}%` : "—"}
                      </div>
                    </TableCell>

                    <TableCell className="py-2 text-right font-mono tabular-nums">
                      <div className="text-xs sm:text-sm font-bold text-foreground">
                        {it.purchasable_shares ?? 0} sh
                      </div>
                      <div className="text-[10px] text-muted-foreground">
                        {fmtInr(it.capital_used, 0)}
                      </div>
                    </TableCell>

                    <TableCell className="py-2">
                      <div className="flex items-center gap-1.5 flex-wrap">
                        <Badge variant="outline" className={`text-[10px] px-1.5 py-0 ${verdictBadgeClass(it.verdict)}`}>
                          {it.verdict_label}
                        </Badge>
                        <Badge variant="outline" className={`text-[10px] px-1.5 py-0 ${grade.cls}`}>
                          {grade.label}
                        </Badge>
                        <span className="font-mono text-xs font-bold">
                          {Math.round(isBottomMode && it.bottom_score != null ? it.bottom_score : it.buy_score)}
                        </span>
                      </div>
                      <div className="text-[10px] text-muted-foreground mt-0.5">
                        {it.range_pos_1y_pct != null && Number.isFinite(it.range_pos_1y_pct) ? `${it.range_pos_1y_pct.toFixed(0)}% of 1Y · ` : ""}
                        {it.breakdown_risk?.score != null ? `Knife ${Math.round(it.breakdown_risk.score)} · ` : ""}
                        {it.metrics?.rsi14 != null && Number.isFinite(it.metrics.rsi14) ? `RSI ${it.metrics.rsi14.toFixed(0)}` : it.metrics?.trend}
                      </div>
                    </TableCell>

                    <TableCell className="py-2">
                      {deskMap[it.ticker.toUpperCase()] ? (
                        <Link
                          href={`/predictor?symbol=${encodeURIComponent(it.ticker)}`}
                          onClick={(e) => e.stopPropagation()}
                          title={deskMap[it.ticker.toUpperCase()].summary}
                        >
                          <DecisionVerdictBadge
                            action={deskMap[it.ticker.toUpperCase()].action}
                            label={deskMap[it.ticker.toUpperCase()].action_label}
                          />
                        </Link>
                      ) : (
                        <span className="text-[10px] font-mono text-muted-foreground">—</span>
                      )}
                    </TableCell>

                    <TableCell className="py-2 text-right font-mono tabular-nums">
                      <div className="text-xs font-semibold text-emerald-600 dark:text-emerald-400">
                        {fmtInr(isBottomMode && it.bottom_support != null ? it.bottom_support : it.support_s1)}
                      </div>
                      <div className="text-[10px] text-muted-foreground">
                        {isBottomMode && it.dist_bottom_pct != null && Number.isFinite(it.dist_bottom_pct)
                          ? `${it.dist_bottom_pct.toFixed(1)}% above floor`
                          : it.dist_s1_pct != null && Number.isFinite(it.dist_s1_pct)
                            ? `${it.dist_s1_pct.toFixed(1)}% above · ${it.support_strength}x`
                            : "—"}
                      </div>
                    </TableCell>

                    <TableCell className="py-2 text-right font-mono tabular-nums">
                      <div className="text-xs font-semibold text-rose-600 dark:text-rose-400">
                        {fmtInr(it.resistance_r1)}
                      </div>
                      <div className="text-[10px] text-muted-foreground">
                        {it.upside_r1_pct != null && Number.isFinite(it.upside_r1_pct) ? `+${it.upside_r1_pct.toFixed(1)}% upside` : "—"}
                      </div>
                    </TableCell>

                    <TableCell className="py-2 text-right font-mono tabular-nums">
                      <div className="text-xs font-bold">
                        {it.trade_plan?.rr_ratio != null && Number.isFinite(it.trade_plan.rr_ratio) ? `1:${it.trade_plan.rr_ratio.toFixed(1)}` : "—"}
                      </div>
                      <div className="text-[10px] text-amber-600 dark:text-amber-400">
                        SL {fmtInr(it.trade_plan?.stop_loss)}
                      </div>
                    </TableCell>
                  </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </div>
        </Card>
      )}

      {/* Full Report + Support/Resistance Interactive Graph Modal */}
      <Dialog open={Boolean(selectedItem)} onOpenChange={(open) => !open && setSelectedTicker(null)}>
        <DialogContent className="w-[95vw] max-w-[95vw] sm:max-w-[92vw] xl:max-w-[1320px] max-h-[94vh] overflow-y-auto p-4 sm:p-6">
          {selectedItem && (
            <>
              <DialogHeader>
                <div className="flex flex-wrap items-start justify-between gap-3 pr-6">
                  <div>
                    <DialogTitle className="text-xl flex items-center gap-2 flex-wrap">
                      <span>{selectedItem.ticker}</span>
                      <Badge variant="outline" className={verdictBadgeClass(selectedItem.verdict)}>
                        {selectedItem.verdict_label} · Score {Math.round(selectedItem.buy_score)}/100
                      </Badge>
                      {deskMap[selectedItem.ticker.toUpperCase()] && (
                        <DecisionVerdictBadge
                          action={deskMap[selectedItem.ticker.toUpperCase()].action}
                          label={`Desk: ${deskMap[selectedItem.ticker.toUpperCase()].action_label}`}
                          conviction={deskMap[selectedItem.ticker.toUpperCase()].conviction_pct}
                        />
                      )}
                      <Badge variant="outline" className="font-mono text-xs">
                        {selectedItem.sector}
                      </Badge>
                    </DialogTitle>
                    <DialogDescription className="mt-1">
                      {selectedItem.name} · Current Price{" "}
                      <strong className="text-foreground">{fmtInr(selectedItem.price)}</strong> (
                      {selectedItem.chg_pct >= 0 ? "+" : ""}
                      {selectedItem.chg_pct.toFixed(2)}%)
                    </DialogDescription>
                  </div>
                </div>
              </DialogHeader>

              <div className="space-y-4">
                {/* 1. Plain-English "Should I Buy & What Is Causing It?" Report */}
                <div className="rounded-xl border border-emerald-500/35 bg-emerald-500/[0.04] p-3.5 space-y-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="font-semibold text-sm flex items-center gap-1.5">
                      <Info className="h-4 w-4 text-emerald-500" />
                      Simple Buy Report — What Should You Do &amp; Why?
                    </div>
                    {budgetVal > 0 && (
                      <div className="text-xs font-mono bg-background/80 border border-border rounded-md px-2.5 py-1">
                        Budget {fmtInr(budgetVal, 0)} →{" "}
                        <strong className="text-emerald-600 dark:text-emerald-400">
                          {selectedItem.purchasable_shares ?? 0} shares
                        </strong>{" "}
                        (Est. Risk {fmtInr(selectedItem.est_risk_inr, 0)} · Profit @ R1 +
                        {fmtInr(selectedItem.est_profit_r1_inr, 0)})
                      </div>
                    )}
                  </div>

                  <p className="text-xs sm:text-sm font-medium text-foreground">
                    {selectedItem.report.headline}
                  </p>

                  {selectedItem.report.causes.length > 0 && (
                    <div className="space-y-1">
                      <div className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                        What is causing this setup:
                      </div>
                      <ul className="space-y-1 text-xs text-muted-foreground">
                        {selectedItem.report.causes.map((c, idx) => (
                          <li key={idx} className="flex items-start gap-1.5">
                            <CheckCircle2 className="h-3.5 w-3.5 text-emerald-500 shrink-0 mt-0.5" />
                            <span>{c}</span>
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}

                  {selectedItem.report.caution_notes.length > 0 && (
                    <div className="space-y-1 pt-1 border-t border-border/60">
                      <div className="text-[11px] font-semibold uppercase tracking-wider text-amber-600 dark:text-amber-400">
                        Things to keep in mind:
                      </div>
                      <ul className="space-y-1 text-xs text-amber-700 dark:text-amber-300">
                        {selectedItem.report.caution_notes.map((n, idx) => (
                          <li key={idx} className="flex items-start gap-1.5">
                            <AlertTriangle className="h-3.5 w-3.5 shrink-0 mt-0.5" />
                            <span>{n}</span>
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>

                {/* 2. Interactive Candlestick Graph with Support & Resistance Lines */}
                <InteractiveStockChart
                  symbol={selectedItem.ticker}
                  height={500}
                  defaultInterval="1d"
                  defaultPeriod={period}
                  supportResistance={{
                    support: selectedItem.bottom_support ?? selectedItem.support_s1 ?? undefined,
                    resistance: selectedItem.resistance_r1 ?? undefined,
                    supports: [
                      ...(selectedItem.bottom_support != null &&
                      !selectedItem.supports.some((s) => Math.abs(s.level - selectedItem.bottom_support!) < 0.05)
                        ? [{ level: selectedItem.bottom_support, label: "Bottom Floor" }]
                        : []),
                      ...selectedItem.supports.map((s, i) => ({ level: s.level, label: `S${i + 1}` })),
                    ],
                    resistances: selectedItem.resistances.map((r, i) => ({ level: r.level, label: `R${i + 1}` })),
                    pivot: selectedItem.pivot_points?.pivot,
                  }}
                  tradePlanLines={{
                    entry: selectedItem.trade_plan.entry,
                    stopLoss: selectedItem.trade_plan.stop_loss,
                    target1: selectedItem.trade_plan.target_1,
                    target2: selectedItem.trade_plan.target_2,
                  }}
                />

                {/* 3. Purchase Plan + Support / Resistance Zones + Useful Indicator Metrics */}
                <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                  {/* Support Levels */}
                  <div className="rounded-xl border border-emerald-500/30 bg-card p-3 space-y-2">
                    <div className="text-xs font-bold text-emerald-600 dark:text-emerald-400 uppercase tracking-wider">
                      Support Floors (Buy Zones)
                    </div>
                    {selectedItem.supports.length === 0 ? (
                      <p className="text-xs text-muted-foreground">No support zones detected</p>
                    ) : (
                      <div className="space-y-2">
                        {selectedItem.supports.map((s, idx) => (
                          <div key={idx} className="text-xs border-b border-border/50 pb-1.5 last:border-0 last:pb-0">
                            <div className="flex items-center justify-between font-mono font-semibold">
                              <span>S{idx + 1}: {fmtInr(s.level)}</span>
                              <span className="text-muted-foreground">-{s.distance_pct.toFixed(1)}%</span>
                            </div>
                            <div className="text-[11px] text-muted-foreground">
                              Tested {s.strength}x
                              {s.confluence && s.confluence.length > 0 ? ` · ${s.confluence.join(", ")}` : ""}
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>

                  {/* Resistance Levels */}
                  <div className="rounded-xl border border-rose-500/30 bg-card p-3 space-y-2">
                    <div className="text-xs font-bold text-rose-600 dark:text-rose-400 uppercase tracking-wider">
                      Resistance Ceilings (Targets)
                    </div>
                    {selectedItem.resistances.length === 0 ? (
                      <p className="text-xs text-muted-foreground">No resistance zones detected</p>
                    ) : (
                      <div className="space-y-2">
                        {selectedItem.resistances.map((r, idx) => (
                          <div key={idx} className="text-xs border-b border-border/50 pb-1.5 last:border-0 last:pb-0">
                            <div className="flex items-center justify-between font-mono font-semibold">
                              <span>R{idx + 1}: {fmtInr(r.level)}</span>
                              <span className="text-emerald-600 dark:text-emerald-400">+{r.distance_pct.toFixed(1)}%</span>
                            </div>
                            <div className="text-[11px] text-muted-foreground">
                              Tested {r.strength}x
                              {r.confluence && r.confluence.length > 0 ? ` · ${r.confluence.join(", ")}` : ""}
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>

                  {/* Useful Metrics & Buy Plan */}
                  <div className="rounded-xl border border-border bg-card p-3 space-y-1.5 text-xs">
                    <div className="text-xs font-bold uppercase tracking-wider text-muted-foreground mb-1">
                      Buy Plan &amp; Simple Metrics
                    </div>
                    <div className="flex justify-between">
                      <span className="text-muted-foreground">Buy Now / Ideal Dip:</span>
                      <span className="font-mono font-semibold">
                        {fmtInr(selectedItem.trade_plan.entry)} / {fmtInr(selectedItem.trade_plan.ideal_entry)}
                      </span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-muted-foreground">Stop-Loss (Below S1):</span>
                      <span className="font-mono font-semibold text-amber-600 dark:text-amber-400">
                        {fmtInr(selectedItem.trade_plan.stop_loss)} (-{selectedItem.trade_plan.risk_pct.toFixed(1)}%)
                      </span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-muted-foreground">Target 1 / Target 2:</span>
                      <span className="font-mono font-semibold text-emerald-600 dark:text-emerald-400">
                        {fmtInr(selectedItem.trade_plan.target_1)} / {fmtInr(selectedItem.trade_plan.target_2)}
                      </span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-muted-foreground">Risk : Reward:</span>
                      <span className="font-mono font-bold">1:{selectedItem.trade_plan.rr_ratio.toFixed(1)}</span>
                    </div>
                    <div className="flex justify-between pt-1 border-t border-border/50">
                      <span className="text-muted-foreground">RSI (14):</span>
                      <span className={`font-medium ${describeRsi(selectedItem.metrics.rsi14).cls}`}>
                        {describeRsi(selectedItem.metrics.rsi14).label}
                      </span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-muted-foreground">Trend (50 / 200 SMA):</span>
                      <span className="font-medium">{selectedItem.metrics.trend}</span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-muted-foreground">Volume vs Avg:</span>
                      <span className="font-mono">{selectedItem.metrics.volume_ratio.toFixed(1)}×</span>
                    </div>
                    {selectedItem.range_pos_1y_pct != null && (
                      <div className="flex justify-between">
                        <span className="text-muted-foreground">1Y Range Position:</span>
                        <span className="font-mono font-semibold">
                          {selectedItem.range_pos_1y_pct.toFixed(0)}% ({fmtInr(selectedItem.low_1y, 0)}–{fmtInr(selectedItem.high_1y, 0)})
                        </span>
                      </div>
                    )}
                    {selectedItem.best_bull_ob && (
                      <div className="flex justify-between">
                        <span className="text-muted-foreground">Bullish Order Block:</span>
                        <span className="font-mono">
                          {fmtInr(selectedItem.best_bull_ob.bot)}–{fmtInr(selectedItem.best_bull_ob.top)}
                        </span>
                      </div>
                    )}
                  </div>
                </div>

                {/* Action Buttons */}
                <div className="flex flex-wrap items-center justify-end gap-2 pt-2 border-t border-border">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="gap-1.5"
                    onClick={() => setSizeItem(selectedItem)}
                  >
                    <Calculator className="h-3.5 w-3.5" /> Size Trade
                  </Button>
                  <Link
                    href={`/analysis?ticker=${encodeURIComponent(selectedItem.ticker)}`}
                    className={buttonVariants({ variant: "outline", size: "sm", className: "gap-1.5" })}
                  >
                    <ExternalLink className="h-3.5 w-3.5" /> Deep AI Analysis
                  </Link>
                  <Button
                    type="button"
                    size="sm"
                    disabled={paperBusy}
                    className="gap-1.5"
                    onClick={() => void handleOpenPaper(selectedItem)}
                  >
                    <ShieldCheck className="h-3.5 w-3.5" />
                    {paperBusy ? "Opening…" : "Open BUY Paper Trade"}
                  </Button>
                </div>
              </div>
            </>
          )}
        </DialogContent>
      </Dialog>

      <PositionSizeCalculator
        open={Boolean(sizeItem)}
        onClose={() => setSizeItem(null)}
        ticker={sizeItem?.ticker}
        defaultEntry={sizeItem?.trade_plan?.entry}
        defaultSL={sizeItem?.trade_plan?.stop_loss}
        defaultTarget={sizeItem?.trade_plan?.target_1}
      />
    </div>
  );
}
