"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import dynamic from "next/dynamic";
import Link from "next/link";
import {
  deleteTredyeConfig,
  getOrderBlockTerminal,
  openPaperTrade,
  saveTredyeConfig,
  testTredyeConnection,
} from "@/lib/api";
import { useRecommendationWorkflowStore } from "@/lib/store";
import { UniversePicker } from "@/components/UniversePicker";
import {
  VolumeLadderTile,
  type OrderBlockItem,
  type OrderBlockTerminalResponse,
} from "@/components/orderblocks/VolumeLadderTile";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { errorMessage } from "@/lib/utils";
import { toast } from "sonner";
import {
  Activity,
  Award,
  BookOpen,
  CandlestickChart,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Flame,
  Info,
  Layers,
  Link2,
  RefreshCw,
  Search,
  ShieldAlert,
  Sparkles,
  Target,
  TrendingDown,
  TrendingUp,
  Zap,
} from "lucide-react";

const StockChartDialog = dynamic(
  () => import("@/components/charts/StockChartDialog").then((m) => m.StockChartDialog),
  { ssr: false, loading: () => <div className="h-[400px] animate-pulse rounded-md bg-muted" /> },
);

type IntervalMode = "15m" | "1h" | "4h" | "1d";
type SortMode = "SETUP_SCORE" | "MAX_GAINS" | "FLOW_SCORE";
type SideMode = "ALL" | "BULL" | "BEAR";

function RadialScoreRing({
  score,
  bull,
  size = 54,
}: {
  score: number;
  bull: boolean;
  size?: number;
}) {
  const clamped = Math.max(0, Math.min(100, score));
  const r = (size - 8) / 2;
  const circ = 2 * Math.PI * r;
  const dash = (clamped / 100) * circ;
  const strokeColor = bull ? "#19E58C" : "#FF3B5C";

  return (
    <div
      className="relative inline-flex items-center justify-center shrink-0"
      style={{ width: size, height: size }}
      title={`Setup Score ${clamped.toFixed(1)}/100 (60% Flow + 20% Momentum + 20% OB Proximity)`}
    >
      <svg width={size} height={size} className="-rotate-90">
        <circle
          cx={size / 2}
          cy={size / 2}
          r={r}
          fill="none"
          stroke="currentColor"
          strokeWidth={4}
          className="text-muted/40"
        />
        <circle
          cx={size / 2}
          cy={size / 2}
          r={r}
          fill="none"
          stroke={strokeColor}
          strokeWidth={4}
          strokeDasharray={`${dash} ${circ}`}
          strokeLinecap="round"
        />
      </svg>
      <span className="absolute text-xs font-bold font-mono tabular-nums">
        {Math.round(clamped)}
      </span>
    </div>
  );
}

function FlowPips({
  checks,
  agree,
  total,
}: {
  checks?: { key: string; label: string; dir: number }[];
  agree: number;
  total: number;
}) {
  const list = checks && checks.length > 0 ? checks : Array.from({ length: total || 5 }, (_, i) => ({
    key: String(i),
    label: `Check ${i + 1}`,
    dir: i < agree ? 1 : 0,
  }));

  return (
    <div className="inline-flex items-center gap-1" title={`${agree}/${total} flow checks aligned`}>
      {list.map((c) => (
        <span
          key={c.key}
          title={`${c.label}: ${c.dir > 0 ? "BULL" : c.dir < 0 ? "BEAR" : "NEUTRAL"}`}
          className={`h-2 w-2 rounded-full ${
            c.dir > 0
              ? "bg-emerald-400 shadow-[0_0_6px_rgba(25,229,140,0.8)]"
              : c.dir < 0
                ? "bg-rose-500 shadow-[0_0_6px_rgba(255,59,92,0.8)]"
                : "bg-slate-500/40"
          }`}
        />
      ))}
      <span className="ml-1 text-[10px] font-mono font-semibold text-muted-foreground">
        {agree}/{total}
      </span>
    </div>
  );
}

function obStatusBadge(status?: string) {
  switch (status) {
    case "IN_ZONE":
      return "border-emerald-500/50 bg-emerald-500/15 text-emerald-500 dark:text-emerald-300";
    case "RETESTED_HELD":
      return "border-sky-500/50 bg-sky-500/15 text-sky-600 dark:text-sky-300";
    case "UNTESTED":
      return "border-amber-500/40 bg-amber-500/15 text-amber-600 dark:text-amber-300";
    default:
      return "border-border bg-muted text-muted-foreground";
  }
}

export default function OrderBlocksPage() {
  const { universe: activeUniverse, setUniverse: setActiveUniverse } = useRecommendationWorkflowStore();

  const [interval, setIntervalMode] = useState<IntervalMode>("1d");
  const [sortMode, setSortMode] = useState<SortMode>("SETUP_SCORE");
  const [sideMode, setSideMode] = useState<SideMode>("ALL");
  const [sectorFilter, setSectorFilter] = useState<string>("ALL");
  const [minAgree, setMinAgree] = useState<number>(0);
  const [minQuality, setMinQuality] = useState<number>(0);
  const [searchText, setSearchText] = useState<string>("");

  const [data, setData] = useState<OrderBlockTerminalResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [refreshing, setRefreshing] = useState<boolean>(false);
  const [autoPoll, setAutoPoll] = useState<boolean>(false);
  const [showGuide, setShowGuide] = useState<boolean>(true);

  const [chartItem, setChartItem] = useState<OrderBlockItem | null>(null);
  const [inspectItem, setInspectItem] = useState<OrderBlockItem | null>(null);
  const [tredyeModalOpen, setTredyeModalOpen] = useState<boolean>(false);
  const [paperBusyTicker, setPaperBusyTicker] = useState<string | null>(null);

  // Tredye connect form state
  const [tdEmail, setTdEmail] = useState("");
  const [tdPassword, setTdPassword] = useState("");
  const [tdCookie, setTdCookie] = useState("");
  const [tdEnabled, setTdEnabled] = useState(true);
  const [tdBusy, setTdBusy] = useState(false);

  const fetchTerminal = useCallback(
    async (forceRefresh = false) => {
      if (forceRefresh) setRefreshing(true);
      else setLoading((prev) => (data ? prev : true));

      try {
        const res = (await getOrderBlockTerminal({
          universe: activeUniverse,
          interval,
          sort: sortMode,
          side: sideMode,
          sector: sectorFilter,
          min_agree: minAgree,
          min_quality: minQuality,
          top_n: 24,
          force_refresh: forceRefresh,
          use_tredye: tdEnabled,
        })) as OrderBlockTerminalResponse;
        setData(res);
      } catch (e) {
        toast.error(errorMessage(e, "Failed to load Order Block terminal"));
      } finally {
        setLoading(false);
        setRefreshing(false);
      }
    },
    [activeUniverse, interval, sortMode, sideMode, sectorFilter, minAgree, minQuality, tdEnabled], // eslint-disable-line react-hooks/exhaustive-deps
  );

  useEffect(() => {
    void fetchTerminal(false);
  }, [fetchTerminal]);

  useEffect(() => {
    if (!autoPoll) return;
    const id = window.setInterval(() => {
      if (document.visibilityState === "visible") {
        void fetchTerminal(true);
      }
    }, 60_000);
    return () => window.clearInterval(id);
  }, [autoPoll, fetchTerminal]);

  const handleSaveTredye = async () => {
    setTdBusy(true);
    try {
      await saveTredyeConfig({
        email: tdEmail.trim() || undefined,
        password: tdPassword || undefined,
        cookie: tdCookie.trim() || undefined,
        enabled: tdEnabled,
      });
      const tested = (await testTredyeConnection()) as { ok: boolean; matched_count: number; tredye?: { last_error?: string } };
      if (tested.ok) {
        toast.success(`Tredye connected (${tested.matched_count} live symbols)`);
      } else {
        toast.info("Tredye settings saved", {
          description: tested.tredye?.last_error || "Feed will auto-merge when reachable.",
        });
      }
      setTdPassword("");
      setTredyeModalOpen(false);
      void fetchTerminal(true);
    } catch (e) {
      toast.error(errorMessage(e, "Unable to save Tredye configuration"));
    } finally {
      setTdBusy(false);
    }
  };

  const handleClearTredye = async () => {
    setTdBusy(true);
    try {
      await deleteTredyeConfig();
      setTdEmail("");
      setTdPassword("");
      setTdCookie("");
      toast.success("Cleared saved Tredye credentials");
      setTredyeModalOpen(false);
      void fetchTerminal(false);
    } catch (e) {
      toast.error(errorMessage(e, "Failed to clear Tredye credentials"));
    } finally {
      setTdBusy(false);
    }
  };

  const handleOpenPaper = async (item: OrderBlockItem) => {
    setPaperBusyTicker(item.ticker);
    try {
      const isBull = item.aligned_side === "BULL";
      const sl = item.order_block?.ob_sl ?? item.trade_plan?.ob_sl;
      const t1 = item.trade_plan?.target_1;
      const t2 = item.trade_plan?.target_2;
      await openPaperTrade({
        ticker: item.ticker,
        source: "orderblocks_terminal",
        strategy: `OrderBlock (${interval.toUpperCase()})`,
        signal: isBull ? "BUY" : "SELL",
        timeframe: interval === "4h" ? "4h" : "1d",
        score: Math.round(item.setup_score) / 10,
        confidence: item.setup_score >= 70 ? "HIGH" : item.setup_score >= 50 ? "MEDIUM" : "LOW",
        success_probability: Math.min(88, Math.max(45, Math.round(item.setup_score))),
        stop_loss: sl ?? undefined,
        target_1: t1,
        target_2: t2,
        notes: `Setup ${item.setup_score} · Flow ${item.flow_confluence.label} · OB ${
          item.order_block ? `₹${item.order_block.bot}-${item.order_block.top} (${item.order_block.status})` : "N/A"
        }`,
      });
      toast.success(`Opened Paper Trade for ${item.ticker}`, {
        description: `OB SL ₹${sl ?? "—"} · T1 ₹${t1 ?? "—"}`,
      });
    } catch (e) {
      toast.error(errorMessage(e, `Failed to open paper trade for ${item.ticker}`));
    } finally {
      setPaperBusyTicker(null);
    }
  };

  const filterSearch = useCallback(
    (list: OrderBlockItem[]) => {
      const q = searchText.trim().toUpperCase();
      if (!q) return list;
      return list.filter(
        (it) =>
          it.ticker.toUpperCase().includes(q) ||
          it.name.toUpperCase().includes(q) ||
          it.sector.toUpperCase().includes(q),
      );
    },
    [searchText],
  );

  const heroBullTickers = useMemo(
    () => new Set((data?.hero_bulls || []).map((h) => h.ticker)),
    [data?.hero_bulls],
  );
  const heroBearTickers = useMemo(
    () => new Set((data?.hero_bears || []).map((h) => h.ticker)),
    [data?.hero_bears],
  );

  const heroBulls = useMemo(() => filterSearch(data?.hero_bulls || []), [data?.hero_bulls, filterSearch]);
  const heroBears = useMemo(() => filterSearch(data?.hero_bears || []), [data?.hero_bears, filterSearch]);

  const contenderBulls = useMemo(
    () => filterSearch((data?.bulls || []).filter((it) => !heroBullTickers.has(it.ticker))),
    [data?.bulls, heroBullTickers, filterSearch],
  );
  const contenderBears = useMemo(
    () => filterSearch((data?.bears || []).filter((it) => !heroBearTickers.has(it.ticker))),
    [data?.bears, heroBearTickers, filterSearch],
  );

  const availableSectors = useMemo(
    () => (data?.pulse?.sectors || []).map((s) => s.sector),
    [data?.pulse?.sectors],
  );

  const renderStockCard = (item: OrderBlockItem, isHero: boolean) => {
    const isBull = item.aligned_side === "BULL";
    const fc = item.flow_confluence;
    const ob = item.order_block;
    const accentRing = isBull
      ? isHero
        ? "border-emerald-500/45 bg-gradient-to-br from-emerald-500/[0.06] via-card to-card shadow-[0_0_24px_rgba(25,229,140,0.06)]"
        : "border-border hover:border-emerald-500/40 bg-card"
      : isHero
        ? "border-rose-500/45 bg-gradient-to-br from-rose-500/[0.06] via-card to-card shadow-[0_0_24px_rgba(255,59,92,0.06)]"
        : "border-border hover:border-rose-500/40 bg-card";

    return (
      <div
        key={`${item.aligned_side}-${item.ticker}`}
        className={`rounded-xl border p-3.5 transition-all space-y-2.5 ${accentRing}`}
      >
        {/* Top Row: Ticker + Radial Setup Score */}
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-1.5">
              {isHero && (
                <Badge
                  className={`h-5 px-1.5 text-[10px] font-bold ${
                    isBull
                      ? "bg-emerald-500/20 text-emerald-500 dark:text-emerald-300 border-emerald-500/40"
                      : "bg-rose-500/20 text-rose-500 dark:text-rose-300 border-rose-500/40"
                  }`}
                  variant="outline"
                >
                  #{item.hero_rank} HERO
                </Badge>
              )}
              <button
                type="button"
                onClick={() => setInspectItem(item)}
                className="text-base font-bold tracking-tight hover:underline text-left"
              >
                {item.ticker}
              </button>
              <Badge variant="secondary" className="text-[10px] px-1.5 h-4">
                {item.sector}
              </Badge>
              {item.buildup && (
                <Badge
                  variant="outline"
                  className="text-[10px] px-1.5 h-4 border-sky-500/40 text-sky-500 dark:text-sky-300"
                >
                  {item.buildup}
                </Badge>
              )}
            </div>

            <div className="flex flex-wrap items-baseline gap-2">
              <span className="text-sm font-mono font-semibold tabular-nums">
                ₹{item.price.toFixed(2)}
              </span>
              <span
                className={`text-xs font-mono font-bold tabular-nums ${
                  item.chg_pct >= 0 ? "text-emerald-500 dark:text-emerald-400" : "text-rose-500 dark:text-rose-400"
                }`}
              >
                {item.chg_pct >= 0 ? "+" : ""}
                {item.chg_pct.toFixed(2)}%
              </span>
              <FlowPips checks={fc.checks} agree={fc.agree} total={fc.total_checks} />
            </div>
          </div>

          <RadialScoreRing score={item.setup_score} bull={isBull} size={isHero ? 52 : 44} />
        </div>

        {/* Volume-at-Price Interactive Ladder */}
        <VolumeLadderTile
          ladder={item.ladder}
          ob={ob}
          side={item.aligned_side}
          ltp={item.price}
          vwap={fc.vwap}
          compact={!isHero}
        />

        {/* Order Block & Order-Flow Telemetry */}
        <div className="grid grid-cols-2 gap-1.5 text-[11px]">
          <div className="rounded-md border border-border/70 bg-muted/25 px-2 py-1.5">
            <div className="flex items-center justify-between gap-1 text-[10px] text-muted-foreground">
              <span>OB Zone</span>
              {ob && (
                <Badge variant="outline" className={`h-4 px-1 text-[9px] ${obStatusBadge(ob.status)}`}>
                  {ob.status} · Q{ob.quality}
                </Badge>
              )}
            </div>
            <div className="mt-0.5 font-mono font-semibold truncate">
              {ob ? `₹${ob.bot}–${ob.top}` : "No active OB"}
            </div>
          </div>

          <div className="rounded-md border border-border/70 bg-muted/25 px-2 py-1.5">
            <div className="flex items-center justify-between gap-1 text-[10px] text-muted-foreground">
              <span>OB Stop / Flow</span>
              <span className="uppercase text-[9px]">{item.flow_source}</span>
            </div>
            <div className="mt-0.5 flex items-center justify-between font-mono font-semibold">
              <span className="text-amber-500 dark:text-amber-300">
                SL ₹{ob?.ob_sl ?? item.trade_plan?.ob_sl ?? "—"}
              </span>
              <span className={fc.rupee_flow_cr && fc.rupee_flow_cr >= 0 ? "text-emerald-400" : "text-rose-400"}>
                {(fc.rupee_flow_cr ?? 0) >= 0 ? "+" : ""}
                {(fc.rupee_flow_cr ?? 0).toFixed(1)}Cr
              </span>
            </div>
          </div>
        </div>

        {/* Bottom Micro Metrics + Action Buttons */}
        <div className="flex flex-wrap items-center justify-between gap-1.5 pt-0.5">
          <div className="flex flex-wrap items-center gap-2 text-[10px] font-mono text-muted-foreground">
            <span>Buy {fc.buy_pct != null ? `${fc.buy_pct.toFixed(0)}%` : "—"}</span>
            {fc.book_imbalance_pct != null && (
              <span>
                Book{" "}
                <strong className={fc.book_imbalance_pct >= 0 ? "text-emerald-400" : "text-rose-400"}>
                  {fc.book_imbalance_pct >= 0 ? "+" : ""}
                  {fc.book_imbalance_pct.toFixed(0)}%
                </strong>
              </span>
            )}
            {ob?.dist_pct != null && <span>Dist {ob.dist_pct.toFixed(1)}%</span>}
          </div>

          <div className="flex items-center gap-1">
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="h-7 px-2 text-[11px] gap-1"
              onClick={() => setInspectItem(item)}
            >
              <Info className="h-3 w-3" /> Learn
            </Button>
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="h-7 px-2 text-[11px] gap-1"
              onClick={() => setChartItem(item)}
            >
              <CandlestickChart className="h-3 w-3" /> Chart
            </Button>
            <Button
              type="button"
              variant="secondary"
              size="sm"
              className="h-7 px-2 text-[11px] gap-1"
              disabled={paperBusyTicker === item.ticker}
              onClick={() => void handleOpenPaper(item)}
            >
              <Target className="h-3 w-3" />
              {paperBusyTicker === item.ticker ? "…" : "Paper"}
            </Button>
          </div>
        </div>
      </div>
    );
  };

  return (
    <div className="p-4 sm:p-6 space-y-5 max-w-[1440px] mx-auto">
      {/* Header & Feed Connectivity */}
      <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-2xl font-bold tracking-tight flex items-center gap-2">
              <Layers className="h-6 w-6 text-primary" />
              Order Blocks &amp; Flow Confluence
            </h1>
            <Badge variant="outline" className="text-[10px] font-mono">
              ₹0 AI Credits
            </Badge>
            {data?.market_open && (
              <Badge className="bg-emerald-500/20 text-emerald-400 border-emerald-500/40 text-[10px]" variant="outline">
                LIVE SESSION
              </Badge>
            )}
          </div>
          <p className="text-xs sm:text-sm text-muted-foreground mt-0.5">
            Visual institutional Order Block scanner with 70% Value-Area ladders, DhanHQ v2 depth imbalance, and optional Tredye order-flow fusion.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {/* Feed Status Badges */}
          <Link href="/dhan">
            <Badge
              variant="outline"
              className={`h-7 px-2.5 gap-1.5 text-xs cursor-pointer ${
                data?.feeds?.dhan?.active
                  ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-500 dark:text-emerald-300"
                  : data?.feeds?.dhan?.configured
                    ? "border-amber-500/40 bg-amber-500/10 text-amber-500"
                    : "border-border text-muted-foreground"
              }`}
            >
              <Zap className="h-3 w-3" />
              DhanHQ v2{" "}
              {data?.feeds?.dhan?.active
                ? `(${data.feeds.dhan.depth_symbols} depth)`
                : data?.feeds?.dhan?.configured
                  ? "(Ready)"
                  : "(Connect)"}
            </Badge>
          </Link>

          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => setTredyeModalOpen(true)}
            className={`h-7 px-2.5 text-xs gap-1.5 ${
              (data?.feeds?.tredye?.matched_symbols || 0) > 0
                ? "border-sky-500/40 bg-sky-500/10 text-sky-500 dark:text-sky-300"
                : ""
            }`}
          >
            <Link2 className="h-3 w-3" />
            Tredye{" "}
            {(data?.feeds?.tredye?.matched_symbols || 0) > 0
              ? `Live (${data?.feeds?.tredye?.matched_symbols})`
              : data?.feeds?.tredye?.configured
                ? "(Configured)"
                : "(Optional)"}
          </Button>

          <Button
            type="button"
            variant={showGuide ? "secondary" : "outline"}
            size="sm"
            className="h-7 px-2.5 text-xs gap-1"
            onClick={() => setShowGuide((v) => !v)}
          >
            <BookOpen className="h-3.5 w-3.5" />
            Learn Guide
            {showGuide ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />}
          </Button>

          <Button
            type="button"
            variant={autoPoll ? "default" : "outline"}
            size="sm"
            className="h-7 px-2.5 text-xs gap-1"
            onClick={() => setAutoPoll((v) => !v)}
            title="Auto-refresh every 60 seconds"
          >
            <Activity className="h-3.5 w-3.5" />
            {autoPoll ? "Auto 60s: ON" : "Auto 60s"}
          </Button>

          <Button
            type="button"
            size="sm"
            className="h-7 px-3 text-xs gap-1"
            disabled={refreshing}
            onClick={() => void fetchTerminal(true)}
          >
            <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
            {refreshing ? "Scanning…" : "Refresh"}
          </Button>
        </div>
      </div>

      {/* Interactive Learning Guide */}
      {showGuide && (
        <Card className="border-primary/25 bg-gradient-to-r from-primary/[0.04] via-card to-card">
          <CardHeader className="pb-2 pt-3.5 px-4">
            <CardTitle className="text-sm font-semibold flex items-center gap-2">
              <BookOpen className="h-4 w-4 text-primary" />
              How to Read This Visual Terminal (Trade &amp; Learn Playbook)
            </CardTitle>
          </CardHeader>
          <CardContent className="px-4 pb-4 grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-3 text-xs">
            <div className="rounded-lg border border-border/70 bg-card/60 p-2.5 space-y-1">
              <div className="font-semibold flex items-center gap-1.5 text-emerald-500 dark:text-emerald-300">
                <span className="h-2.5 w-2.5 rounded-xs bg-emerald-400 inline-block" />
                1. Order Block Box (₹bot–top)
              </div>
              <p className="text-muted-foreground leading-relaxed">
                The last opposite candle right before a 1.8×+ impulse breakout.{" "}
                <strong>IN_ZONE</strong> means price is resting right inside institutional demand/supply now;{" "}
                <strong>UNTESTED</strong> means first pullback hasn&apos;t arrived yet.
              </p>
            </div>

            <div className="rounded-lg border border-border/70 bg-card/60 p-2.5 space-y-1">
              <div className="font-semibold flex items-center gap-1.5 text-sky-500 dark:text-sky-300">
                <span className="h-2.5 w-2.5 rounded-xs bg-white border border-slate-400 inline-block" />
                2. VAP Ladder, POC &amp; 70% VA
              </div>
              <p className="text-muted-foreground leading-relaxed">
                Horizontal rows show Volume-at-Price scaled uniformly at <strong>4× average bin volume</strong>.
                Green/Red splits Buy vs Sell pressure. White <strong>POC</strong> is highest-volume price; left blue bar is the{" "}
                <strong>70% Value Area</strong>; dotted blue line is <strong>VWAP</strong>.
              </p>
            </div>

            <div className="rounded-lg border border-border/70 bg-card/60 p-2.5 space-y-1">
              <div className="font-semibold flex items-center gap-1.5 text-foreground">
                <span className="inline-flex gap-0.5">
                  <span className="h-2 w-2 rounded-full bg-emerald-400" />
                  <span className="h-2 w-2 rounded-full bg-emerald-400" />
                  <span className="h-2 w-2 rounded-full bg-emerald-400" />
                </span>
                3. Setup Score &amp; 5-Check Flow
              </div>
              <p className="text-muted-foreground leading-relaxed">
                5 pips check: <code>LTP&gt;VWAP</code>, <code>LTP&gt;POC</code>, <code>Buy%&gt;50</code>,{" "}
                <code>CVD&gt;0</code>, and <code>Dhan Book Imb&gt;0</code>.{" "}
                <strong>Setup Score (0–100)</strong> weights 60% Flow + 20% Momentum + 20% OB Proximity×Quality.
              </p>
            </div>

            <div className="rounded-lg border border-border/70 bg-card/60 p-2.5 space-y-1">
              <div className="font-semibold flex items-center gap-1.5 text-amber-500 dark:text-amber-300">
                <ShieldAlert className="h-3.5 w-3.5" />
                4. OB Far-Edge Stop-Loss
              </div>
              <p className="text-muted-foreground leading-relaxed">
                Instead of a tight stop inside noise, <strong>OB SL</strong> sits{" "}
                <code>0.5 × ATR</code> past the far edge of the OB box (<code>bot - 0.5×ATR</code> for longs), letting institutional demand absorb wicks before stopping out.
              </p>
            </div>
          </CardContent>
        </Card>
      )}

      {/* Market Pulse & Sector Strip */}
      {data?.pulse && (
        <Card className="border-border/80 bg-card/80">
          <CardContent className="p-3.5 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex flex-wrap items-center gap-3 text-xs">
                <div className="font-semibold flex items-center gap-1.5">
                  <Flame className="h-4 w-4 text-primary" />
                  Market Pulse ({data.pulse.total} stocks · {interval.toUpperCase()})
                </div>
                <span className="font-mono text-emerald-500 dark:text-emerald-400 font-semibold">
                  {data.pulse.n_bull} BULL ({data.pulse.bull_pct}%)
                </span>
                <span className="font-mono text-rose-500 dark:text-rose-400 font-semibold">
                  {data.pulse.n_bear} BEAR ({(100 - data.pulse.bull_pct).toFixed(1)}%)
                </span>
                {data.pulse.top_bull_sector && (
                  <button
                    type="button"
                    onClick={() =>
                      setSectorFilter((cur) =>
                        cur === data.pulse.top_bull_sector?.sector ? "ALL" : data.pulse.top_bull_sector?.sector || "ALL",
                      )
                    }
                    className="inline-flex items-center gap-1 rounded-full border border-emerald-500/35 bg-emerald-500/10 px-2 py-0.5 text-[11px] text-emerald-500 dark:text-emerald-300 hover:bg-emerald-500/20"
                  >
                    <TrendingUp className="h-3 w-3" />
                    Lead: {data.pulse.top_bull_sector.sector} ({data.pulse.top_bull_sector.avg_chg_pct >= 0 ? "+" : ""}
                    {data.pulse.top_bull_sector.avg_chg_pct}%)
                  </button>
                )}
                {data.pulse.top_bear_sector && (
                  <button
                    type="button"
                    onClick={() =>
                      setSectorFilter((cur) =>
                        cur === data.pulse.top_bear_sector?.sector ? "ALL" : data.pulse.top_bear_sector?.sector || "ALL",
                      )
                    }
                    className="inline-flex items-center gap-1 rounded-full border border-rose-500/35 bg-rose-500/10 px-2 py-0.5 text-[11px] text-rose-500 dark:text-rose-300 hover:bg-rose-500/20"
                  >
                    <TrendingDown className="h-3 w-3" />
                    Lag: {data.pulse.top_bear_sector.sector} ({data.pulse.top_bear_sector.avg_chg_pct >= 0 ? "+" : ""}
                    {data.pulse.top_bear_sector.avg_chg_pct}%)
                  </button>
                )}
              </div>

              <span className="text-[11px] font-mono text-muted-foreground">
                Updated: {data.generated_at_ist}
              </span>
            </div>

            {/* Breadth split bar */}
            <div className="h-2 w-full overflow-hidden rounded-full bg-rose-500/40 flex">
              <div
                className="h-full bg-emerald-400 transition-all duration-300"
                style={{ width: `${data.pulse.bull_pct}%` }}
              />
            </div>

            {/* Interactive Market Dot Ribbon */}
            {data.pulse.dots.length > 0 && (
              <div className="flex flex-wrap items-center gap-1 pt-0.5">
                {data.pulse.dots.map((d) => {
                  const found =
                    (data.bulls || []).find((x) => x.ticker === d.ticker) ||
                    (data.bears || []).find((x) => x.ticker === d.ticker);
                  return (
                    <button
                      key={d.ticker}
                      type="button"
                      onClick={() => found && setInspectItem(found)}
                      title={`${d.ticker} (${d.sector}): ${d.chg_pct >= 0 ? "+" : ""}${d.chg_pct}% · Score ${d.setup_score} · ${d.agree}/5${d.in_ob_zone ? " · IN OB ZONE" : ""}`}
                      className={`h-2.5 w-2.5 rounded-full transition-transform hover:scale-150 ${
                        d.side === "BULL" ? "bg-emerald-400" : "bg-rose-500"
                      } ${
                        d.is_hero
                          ? "ring-2 ring-white dark:ring-white shadow-[0_0_6px_rgba(255,255,255,0.9)]"
                          : d.in_ob_zone
                            ? "ring-1 ring-amber-400"
                            : "opacity-75"
                      }`}
                    />
                  );
                })}
                <span className="ml-2 text-[10px] text-muted-foreground">
                  Ringed = Hero Pick · Amber = Inside OB Zone · Click dot to inspect
                </span>
              </div>
            )}
          </CardContent>
        </Card>
      )}

      {/* Funnel Controls Bar */}
      <div className="flex flex-wrap items-center gap-2 rounded-xl border border-border bg-card p-3">
        <UniversePicker value={activeUniverse} onChange={setActiveUniverse} variant="select" />

        {/* Timeframe */}
        <div className="inline-flex rounded-lg border border-border bg-muted/40 p-0.5">
          {(["15m", "1h", "4h", "1d"] as IntervalMode[]).map((iv) => (
            <button
              key={iv}
              type="button"
              onClick={() => setIntervalMode(iv)}
              className={`px-2.5 py-1 rounded-md text-xs font-mono font-medium transition-colors ${
                interval === iv ? "bg-primary text-primary-foreground shadow-xs" : "text-muted-foreground hover:text-foreground"
              }`}
            >
              {iv.toUpperCase()}
            </button>
          ))}
        </div>

        {/* Sort Mode */}
        <div className="inline-flex rounded-lg border border-border bg-muted/40 p-0.5">
          {(
            [
              { id: "SETUP_SCORE", label: "Setup Score" },
              { id: "MAX_GAINS", label: "Max Gains" },
              { id: "FLOW_SCORE", label: "Strongest Flow" },
            ] as { id: SortMode; label: string }[]
          ).map((s) => (
            <button
              key={s.id}
              type="button"
              onClick={() => setSortMode(s.id)}
              className={`px-2.5 py-1 rounded-md text-xs font-medium transition-colors ${
                sortMode === s.id ? "bg-accent text-accent-foreground border border-primary/25 shadow-xs" : "text-muted-foreground hover:text-foreground"
              }`}
            >
              {s.label}
            </button>
          ))}
        </div>

        {/* Side */}
        <div className="inline-flex rounded-lg border border-border bg-muted/40 p-0.5">
          {(["ALL", "BULL", "BEAR"] as SideMode[]).map((sd) => (
            <button
              key={sd}
              type="button"
              onClick={() => setSideMode(sd)}
              className={`px-2 py-1 rounded-md text-xs font-medium transition-colors ${
                sideMode === sd ? "bg-secondary text-foreground font-semibold" : "text-muted-foreground hover:text-foreground"
              }`}
            >
              {sd === "ALL" ? "Both" : sd === "BULL" ? "Bullish" : "Bearish"}
            </button>
          ))}
        </div>

        {/* Confluence threshold */}
        <select
          aria-label="Minimum flow confluence"
          value={minAgree}
          onChange={(e) => setMinAgree(Number(e.target.value))}
          className="h-7 rounded border border-input bg-background px-2 text-xs"
        >
          <option value={0}>Confluence: All</option>
          <option value={3}>Flow ≥ 3/5</option>
          <option value={4}>Flow ≥ 4/5</option>
          <option value={5}>Flow 5/5 Only</option>
        </select>

        {/* OB Quality filter */}
        <select
          aria-label="Minimum Order Block quality"
          value={minQuality}
          onChange={(e) => setMinQuality(Number(e.target.value))}
          className="h-7 rounded border border-input bg-background px-2 text-xs"
        >
          <option value={0}>OB Quality: Any</option>
          <option value={60}>OB Quality ≥ 60</option>
          <option value={80}>OB Quality ≥ 80</option>
        </select>

        {/* Sector */}
        <select
          aria-label="Filter by sector"
          value={sectorFilter}
          onChange={(e) => setSectorFilter(e.target.value)}
          className="h-7 rounded border border-input bg-background px-2 text-xs"
        >
          <option value="ALL">All Sectors</option>
          {availableSectors.map((sec) => (
            <option key={sec} value={sec}>
              {sec}
            </option>
          ))}
        </select>

        {/* Search */}
        <div className="relative ml-auto w-40 sm:w-48">
          <Search className="h-3.5 w-3.5 text-muted-foreground absolute left-2 top-1/2 -translate-y-1/2" />
          <Input
            value={searchText}
            onChange={(e) => setSearchText(e.target.value)}
            placeholder="Filter ticker…"
            className="h-7 pl-7 text-xs"
          />
        </div>
      </div>

      {/* Loading Skeleton */}
      {loading && !data && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
          {Array.from({ length: 4 }).map((_, i) => (
            <div key={i} className="h-64 animate-pulse rounded-xl border border-border bg-card/60" />
          ))}
        </div>
      )}

      {/* Main Dual-Column Funnel View */}
      {data && (
        <div className={`grid grid-cols-1 ${sideMode === "ALL" ? "xl:grid-cols-2" : ""} gap-6`}>
          {/* BULLISH SIDE */}
          {sideMode !== "BEAR" && (
            <section className="space-y-4">
              <div className="flex items-center justify-between border-b border-emerald-500/25 pb-2">
                <div className="flex items-center gap-2">
                  <TrendingUp className="h-5 w-5 text-emerald-400" />
                  <h2 className="text-lg font-bold tracking-tight text-emerald-500 dark:text-emerald-300">
                    Bullish Order Blocks &amp; Demand
                  </h2>
                </div>
                <Badge variant="outline" className="font-mono text-xs border-emerald-500/40 text-emerald-400">
                  {heroBulls.length} Heroes · {contenderBulls.length} Contenders
                </Badge>
              </div>

              {heroBulls.length > 0 && (
                <div className="space-y-2">
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground flex items-center gap-1.5">
                    <Award className="h-3.5 w-3.5 text-emerald-400" />
                    Top 3 Sector-Diversified Picks (Max 2 per Sector)
                  </div>
                  <div className="grid grid-cols-1 md:grid-cols-3 xl:grid-cols-1 2xl:grid-cols-2 gap-3">
                    {heroBulls.map((it) => renderStockCard(it, true))}
                  </div>
                </div>
              )}

              {contenderBulls.length > 0 && (
                <div className="space-y-2">
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                    Bullish Contender Ladders
                  </div>
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                    {contenderBulls.map((it) => renderStockCard(it, false))}
                  </div>
                </div>
              )}

              {heroBulls.length === 0 && contenderBulls.length === 0 && (
                <div className="rounded-xl border border-dashed border-border p-8 text-center text-sm text-muted-foreground">
                  No Bullish setups matched the current Confluence / Quality / Sector filters. Try lowering Min Confluence or switching Timeframe.
                </div>
              )}
            </section>
          )}

          {/* BEARISH SIDE */}
          {sideMode !== "BULL" && (
            <section className="space-y-4">
              <div className="flex items-center justify-between border-b border-rose-500/25 pb-2">
                <div className="flex items-center gap-2">
                  <TrendingDown className="h-5 w-5 text-rose-400" />
                  <h2 className="text-lg font-bold tracking-tight text-rose-500 dark:text-rose-300">
                    Bearish Order Blocks &amp; Supply
                  </h2>
                </div>
                <Badge variant="outline" className="font-mono text-xs border-rose-500/40 text-rose-400">
                  {heroBears.length} Heroes · {contenderBears.length} Contenders
                </Badge>
              </div>

              {heroBears.length > 0 && (
                <div className="space-y-2">
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground flex items-center gap-1.5">
                    <Award className="h-3.5 w-3.5 text-rose-400" />
                    Top 3 Sector-Diversified Supply Setups
                  </div>
                  <div className="grid grid-cols-1 md:grid-cols-3 xl:grid-cols-1 2xl:grid-cols-2 gap-3">
                    {heroBears.map((it) => renderStockCard(it, true))}
                  </div>
                </div>
              )}

              {contenderBears.length > 0 && (
                <div className="space-y-2">
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                    Bearish Contender Ladders
                  </div>
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                    {contenderBears.map((it) => renderStockCard(it, false))}
                  </div>
                </div>
              )}

              {heroBears.length === 0 && contenderBears.length === 0 && (
                <div className="rounded-xl border border-dashed border-border p-8 text-center text-sm text-muted-foreground">
                  No Bearish setups matched the current Confluence / Quality / Sector filters.
                </div>
              )}
            </section>
          )}
        </div>
      )}

      {/* Interactive Chart Modal (with OB Zones + OB SL) */}
      <StockChartDialog
        open={Boolean(chartItem)}
        onOpenChange={(open) => !open && setChartItem(null)}
        symbol={chartItem?.ticker || null}
        defaultInterval={interval === "4h" ? "4h" : "1d"}
        defaultPeriod={interval === "4h" ? "3mo" : "6mo"}
        subtitle={
          chartItem
            ? `Setup ${chartItem.setup_score}/100 · Flow ${chartItem.flow_confluence.label} · ${chartItem.sector}`
            : undefined
        }
        tradePlanLines={
          chartItem?.trade_plan
            ? {
                entry: chartItem.trade_plan.entry,
                stopLoss: chartItem.trade_plan.ob_sl,
                target1: chartItem.trade_plan.target_1,
                target2: chartItem.trade_plan.target_2,
              }
            : undefined
        }
      />

      {/* Deep Inspection / Learning Breakdown Dialog */}
      <Dialog open={Boolean(inspectItem)} onOpenChange={(o) => !o && setInspectItem(null)}>
        <DialogContent className="sm:max-w-2xl max-h-[88vh] overflow-y-auto">
          {inspectItem && (
            <>
              <DialogHeader>
                <div className="flex items-center justify-between gap-3 pr-6">
                  <div>
                    <DialogTitle className="flex items-center gap-2 text-lg">
                      {inspectItem.ticker}
                      <Badge
                        variant="outline"
                        className={
                          inspectItem.aligned_side === "BULL"
                            ? "border-emerald-500/40 text-emerald-400"
                            : "border-rose-500/40 text-rose-400"
                        }
                      >
                        {inspectItem.aligned_side} · Setup {inspectItem.setup_score}/100
                      </Badge>
                    </DialogTitle>
                    <DialogDescription>
                      {inspectItem.name} · {inspectItem.sector} · Source: {inspectItem.flow_source.toUpperCase()}
                    </DialogDescription>
                  </div>
                  <RadialScoreRing
                    score={inspectItem.setup_score}
                    bull={inspectItem.aligned_side === "BULL"}
                    size={56}
                  />
                </div>
              </DialogHeader>

              <div className="space-y-4 text-xs">
                {/* 5 Flow Checks Breakdown */}
                <div className="rounded-lg border border-border p-3 space-y-2">
                  <div className="font-semibold flex items-center justify-between">
                    <span className="flex items-center gap-1.5">
                      <Sparkles className="h-3.5 w-3.5 text-primary" />
                      5-Check Order-Flow Confluence ({inspectItem.flow_confluence.label})
                    </span>
                    <span className="font-mono text-muted-foreground">
                      Flow Strength: {inspectItem.flow_confluence.strength_score ?? 0}/100
                    </span>
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5">
                    {(inspectItem.flow_confluence.checks || []).map((c) => (
                      <div
                        key={c.key}
                        className="flex items-center justify-between rounded border border-border/60 bg-muted/20 px-2.5 py-1.5"
                      >
                        <span className="font-medium">{c.label}</span>
                        <Badge
                          variant="outline"
                          className={`text-[10px] ${
                            c.dir > 0
                              ? "border-emerald-500/40 text-emerald-400"
                              : c.dir < 0
                                ? "border-rose-500/40 text-rose-400"
                                : "text-muted-foreground"
                          }`}
                        >
                          {c.dir > 0 ? "BULL" : c.dir < 0 ? "BEAR" : "NEUTRAL"}
                        </Badge>
                      </div>
                    ))}
                  </div>
                  <div className="flex flex-wrap gap-3 pt-1 font-mono text-[11px] text-muted-foreground">
                    <span>VWAP ₹{inspectItem.flow_confluence.vwap ?? "—"}</span>
                    <span>POC ₹{inspectItem.flow_confluence.poc ?? "—"}</span>
                    <span>Buy% {inspectItem.flow_confluence.buy_pct ?? "—"}%</span>
                    <span>Rupee CVD {inspectItem.flow_confluence.rupee_flow_cr ?? 0} Cr</span>
                    <span>Book Imb {inspectItem.flow_confluence.book_imbalance_pct ?? "—"}%</span>
                  </div>
                </div>

                {/* Order Block Anatomy & Stop Calibration */}
                <div className="rounded-lg border border-border p-3 space-y-2">
                  <div className="font-semibold flex items-center justify-between">
                    <span>Order Block Zone Anatomy &amp; Quality Audit</span>
                    {inspectItem.order_block && (
                      <Badge variant="outline" className={obStatusBadge(inspectItem.order_block.status)}>
                        {inspectItem.order_block.status} · Q{inspectItem.order_block.quality}/100
                      </Badge>
                    )}
                  </div>
                  {inspectItem.order_block ? (
                    <div className="space-y-2">
                      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 font-mono">
                        <div className="rounded bg-muted/30 p-2">
                          <div className="text-[10px] text-muted-foreground">Zone Band</div>
                          <div className="font-semibold">
                            ₹{inspectItem.order_block.bot}–{inspectItem.order_block.top}
                          </div>
                        </div>
                        <div className="rounded bg-muted/30 p-2">
                          <div className="text-[10px] text-muted-foreground">OB Far-Edge SL</div>
                          <div className="font-semibold text-amber-400">
                            ₹{inspectItem.order_block.ob_sl ?? "—"}
                          </div>
                        </div>
                        <div className="rounded bg-muted/30 p-2">
                          <div className="text-[10px] text-muted-foreground">Impulse / Age</div>
                          <div className="font-semibold">
                            {inspectItem.order_block.str}× · {inspectItem.order_block.age_bars} bars
                          </div>
                        </div>
                        <div className="rounded bg-muted/30 p-2">
                          <div className="text-[10px] text-muted-foreground">Origin Bar</div>
                          <div className="font-semibold">{inspectItem.order_block.date_str || "—"}</div>
                        </div>
                      </div>
                      {inspectItem.order_block.quality_notes &&
                        inspectItem.order_block.quality_notes.length > 0 && (
                          <div className="text-[11px] text-muted-foreground">
                            Quality deductions:{" "}
                            <span className="text-amber-400">
                              {inspectItem.order_block.quality_notes.join(", ")}
                            </span>
                          </div>
                        )}
                    </div>
                  ) : (
                    <p className="text-muted-foreground">
                      No unmitigated aligned Order Block within proximity cap on this timeframe.
                    </p>
                  )}
                </div>

                {/* Full Interactive VAP Ladder */}
                <VolumeLadderTile
                  ladder={inspectItem.ladder}
                  ob={inspectItem.order_block}
                  side={inspectItem.aligned_side}
                  ltp={inspectItem.price}
                  vwap={inspectItem.flow_confluence.vwap}
                />

                <div className="flex flex-wrap justify-end gap-2 pt-1">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => {
                      const target = inspectItem;
                      setInspectItem(null);
                      setChartItem(target);
                    }}
                    className="gap-1.5"
                  >
                    <CandlestickChart className="h-3.5 w-3.5" /> Open Full Candlestick Chart
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    onClick={() => void handleOpenPaper(inspectItem)}
                    disabled={paperBusyTicker === inspectItem.ticker}
                    className="gap-1.5"
                  >
                    <Target className="h-3.5 w-3.5" />
                    Track Paper Trade (OB SL ₹{inspectItem.order_block?.ob_sl ?? inspectItem.trade_plan?.ob_sl})
                  </Button>
                </div>
              </div>
            </>
          )}
        </DialogContent>
      </Dialog>

      {/* Optional Tredye + Dhan Connector Modal */}
      <Dialog open={tredyeModalOpen} onOpenChange={setTredyeModalOpen}>
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <Link2 className="h-4 w-4 text-primary" />
              Connect Tredye + DhanHQ v2 Feeds
            </DialogTitle>
            <DialogDescription>
              AquaPro runs natively on DhanHQ v2 + OHLCV candles without any external subscription. If you also have a Tredye account, plug in your credentials or session cookie below to fuse live Tredye F&amp;O buildup and tick CVD directly into this terminal.
            </DialogDescription>
          </DialogHeader>

          <div className="space-y-3 text-xs">
            <div className="rounded-lg border border-border bg-muted/25 p-2.5 flex items-center justify-between">
              <div>
                <div className="font-semibold">DhanHQ v2 Feed</div>
                <div className="text-muted-foreground">
                  {data?.feeds?.dhan?.configured
                    ? `Configured (${data.feeds.dhan.depth_symbols} live depth symbols fetched)`
                    : "Not connected yet — connect in DhanHQ v2 Hub for live order-book imbalance."}
                </div>
              </div>
              <Link href="/dhan">
                <Button type="button" variant="outline" size="sm" className="h-7 text-xs">
                  {data?.feeds?.dhan?.configured ? "Dhan Hub" : "Connect Dhan"}
                </Button>
              </Link>
            </div>

            <div className="rounded-lg border border-border p-3 space-y-2.5">
              <div className="flex items-center justify-between">
                <span className="font-semibold">Tredye Order-Flow Connector (Optional)</span>
                {data?.feeds?.tredye?.configured && (
                  <Badge variant="outline" className="text-[10px] border-emerald-500/40 text-emerald-400 gap-1">
                    <CheckCircle2 className="h-3 w-3" />
                    {data.feeds.tredye.email_masked || "Cookie Saved"}
                  </Badge>
                )}
              </div>

              <label className="flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={tdEnabled}
                  onChange={(e) => setTdEnabled(e.target.checked)}
                />
                <span>Enable Tredye OrderFlow merge in terminal</span>
              </label>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                <div>
                  <label className="text-[11px] text-muted-foreground block mb-1">Tredye Email</label>
                  <Input
                    value={tdEmail}
                    onChange={(e) => setTdEmail(e.target.value)}
                    placeholder={data?.feeds?.tredye?.email_masked || "you@example.com"}
                    className="h-8 text-xs"
                  />
                </div>
                <div>
                  <label className="text-[11px] text-muted-foreground block mb-1">Tredye Password</label>
                  <Input
                    type="password"
                    value={tdPassword}
                    onChange={(e) => setTdPassword(e.target.value)}
                    placeholder={data?.feeds?.tredye?.has_password ? "•••••••• (saved)" : "Optional if using cookie"}
                    className="h-8 text-xs"
                  />
                </div>
              </div>

              <div>
                <label className="text-[11px] text-muted-foreground block mb-1">
                  Or Paste Tredye Session Cookie (Never exposed to browser after save)
                </label>
                <Input
                  type="password"
                  value={tdCookie}
                  onChange={(e) => setTdCookie(e.target.value)}
                  placeholder={data?.feeds?.tredye?.has_cookie ? "Cookie saved securely" : "connect.sid=..."}
                  className="h-8 text-xs font-mono"
                />
              </div>

              {data?.feeds?.tredye?.last_error && (
                <p className="text-[11px] text-amber-400">
                  Last status: {data.feeds.tredye.last_error}
                </p>
              )}
            </div>

            <div className="flex items-center justify-between pt-1">
              {data?.feeds?.tredye?.configured ? (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="text-rose-400 hover:text-rose-300"
                  disabled={tdBusy}
                  onClick={() => void handleClearTredye()}
                >
                  Clear Tredye Keys
                </Button>
              ) : (
                <span />
              )}
              <div className="flex items-center gap-2">
                <Button type="button" variant="outline" size="sm" onClick={() => setTredyeModalOpen(false)}>
                  Close
                </Button>
                <Button type="button" size="sm" disabled={tdBusy} onClick={() => void handleSaveTredye()}>
                  {tdBusy ? "Connecting…" : "Save & Test Feed"}
                </Button>
              </div>
            </div>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}
