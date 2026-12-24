"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import dynamic from "next/dynamic";
import Link from "next/link";
import {
  deleteTredyeConfig,
  getDecisionBoard,
  getOrderBlockTerminal,
  openPaperTrade,
  saveTredyeConfig,
  testTredyeConnection,
} from "@/lib/api";
import type { DecisionBoardPayload } from "@/components/decision/DecisionVerdictBadge";
import { useRecommendationWorkflowStore } from "@/lib/store";
import {
  MosaicTile,
  type OrderBlockItem,
  type OrderBlockTerminalResponse,
} from "@/components/orderblocks/VolumeLadderTile";
import { PlumeSpineCanvas } from "@/components/orderblocks/PlumeSpineCanvas";
import { HeroTradeTicket } from "@/components/orderblocks/HeroTradeTicket";
import { InspectorOverlay } from "@/components/orderblocks/InspectorOverlay";
import { PositionSizeCalculator } from "@/components/PositionSizeCalculator";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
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
  BookOpen,
  CheckCircle2,
  Link2,
  RefreshCw,
  Search,
  ShieldAlert,
  SlidersHorizontal,
  Zap,
} from "lucide-react";

const StockChartDialog = dynamic(
  () => import("@/components/charts/StockChartDialog").then((m) => m.StockChartDialog),
  { ssr: false, loading: () => <div className="h-[400px] animate-pulse rounded-md bg-muted" /> },
);

type IntervalMode = "15m" | "1h" | "4h" | "1d";
type SortMode = "MAX_GAINS" | "SETUP_SCORE" | "FLOW_SCORE";
type SideMode = "ALL" | "BULL" | "BEAR";

function splitIntoMosaicColumns(
  list: OrderBlockItem[],
  heroes: OrderBlockItem[],
): {
  c1: { item: OrderBlockItem; rank: number }[];
  c2: { item: OrderBlockItem; rank: number }[];
  c3: { item: OrderBlockItem; rank: number }[];
  c4: { item: OrderBlockItem; rank: number }[];
} {
  const rankMap = new Map<string, number>();
  list.forEach((it, idx) => rankMap.set(it.ticker, idx + 1));

  const heroSet = new Set(heroes.map((h) => h.ticker));
  const c1 = heroes.slice(0, 3).map((item, i) => ({
    item,
    rank: rankMap.get(item.ticker) ?? i + 1,
  }));

  const rest = list
    .filter((it) => !heroSet.has(it.ticker))
    .map((item) => ({ item, rank: rankMap.get(item.ticker) ?? 0 }));

  const c2 = rest.slice(0, 4);
  const c3 = rest.slice(4, 9);
  const c4 = rest.slice(9, 17);
  return { c1, c2, c3, c4 };
}

export function OrderBlocksTerminalView() {
  const activeUniverse = useRecommendationWorkflowStore((s) => s.universe) || "nifty100_plus_csv";

  const [interval, setIntervalMode] = useState<IntervalMode>("1d");
  const [sortMode, setSortMode] = useState<SortMode>("MAX_GAINS");
  const [sideMode, setSideMode] = useState<SideMode>("ALL");
  const [sectorFilter, setSectorFilter] = useState<string>("ALL");
  const [minAgree, setMinAgree] = useState<number>(0);
  const [minQuality, setMinQuality] = useState<number>(0);
  const [searchText, setSearchText] = useState<string>("");

  const [data, setData] = useState<OrderBlockTerminalResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [refreshing, setRefreshing] = useState<boolean>(false);
  const [fetchError, setFetchError] = useState<string | null>(null);
  const fetchSeqRef = useRef(0);
  const abortRef = useRef<AbortController | null>(null);
  const hasDataRef = useRef(false);
  const [autoPoll, setAutoPoll] = useState<boolean>(false);
  const [showGuide, setShowGuide] = useState<boolean>(false);
  const [showAdvFilters, setShowAdvFilters] = useState<boolean>(false);

  const [hoveredTicker, setHoveredTicker] = useState<string | null>(null);
  const [hoveredSector, setHoveredSector] = useState<string | null>(null);
  const [inspectItem, setInspectItem] = useState<OrderBlockItem | null>(null);
  const [chartItem, setChartItem] = useState<OrderBlockItem | null>(null);
  const [sizeItem, setSizeItem] = useState<OrderBlockItem | null>(null);
  const [tredyeModalOpen, setTredyeModalOpen] = useState<boolean>(false);
  const [paperBusyTicker, setPaperBusyTicker] = useState<string | null>(null);
  const [deskMap, setDeskMap] = useState<DecisionBoardPayload["verdicts_map"]>({});

  // Tredye connect form state (draft checkbox decoupled from applied query toggle)
  const [tdEmail, setTdEmail] = useState("");
  const [tdPassword, setTdPassword] = useState("");
  const [tdCookie, setTdCookie] = useState("");
  const [useTredye, setUseTredye] = useState(true);
  const [draftTdEnabled, setDraftTdEnabled] = useState(true);
  const [tdBusy, setTdBusy] = useState(false);

  const openTredyeModal = () => {
    setDraftTdEnabled(useTredye);
    setTredyeModalOpen(true);
  };

  const fetchTerminal = useCallback(
    async (forceRefresh = false) => {
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;
      const reqSeq = ++fetchSeqRef.current;

      setFetchError(null);
      if (forceRefresh || hasDataRef.current) setRefreshing(true);
      if (!hasDataRef.current) setLoading(true);

      try {
        const res = (await getOrderBlockTerminal(
          {
            universe: activeUniverse,
            interval,
            sort: sortMode,
            side: sideMode,
            sector: sectorFilter,
            min_agree: minAgree,
            min_quality: minQuality,
            top_n: 20,
            force_refresh: forceRefresh,
            use_tredye: useTredye,
          },
          controller.signal,
        )) as OrderBlockTerminalResponse;
        if (reqSeq !== fetchSeqRef.current) return;
        hasDataRef.current = true;
        setData(res);
      } catch (e) {
        if (controller.signal.aborted || reqSeq !== fetchSeqRef.current) return;
        const msg = errorMessage(e, "Failed to load Order Block terminal");
        setFetchError(msg);
        toast.error(msg);
      } finally {
        if (reqSeq === fetchSeqRef.current) {
          setLoading(false);
          setRefreshing(false);
        }
      }
    },
    [activeUniverse, interval, sortMode, sideMode, sectorFilter, minAgree, minQuality, useTredye],
  );

  useEffect(() => {
    void fetchTerminal(false);
    return () => {
      abortRef.current?.abort();
    };
  }, [fetchTerminal]);

  useEffect(() => {
    let active = true;
    void getDecisionBoard(activeUniverse, 50000, false)
      .then((res) => {
        if (active) setDeskMap((res as DecisionBoardPayload)?.verdicts_map || {});
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [activeUniverse]);

  useEffect(() => {
    const onRefreshed = () => void fetchTerminal(false);
    window.addEventListener("aquapro:data-refreshed", onRefreshed);
    return () => window.removeEventListener("aquapro:data-refreshed", onRefreshed);
  }, [fetchTerminal]);

  useEffect(() => {
    if (!autoPoll) return;
    const id = window.setInterval(() => {
      if (document.visibilityState === "visible") {
        void fetchTerminal(false);
      }
    }, 20_000);
    return () => window.clearInterval(id);
  }, [autoPoll, fetchTerminal]);

  const handleSaveTredye = async () => {
    const hasEmailPass = Boolean(tdEmail.trim() && tdPassword);
    const hasCookie = Boolean(tdCookie.trim());
    if (draftTdEnabled && !data?.feeds?.tredye?.configured && !hasEmailPass && !hasCookie) {
      toast.error("Enter Tredye email + password or a session cookie first.");
      return;
    }
    setTdBusy(true);
    try {
      await saveTredyeConfig({
        email: tdEmail.trim() || undefined,
        password: tdPassword || undefined,
        cookie: tdCookie.trim() || undefined,
        enabled: draftTdEnabled,
      });
      setUseTredye(draftTdEnabled);
      if (draftTdEnabled) {
        const tested = (await testTredyeConnection()) as {
          ok: boolean;
          matched_count: number;
          tredye?: { last_error?: string };
        };
        if (tested.ok) {
          toast.success(`Tredye connected (${tested.matched_count} live symbols)`);
        } else {
          toast.info("Tredye settings saved", {
            description: tested.tredye?.last_error || "Feed will auto-merge when reachable.",
          });
        }
      } else {
        toast.success("Disabled Tredye overlay");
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
        timeframe: interval === "1d" || interval === "4h" ? interval : "2h",
        score: Math.round(item.setup_score) / 10,
        confidence:
          item.setup_score >= 70 ? "HIGH" : item.setup_score >= 50 ? "MEDIUM" : "LOW",
        success_probability: Math.min(88, Math.max(45, Math.round(item.setup_score))),
        stop_loss: sl ?? undefined,
        target_1: t1,
        target_2: t2,
        notes: `Setup ${item.setup_score} · Flow ${item.flow_confluence.label} · OB ${
          item.order_block
            ? `₹${item.order_block.bot}-${item.order_block.top} (${item.order_block.status})`
            : "N/A"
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

  const bullsList = useMemo(() => filterSearch(data?.bulls || []), [data?.bulls, filterSearch]);
  const bearsList = useMemo(() => filterSearch(data?.bears || []), [data?.bears, filterSearch]);
  const heroBulls = useMemo(() => filterSearch(data?.hero_bulls || []), [data?.hero_bulls, filterSearch]);
  const heroBears = useMemo(() => filterSearch(data?.hero_bears || []), [data?.hero_bears, filterSearch]);

  const bullCols = useMemo(
    () => splitIntoMosaicColumns(bullsList, heroBulls),
    [bullsList, heroBulls],
  );
  const bearCols = useMemo(
    () => splitIntoMosaicColumns(bearsList, heroBears),
    [bearsList, heroBears],
  );

  const availableSectors = useMemo(
    () => (data?.pulse?.sectors || []).map((s) => s.sector),
    [data?.pulse?.sectors],
  );

  const allItemsByTicker = useMemo(() => {
    const map = new Map<string, OrderBlockItem>();
    for (const it of [...(data?.bulls || []), ...(data?.bears || [])]) {
      map.set(it.ticker, it);
    }
    return map;
  }, [data?.bulls, data?.bears]);

  const handleSelectTickerFromPulse = useCallback(
    (ticker: string) => {
      const found = allItemsByTicker.get(ticker);
      if (found) {
        setInspectItem(found);
      } else {
        setSearchText(ticker);
        toast.info(`Filtered for ${ticker}`);
      }
    },
    [allItemsByTicker],
  );

  const isHighlightedItem = (it: OrderBlockItem) =>
    hoveredTicker === it.ticker || (hoveredSector !== null && it.sector === hoveredSector);
  const hasAnyBrush = Boolean(hoveredTicker || hoveredSector);

  const showBullBand = sideMode !== "BEAR";
  const showBearBand = sideMode !== "BULL";
  const selectedTotalCount = bullsList.length + bearsList.length;

  const inspectRankInfo = useMemo(() => {
    if (!inspectItem) return { rank: null, totalSide: 0 };
    const arr = inspectItem.aligned_side === "BULL" ? bullsList : bearsList;
    const idx = arr.findIndex((x) => x.ticker === inspectItem.ticker);
    return { rank: idx >= 0 ? idx + 1 : null, totalSide: arr.length };
  }, [inspectItem, bullsList, bearsList]);

  return (
    <div className="flex flex-col min-h-[calc(100vh-16px)] bg-[#F4F6F9] dark:bg-[#04060A] text-slate-900 dark:text-[#EEF3FA] px-2.5 py-2 gap-2">
      {/* Compact Top Terminal Control Bar (Matches tredye-noti Top Bar) */}
      <header className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 dark:border-[#1A2433] bg-white/95 dark:bg-[#070A10]/95 px-2.5 py-1.5 shadow-xs">
        {/* Left: Search + Universe + Timeframe */}
        <div className="flex flex-wrap items-center gap-1.5">
          <div className="relative w-[170px] sm:w-[195px]">
            <Search className="absolute left-2 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-slate-400" />
            <Input
              value={searchText}
              onChange={(e) => setSearchText(e.target.value)}
              placeholder={`Search ${data?.total_scanned ?? ""} stocks`}
              className="h-7 pl-7 pr-2 text-xs bg-slate-50 dark:bg-[#0A0F17] border-slate-200 dark:border-[#1A2433]"
            />
          </div>

          <Badge variant="outline" className="h-7 px-2 text-xs font-mono">
            {activeUniverse}
          </Badge>

          <div className="inline-flex rounded-md border border-slate-200 dark:border-[#1A2433] bg-slate-100/80 dark:bg-[#0A0F17] p-0.5">
            {(["15m", "1h", "4h", "1d"] as IntervalMode[]).map((iv) => (
              <button
                key={iv}
                type="button"
                onClick={() => setIntervalMode(iv)}
                className={`px-2 py-0.5 rounded text-[11px] font-mono font-semibold transition-colors ${
                  interval === iv
                    ? "bg-slate-900 text-white dark:bg-[#E8F1FF] dark:text-[#04060A]"
                    : "text-slate-500 dark:text-slate-400 hover:text-slate-900 dark:hover:text-white"
                }`}
              >
                {iv}
              </button>
            ))}
          </div>
        </div>

        {/* Center: All / Bullish / Bearish Count Pills */}
        <div className="inline-flex items-center rounded-md border border-slate-200 dark:border-[#1A2433] bg-slate-100/70 dark:bg-[#0A0F17] p-0.5 gap-0.5">
          <button
            type="button"
            onClick={() => setSideMode("ALL")}
            className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded text-[11px] font-semibold transition-colors ${
              sideMode === "ALL"
                ? "bg-white dark:bg-[#162030] text-slate-950 dark:text-white shadow-xs"
                : "text-slate-500 dark:text-slate-400 hover:text-slate-900 dark:hover:text-white"
            }`}
          >
            <span>All</span>
            <span className="font-mono text-[10px] opacity-80">{data?.pulse?.total ?? 0}</span>
          </button>

          <button
            type="button"
            onClick={() => setSideMode("BULL")}
            className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded text-[11px] font-semibold transition-colors ${
              sideMode === "BULL"
                ? "bg-emerald-500/15 text-emerald-700 dark:text-[#7CFFC4] border border-emerald-500/35"
                : "text-slate-600 dark:text-slate-400 hover:text-emerald-700 dark:hover:text-[#7CFFC4]"
            }`}
          >
            <span className="h-1.5 w-1.5 rounded-full bg-emerald-500 dark:bg-[#19E58C]" />
            <span>Bullish</span>
            <span className="font-mono text-[10px]">{data?.pulse?.n_bull ?? 0}</span>
          </button>

          <button
            type="button"
            onClick={() => setSideMode("BEAR")}
            className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded text-[11px] font-semibold transition-colors ${
              sideMode === "BEAR"
                ? "bg-rose-500/15 text-rose-700 dark:text-[#FF9AA8] border border-rose-500/35"
                : "text-slate-600 dark:text-slate-400 hover:text-rose-700 dark:hover:text-[#FF9AA8]"
            }`}
          >
            <span className="h-1.5 w-1.5 rounded-full bg-rose-500 dark:bg-[#FF3B5C]" />
            <span>Bearish</span>
            <span className="font-mono text-[10px]">{data?.pulse?.n_bear ?? 0}</span>
          </button>
        </div>

        {/* Right: Sector + Sort + Status + Dhan / Tredye / Guide / Refresh */}
        <div className="flex flex-wrap items-center gap-1.5">
          <div className="inline-flex items-center gap-1 rounded-md border border-slate-200 dark:border-[#1A2433] bg-slate-50 dark:bg-[#0A0F17] px-2 h-7 text-[11px]">
            <span className="text-[9px] font-bold uppercase tracking-wider text-slate-400">SECTOR</span>
            <select
              value={sectorFilter}
              onChange={(e) => setSectorFilter(e.target.value)}
              className="bg-transparent font-medium text-xs outline-none cursor-pointer max-w-[125px]"
              aria-label="Filter by sector"
            >
              <option value="ALL">All Sectors ({data?.pulse?.total ?? 0})</option>
              {availableSectors.map((sec) => (
                <option key={sec} value={sec}>
                  {sec}
                </option>
              ))}
            </select>
          </div>

          <div className="inline-flex items-center gap-1 rounded-md border border-slate-200 dark:border-[#1A2433] bg-slate-50 dark:bg-[#0A0F17] px-2 h-7 text-[11px]">
            <span className="text-[9px] font-bold uppercase tracking-wider text-slate-400">SORT</span>
            <select
              value={sortMode}
              onChange={(e) => setSortMode(e.target.value as SortMode)}
              className="bg-transparent font-medium text-xs outline-none cursor-pointer"
              aria-label="Sort candidates"
            >
              <option value="MAX_GAINS">Max Gains (Bulls &amp; Bears)</option>
              <option value="SETUP_SCORE">Setup Score (0–100)</option>
              <option value="FLOW_SCORE">Strongest Flow</option>
            </select>
          </div>

          {/* Confluence / Quality popover toggle */}
          <Button
            type="button"
            variant={showAdvFilters || minAgree > 0 || minQuality > 0 ? "secondary" : "outline"}
            size="sm"
            className="h-7 px-2 text-[11px] gap-1"
            onClick={() => setShowAdvFilters((v) => !v)}
            title="Flow Confluence & OB Quality filters"
          >
            <SlidersHorizontal className="h-3 w-3" />
            {(minAgree > 0 || minQuality > 0) && (
              <span className="font-mono text-[10px]">
                {minAgree}/5 · Q{minQuality}
              </span>
            )}
          </Button>

          <Link href="/dhan">
            <Badge
              variant="outline"
              className={`h-7 px-2 gap-1 text-[11px] cursor-pointer ${
                data?.feeds?.dhan?.active
                  ? "border-emerald-500/45 bg-emerald-500/10 text-emerald-700 dark:text-[#7CFFC4]"
                  : "border-slate-200 dark:border-[#1A2433] text-slate-500 dark:text-slate-400"
              }`}
            >
              <Zap className="h-3 w-3" />
              Dhan {data?.feeds?.dhan?.active ? data.feeds.dhan.depth_symbols : "v2"}
            </Badge>
          </Link>

          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={openTredyeModal}
            className={`h-7 px-2 text-[11px] gap-1 ${
              (data?.feeds?.tredye?.matched_symbols || 0) > 0
                ? "border-sky-500/45 bg-sky-500/10 text-sky-700 dark:text-sky-300"
                : ""
            }`}
          >
            <Link2 className="h-3 w-3" />
            Tredye
          </Button>

          <Button
            type="button"
            variant={showGuide ? "secondary" : "outline"}
            size="sm"
            className="h-7 px-2 text-[11px] gap-1"
            onClick={() => setShowGuide((v) => !v)}
          >
            <BookOpen className="h-3 w-3" />
            Learn
          </Button>

          {/* Market Status + Live Time */}
          <div className="hidden sm:inline-flex items-center gap-1.5 rounded-md border border-slate-200 dark:border-[#1A2433] bg-slate-50 dark:bg-[#0A0F17] px-2 h-7 text-[11px] font-mono">
            <span
              className={`h-1.5 w-1.5 rounded-full ${
                data?.market_open ? "bg-emerald-500 animate-pulse" : "bg-slate-400"
              }`}
            />
            <span className="font-semibold">
              {data?.market_open ? "LIVE" : "CLOSED"}
            </span>
            {data?.generated_at_ist && (
              <span className="text-[10px] text-slate-400">
                {data.generated_at_ist.slice(11, 19)}
              </span>
            )}
          </div>

          <Button
            type="button"
            variant={autoPoll ? "default" : "outline"}
            size="sm"
            className="h-7 px-2 text-[11px] gap-1"
            onClick={() => setAutoPoll((v) => !v)}
            title="Auto-sync every 60s"
          >
            <Activity className="h-3 w-3" />
            {autoPoll ? "60s" : "Auto"}
          </Button>

          <Button
            type="button"
            size="sm"
            variant="outline"
            className="h-7 w-7 p-0"
            disabled={refreshing}
            onClick={() => void fetchTerminal(true)}
            title="Refresh live scan"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
          </Button>
        </div>
      </header>

      {/* Collapsible Advanced Filters Strip */}
      {showAdvFilters && (
        <div className="flex flex-wrap items-center gap-3 rounded-lg border border-slate-200 dark:border-[#1A2433] bg-white dark:bg-[#070A10] px-3 py-2 text-xs">
          <div className="flex items-center gap-1.5">
            <span className="text-[11px] text-slate-500 dark:text-slate-400">Min Flow Checks:</span>
            {[0, 2, 3, 4, 5].map((n) => (
              <button
                key={n}
                type="button"
                onClick={() => setMinAgree(n)}
                className={`px-2 py-0.5 rounded font-mono text-[11px] border ${
                  minAgree === n
                    ? "bg-primary text-primary-foreground border-primary"
                    : "border-slate-200 dark:border-[#1A2433] text-slate-500"
                }`}
              >
                {n === 0 ? "Any" : `${n}/5+`}
              </button>
            ))}
          </div>

          <div className="flex items-center gap-1.5">
            <span className="text-[11px] text-slate-500 dark:text-slate-400">Min OB Quality:</span>
            {[0, 50, 65, 80].map((q) => (
              <button
                key={q}
                type="button"
                onClick={() => setMinQuality(q)}
                className={`px-2 py-0.5 rounded font-mono text-[11px] border ${
                  minQuality === q
                    ? "bg-primary text-primary-foreground border-primary"
                    : "border-slate-200 dark:border-[#1A2433] text-slate-500"
                }`}
              >
                {q === 0 ? "Any" : `Q≥${q}`}
              </button>
            ))}
          </div>

          {(sectorFilter !== "ALL" || minAgree > 0 || minQuality > 0 || searchText) && (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="h-6 px-2 text-[11px] ml-auto"
              onClick={() => {
                setSectorFilter("ALL");
                setMinAgree(0);
                setMinQuality(0);
                setSearchText("");
              }}
            >
              Reset Filters
            </Button>
          )}
        </div>
      )}

      {/* Collapsible Learning Guide */}
      {showGuide && (
        <div className="rounded-lg border border-primary/25 bg-white dark:bg-[#0A0F17] p-3 grid grid-cols-1 md:grid-cols-4 gap-3 text-xs">
          <div className="space-y-1">
            <div className="font-bold text-emerald-600 dark:text-[#7CFFC4]">1. Plume &amp; Spine (Left)</div>
            <p className="text-slate-600 dark:text-slate-400 leading-relaxed">
              Every scanned stock starts at 0% on the left and fans out to its live % move at NOW. Click any Sector chip to filter; hover any dot to trace its trajectory through the Selection Gate.
            </p>
          </div>
          <div className="space-y-1">
            <div className="font-bold text-sky-600 dark:text-[#6FA3FF]">2. 4-Column VAP Mosaic (Middle)</div>
            <p className="text-slate-600 dark:text-slate-400 leading-relaxed">
              Top 20 Bullish (top) &amp; Bearish (bottom) funnel right from Col 4 (ranks 13–20) → Col 3 (8–12) → Col 2 (4–7) → Col 1 (Top 3 Hero Picks). Bars show Volume-at-Price (Buy/Sell, White POC, OB Zone).
            </p>
          </div>
          <div className="space-y-1">
            <div className="font-bold text-slate-900 dark:text-white">3. Hero Trade Tickets (Right)</div>
            <p className="text-slate-600 dark:text-slate-400 leading-relaxed">
              Top-3 diversified Bull &amp; Bear setups get live OHLC candlesticks, shaded <strong>OB Zone</strong>, dotted <strong>VWAP</strong>, and right-edge <code>R2 / R1 / Z / S1</code> price chips.
            </p>
          </div>
          <div className="space-y-1">
            <div className="font-bold text-amber-600 dark:text-[#FFB020] flex items-center gap-1">
              <ShieldAlert className="h-3.5 w-3.5" /> 4. OB Far-Edge Stop-Loss
            </div>
            <p className="text-slate-600 dark:text-slate-400 leading-relaxed">
              <code>S1</code> sits <code>0.5×ATR</code> past the far edge of the institutional OB box. Click any tile or ticket to open the Inspector Card and launch a Paper Trade or Full Chart.
            </p>
          </div>
        </div>
      )}

      {/* Persistent Error Banner when stale data is already on screen */}
      {data && fetchError && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-rose-500/40 bg-rose-500/10 px-3 py-1.5 text-xs text-rose-700 dark:text-rose-300">
          <span className="flex items-center gap-1.5">
            <ShieldAlert className="h-3.5 w-3.5 shrink-0" />
            {fetchError} (showing last loaded scan)
          </span>
          <Button type="button" size="sm" variant="outline" className="h-6 px-2 text-[11px]" onClick={() => void fetchTerminal(true)}>
            Retry
          </Button>
        </div>
      )}

      {/* Loading Skeleton / Error State */}
      {loading && !data ? (
        <div className="flex-1 grid grid-cols-1 xl:grid-cols-12 gap-2.5 min-h-[760px]">
          <div className="xl:col-span-4 rounded-xl border border-slate-200 dark:border-[#1A2433] bg-white/50 dark:bg-[#0A0F17] animate-pulse" />
          <div className="xl:col-span-4 rounded-xl border border-slate-200 dark:border-[#1A2433] bg-white/50 dark:bg-[#0A0F17] animate-pulse" />
          <div className="xl:col-span-4 rounded-xl border border-slate-200 dark:border-[#1A2433] bg-white/50 dark:bg-[#0A0F17] animate-pulse" />
        </div>
      ) : !data && fetchError ? (
        <div className="flex-1 flex flex-col items-center justify-center gap-3 rounded-xl border border-rose-500/35 bg-rose-500/[0.04] p-8 text-center min-h-[420px]">
          <ShieldAlert className="h-8 w-8 text-rose-500" />
          <div className="space-y-1 max-w-md">
            <h2 className="text-sm font-bold text-slate-900 dark:text-white">
              Unable to load Order Blocks &amp; Flow Terminal
            </h2>
            <p className="text-xs text-slate-600 dark:text-slate-400">{fetchError}</p>
          </div>
          <Button type="button" size="sm" onClick={() => void fetchTerminal(true)} className="gap-1.5">
            <RefreshCw className="h-3.5 w-3.5" />
            Retry Scan
          </Button>
        </div>
      ) : (
        <>
          {/* ================= DESKTOP 5-STAGE VISUAL FUNNEL (Matches tredye-dark/light.jpg) ================= */}
          <div className="hidden xl:grid xl:grid-cols-12 gap-2 flex-1 min-h-[790px] h-[calc(100vh-88px)]">
            {/* STAGE 1: Plume + Pulse Crest + Sector Breadth + Selection Gate (~33.3%) */}
            <div className="col-span-4 min-h-0">
              <PlumeSpineCanvas
                dots={data?.pulse?.dots || []}
                sectors={data?.pulse?.sectors || []}
                nBull={data?.pulse?.n_bull ?? 0}
                nBear={data?.pulse?.n_bear ?? 0}
                totalScanned={data?.pulse?.total ?? 0}
                selectedCount={selectedTotalCount}
                topBullSector={data?.pulse?.top_bull_sector}
                topBearSector={data?.pulse?.top_bear_sector}
                activeSector={sectorFilter}
                hoveredTicker={hoveredTicker}
                hoveredSector={hoveredSector}
                onSelectSector={(sec) => setSectorFilter(sec)}
                onHoverSector={setHoveredSector}
                onHoverTicker={setHoveredTicker}
                onSelectTicker={handleSelectTickerFromPulse}
              />
            </div>

            {/* STAGE 2: 4-Column Tapered VAP Ladder Mosaic (Col 4 [13..20] -> Col 3 [8..12] -> Col 2 [4..7] -> Col 1 [1..3]) */}
            <div className="col-span-4 flex flex-col gap-2 min-h-0">
              {/* Bullish Mosaic Half */}
              {showBullBand && (
                <div
                  className={`relative flex-1 min-h-0 rounded-xl border border-emerald-500/45 dark:border-[#19E58C]/40 bg-emerald-500/[0.03] dark:bg-[#06100C]/60 p-1.5 ${
                    showBearBand ? "h-[49%]" : "h-full"
                  }`}
                >
                  {/* Corner Funnel Brackets */}
                  <span className="pointer-events-none absolute -top-[1px] -left-[1px] w-3 h-3 border-t-2 border-l-2 border-emerald-500 dark:border-[#19E58C] rounded-tl-md" />
                  <span className="pointer-events-none absolute -top-[1px] -right-[1px] w-3 h-3 border-t-2 border-r-2 border-emerald-500 dark:border-[#19E58C] rounded-tr-md" />
                  <span className="pointer-events-none absolute -bottom-[1px] -left-[1px] w-3 h-3 border-b-2 border-l-2 border-emerald-500 dark:border-[#19E58C] rounded-bl-md" />
                  <span className="pointer-events-none absolute -bottom-[1px] -right-[1px] w-3 h-3 border-b-2 border-r-2 border-emerald-500 dark:border-[#19E58C] rounded-br-md" />

                  {bullsList.length === 0 ? (
                    <div className="h-full flex items-center justify-center text-xs font-mono text-slate-400">
                      NO BULLISH SETUPS MATCH FILTERS
                    </div>
                  ) : (
                    <div
                      className="grid gap-1.5 h-full"
                      style={{ gridTemplateColumns: "94fr 114fr 132fr 172fr" }}
                    >
                      {/* Col 4: Ranks 13-20 */}
                      <div className="flex flex-col gap-1 min-h-0">
                        {bullCols.c4.map(({ item, rank }) => (
                          <MosaicTile
                            key={item.ticker}
                            item={item}
                            tier="c4"
                            rank={rank}
                            highlighted={isHighlightedItem(item)}
                            dimmed={hasAnyBrush && !isHighlightedItem(item)}
                            onHover={setHoveredTicker}
                            onClick={setInspectItem}
                            className="flex-1 min-h-0"
                          />
                        ))}
                      </div>

                      {/* Col 3: Ranks 8-12 */}
                      <div className="flex flex-col gap-1 min-h-0">
                        {bullCols.c3.map(({ item, rank }) => (
                          <MosaicTile
                            key={item.ticker}
                            item={item}
                            tier="c3"
                            rank={rank}
                            highlighted={isHighlightedItem(item)}
                            dimmed={hasAnyBrush && !isHighlightedItem(item)}
                            onHover={setHoveredTicker}
                            onClick={setInspectItem}
                            className="flex-1 min-h-0"
                          />
                        ))}
                      </div>

                      {/* Col 2: Ranks 4-7 */}
                      <div className="flex flex-col gap-1.5 min-h-0">
                        {bullCols.c2.map(({ item, rank }) => (
                          <MosaicTile
                            key={item.ticker}
                            item={item}
                            tier="c2"
                            rank={rank}
                            highlighted={isHighlightedItem(item)}
                            dimmed={hasAnyBrush && !isHighlightedItem(item)}
                            onHover={setHoveredTicker}
                            onClick={setInspectItem}
                            className="flex-1 min-h-0"
                          />
                        ))}
                      </div>

                      {/* Col 1: Top 3 Heroes (Pick #1 gets largest height) */}
                      <div className="flex flex-col gap-1.5 min-h-0">
                        {bullCols.c1.map(({ item, rank }, idx) => (
                          <MosaicTile
                            key={item.ticker}
                            item={item}
                            tier="c1"
                            rank={rank}
                            highlighted={isHighlightedItem(item)}
                            dimmed={hasAnyBrush && !isHighlightedItem(item)}
                            onHover={setHoveredTicker}
                            onClick={setInspectItem}
                            className={idx === 0 ? "flex-[1.55] min-h-0" : "flex-1 min-h-0"}
                          />
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              )}

              {/* Center Spine Hairline Divider */}
              {showBullBand && showBearBand && (
                <div className="relative h-[6px] flex items-center shrink-0">
                  <div className="w-full h-[1.5px] bg-gradient-to-r from-blue-400/30 via-slate-900/50 dark:via-white/75 to-blue-400/30" />
                  <span className="absolute right-0 px-1.5 py-[1px] rounded bg-slate-900 text-white dark:bg-[#E8F1FF] dark:text-[#04060A] text-[8.5px] font-mono font-bold shadow-xs">
                    {heroBulls.length + heroBears.length}
                  </span>
                </div>
              )}

              {/* Bearish Mosaic Half */}
              {showBearBand && (
                <div
                  className={`relative flex-1 min-h-0 rounded-xl border border-rose-500/45 dark:border-[#FF3B5C]/40 bg-rose-500/[0.03] dark:bg-[#12060A]/60 p-1.5 ${
                    showBullBand ? "h-[49%]" : "h-full"
                  }`}
                >
                  <span className="pointer-events-none absolute -top-[1px] -left-[1px] w-3 h-3 border-t-2 border-l-2 border-rose-500 dark:border-[#FF3B5C] rounded-tl-md" />
                  <span className="pointer-events-none absolute -top-[1px] -right-[1px] w-3 h-3 border-t-2 border-r-2 border-rose-500 dark:border-[#FF3B5C] rounded-tr-md" />
                  <span className="pointer-events-none absolute -bottom-[1px] -left-[1px] w-3 h-3 border-b-2 border-l-2 border-rose-500 dark:border-[#FF3B5C] rounded-bl-md" />
                  <span className="pointer-events-none absolute -bottom-[1px] -right-[1px] w-3 h-3 border-b-2 border-r-2 border-rose-500 dark:border-[#FF3B5C] rounded-br-md" />

                  {bearsList.length === 0 ? (
                    <div className="h-full flex items-center justify-center text-xs font-mono text-slate-400">
                      NO BEARISH SETUPS MATCH FILTERS
                    </div>
                  ) : (
                    <div
                      className="grid gap-1.5 h-full"
                      style={{ gridTemplateColumns: "94fr 114fr 132fr 172fr" }}
                    >
                      {/* Col 4 */}
                      <div className="flex flex-col gap-1 min-h-0">
                        {bearCols.c4.map(({ item, rank }) => (
                          <MosaicTile
                            key={item.ticker}
                            item={item}
                            tier="c4"
                            rank={rank}
                            highlighted={isHighlightedItem(item)}
                            dimmed={hasAnyBrush && !isHighlightedItem(item)}
                            onHover={setHoveredTicker}
                            onClick={setInspectItem}
                            className="flex-1 min-h-0"
                          />
                        ))}
                      </div>

                      {/* Col 3 */}
                      <div className="flex flex-col gap-1 min-h-0">
                        {bearCols.c3.map(({ item, rank }) => (
                          <MosaicTile
                            key={item.ticker}
                            item={item}
                            tier="c3"
                            rank={rank}
                            highlighted={isHighlightedItem(item)}
                            dimmed={hasAnyBrush && !isHighlightedItem(item)}
                            onHover={setHoveredTicker}
                            onClick={setInspectItem}
                            className="flex-1 min-h-0"
                          />
                        ))}
                      </div>

                      {/* Col 2 */}
                      <div className="flex flex-col gap-1.5 min-h-0">
                        {bearCols.c2.map(({ item, rank }) => (
                          <MosaicTile
                            key={item.ticker}
                            item={item}
                            tier="c2"
                            rank={rank}
                            highlighted={isHighlightedItem(item)}
                            dimmed={hasAnyBrush && !isHighlightedItem(item)}
                            onHover={setHoveredTicker}
                            onClick={setInspectItem}
                            className="flex-1 min-h-0"
                          />
                        ))}
                      </div>

                      {/* Col 1 */}
                      <div className="flex flex-col gap-1.5 min-h-0">
                        {bearCols.c1.map(({ item, rank }, idx) => (
                          <MosaicTile
                            key={item.ticker}
                            item={item}
                            tier="c1"
                            rank={rank}
                            highlighted={isHighlightedItem(item)}
                            dimmed={hasAnyBrush && !isHighlightedItem(item)}
                            onHover={setHoveredTicker}
                            onClick={setInspectItem}
                            className={idx === 0 ? "flex-[1.55] min-h-0" : "flex-1 min-h-0"}
                          />
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>

            {/* STAGE 3 + 4: Bridge Ribbon Connectors + 6 Stacked Hero Trade Tickets */}
            <div className="col-span-4 flex flex-col gap-2 min-h-0">
              {/* Bullish Hero Stack (Top 3) */}
              {showBullBand && (
                <div className="flex-1 flex flex-col gap-1.5 min-h-0">
                  {heroBulls.slice(0, 3).map((item, idx) => (
                    <div
                      key={item.ticker}
                      className={`relative flex items-stretch min-h-0 ${
                        idx === 0 ? "flex-[1.55]" : "flex-1"
                      }`}
                    >
                      {/* Stage 3 Luminous Bridge Strip connecting Col 1 tile -> Hero Ticket */}
                      <div
                        className={`w-3 shrink-0 my-auto h-4 -ml-2 mr-0.5 rounded-l border-y transition-all ${
                          isHighlightedItem(item)
                            ? "bg-emerald-400/80 border-white shadow-[0_0_12px_rgba(25,229,140,0.9)]"
                            : "bg-gradient-to-r from-emerald-500/55 to-emerald-500/20 border-emerald-500/60"
                        }`}
                      />
                      <HeroTradeTicket
                        item={item}
                        rank={(idx + 1) as 1 | 2 | 3}
                        highlighted={isHighlightedItem(item)}
                        dimmed={hasAnyBrush && !isHighlightedItem(item)}
                        onHover={setHoveredTicker}
                        onClick={setInspectItem}
                        className="flex-1 h-full flex flex-col justify-between"
                      />
                    </div>
                  ))}
                  {heroBulls.length === 0 && (
                    <div className="flex-1 rounded-xl border border-dashed border-emerald-500/30 flex items-center justify-center text-xs text-slate-400">
                      No Hero Bullish picks under current filters
                    </div>
                  )}
                </div>
              )}

              {/* Center Spine Continuation Divider */}
              {showBullBand && showBearBand && (
                <div className="h-[6px] flex items-center shrink-0">
                  <div className="w-full h-[1px] bg-gradient-to-r from-slate-900/40 dark:from-white/60 via-slate-400/25 to-transparent" />
                </div>
              )}

              {/* Bearish Hero Stack (Bottom 3) */}
              {showBearBand && (
                <div className="flex-1 flex flex-col gap-1.5 min-h-0">
                  {heroBears.slice(0, 3).map((item, idx) => (
                    <div
                      key={item.ticker}
                      className={`relative flex items-stretch min-h-0 ${
                        idx === 0 ? "flex-[1.55]" : "flex-1"
                      }`}
                    >
                      <div
                        className={`w-3 shrink-0 my-auto h-4 -ml-2 mr-0.5 rounded-l border-y transition-all ${
                          isHighlightedItem(item)
                            ? "bg-rose-400/80 border-white shadow-[0_0_12px_rgba(255,59,92,0.9)]"
                            : "bg-gradient-to-r from-rose-500/55 to-rose-500/20 border-rose-500/60"
                        }`}
                      />
                      <HeroTradeTicket
                        item={item}
                        rank={(idx + 1) as 1 | 2 | 3}
                        highlighted={isHighlightedItem(item)}
                        dimmed={hasAnyBrush && !isHighlightedItem(item)}
                        onHover={setHoveredTicker}
                        onClick={setInspectItem}
                        className="flex-1 h-full flex flex-col justify-between"
                      />
                    </div>
                  ))}
                  {heroBears.length === 0 && (
                    <div className="flex-1 rounded-xl border border-dashed border-rose-500/30 flex items-center justify-center text-xs text-slate-400">
                      No Hero Bearish picks under current filters
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>

          {/* ================= MOBILE / TABLET STACKED FALLBACK (< xl) ================= */}
          <div className="xl:hidden space-y-4 pb-8">
            <div className="h-[340px]">
              <PlumeSpineCanvas
                dots={data?.pulse?.dots || []}
                sectors={data?.pulse?.sectors || []}
                nBull={data?.pulse?.n_bull ?? 0}
                nBear={data?.pulse?.n_bear ?? 0}
                totalScanned={data?.pulse?.total ?? 0}
                selectedCount={selectedTotalCount}
                topBullSector={data?.pulse?.top_bull_sector}
                topBearSector={data?.pulse?.top_bear_sector}
                activeSector={sectorFilter}
                hoveredTicker={hoveredTicker}
                hoveredSector={hoveredSector}
                onSelectSector={(sec) => setSectorFilter(sec)}
                onHoverSector={setHoveredSector}
                onHoverTicker={setHoveredTicker}
                onSelectTicker={handleSelectTickerFromPulse}
              />
            </div>

            {showBullBand && heroBulls.length > 0 && (
              <div className="space-y-2">
                <h2 className="text-xs font-bold uppercase tracking-wider text-emerald-700 dark:text-[#7CFFC4]">
                  Top 3 Bullish Hero Tickets
                </h2>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                  {heroBulls.map((item, idx) => (
                    <HeroTradeTicket
                      key={item.ticker}
                      item={item}
                      rank={(idx + 1) as 1 | 2 | 3}
                      onClick={setInspectItem}
                    />
                  ))}
                </div>
              </div>
            )}

            {showBearBand && heroBears.length > 0 && (
              <div className="space-y-2">
                <h2 className="text-xs font-bold uppercase tracking-wider text-rose-700 dark:text-[#FF9AA8]">
                  Top 3 Bearish Hero Tickets
                </h2>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                  {heroBears.map((item, idx) => (
                    <HeroTradeTicket
                      key={item.ticker}
                      item={item}
                      rank={(idx + 1) as 1 | 2 | 3}
                      onClick={setInspectItem}
                    />
                  ))}
                </div>
              </div>
            )}

            <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-2">
              {bullsList.slice(0, 12).map((item, i) => (
                <MosaicTile
                  key={`m-b-${item.ticker}`}
                  item={item}
                  tier="c2"
                  rank={i + 1}
                  onClick={setInspectItem}
                  className="h-[115px]"
                />
              ))}
              {bearsList.slice(0, 12).map((item, i) => (
                <MosaicTile
                  key={`m-s-${item.ticker}`}
                  item={item}
                  tier="c2"
                  rank={i + 1}
                  onClick={setInspectItem}
                  className="h-[115px]"
                />
              ))}
            </div>
          </div>
        </>
      )}

      {/* Floating Inspector Card Overlay (matches tredye-dark.jpg center overlay) */}
      <InspectorOverlay
        item={inspectItem}
        rank={inspectRankInfo.rank}
        totalSide={inspectRankInfo.totalSide}
        paperBusy={inspectItem ? paperBusyTicker === inspectItem.ticker : false}
        deskVerdict={inspectItem ? deskMap[inspectItem.ticker.toUpperCase()] ?? null : null}
        onClose={() => setInspectItem(null)}
        onOpenFullChart={(it) => setChartItem(it)}
        onOpenPaperTrade={(it) => void handleOpenPaper(it)}
        onSizeTrade={(it) => setSizeItem(it)}
        onFilterSector={(sec) => setSectorFilter(sec)}
      />

      <PositionSizeCalculator
        open={Boolean(sizeItem)}
        onClose={() => setSizeItem(null)}
        ticker={sizeItem?.ticker}
        defaultEntry={sizeItem?.price}
        defaultSL={sizeItem?.order_block?.ob_sl ?? sizeItem?.trade_plan?.ob_sl}
        defaultTarget={sizeItem?.trade_plan?.target_1}
      />

      {/* Full Interactive OHLCV + Order Block Chart Dialog */}
      {chartItem && (
        <StockChartDialog
          open={Boolean(chartItem)}
          onOpenChange={(open) => {
            if (!open) setChartItem(null);
          }}
          symbol={chartItem.ticker}
          defaultInterval={interval}
          defaultPeriod={interval === "1d" ? "6mo" : "1mo"}
          subtitle={`${chartItem.name} · ${chartItem.sector} · ${chartItem.aligned_side}`}
          tradePlanLines={{
            entry: chartItem.price,
            stopLoss: chartItem.order_block?.ob_sl ?? chartItem.trade_plan?.ob_sl ?? null,
            target1: chartItem.trade_plan?.target_1 ?? null,
            target2: chartItem.trade_plan?.target_2 ?? null,
          }}
        />
      )}

      {/* Optional Tredye Credentials Dialog */}
      <Dialog open={tredyeModalOpen} onOpenChange={setTredyeModalOpen}>
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <Link2 className="h-4 w-4 text-primary" />
              Connect Tredye Order-Flow Feed (Optional)
            </DialogTitle>
            <DialogDescription>
              Merge Tredye&apos;s live buildup, ΔOI, and order-flow ticks with AquaPro&apos;s DhanHQ v2 depth &amp; Python Order Block engine.
            </DialogDescription>
          </DialogHeader>

          <div className="space-y-3 text-xs">
            <div className="rounded-md border border-border bg-muted/30 p-2.5 space-y-1">
              <div className="flex items-center justify-between">
                <span className="text-muted-foreground">Current Status:</span>
                <span className="font-mono font-semibold flex items-center gap-1">
                  {data?.feeds?.tredye?.matched_symbols ? (
                    <>
                      <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" />
                      Active ({data.feeds.tredye.matched_symbols} symbols)
                    </>
                  ) : data?.feeds?.tredye?.configured ? (
                    "Configured (Awaiting feed)"
                  ) : (
                    "Using DhanHQ v2 + OHLCV (Public fallback)"
                  )}
                </span>
              </div>
              {data?.feeds?.tredye?.email_masked && (
                <div className="flex items-center justify-between text-muted-foreground">
                  <span>Saved Account:</span>
                  <span className="font-mono">{data.feeds.tredye.email_masked}</span>
                </div>
              )}
              {data?.feeds?.tredye?.last_error && (
                <div className="text-amber-400 font-mono text-[11px] pt-1">
                  Note: {data.feeds.tredye.last_error}
                </div>
              )}
            </div>

            <div className="space-y-1.5">
              <label className="text-xs font-medium">Tredye Email</label>
              <Input
                type="email"
                placeholder="you@example.com"
                value={tdEmail}
                onChange={(e) => setTdEmail(e.target.value)}
              />
            </div>

            <div className="space-y-1.5">
              <label className="text-xs font-medium">Tredye Password</label>
              <Input
                type="password"
                placeholder="••••••••"
                value={tdPassword}
                onChange={(e) => setTdPassword(e.target.value)}
              />
            </div>

            <div className="space-y-1.5">
              <label className="text-xs font-medium">Session Cookie (Optional Override)</label>
              <Input
                type="text"
                placeholder="Paste cookie if using SSO/OTP login"
                value={tdCookie}
                onChange={(e) => setTdCookie(e.target.value)}
              />
            </div>

            <label className="flex items-center gap-2 pt-1 cursor-pointer">
              <input
                type="checkbox"
                checked={draftTdEnabled}
                onChange={(e) => setDraftTdEnabled(e.target.checked)}
                className="rounded border-border"
              />
              <span>Enable Tredye order-flow overlay when available</span>
            </label>

            <div className="flex items-center justify-between gap-2 pt-2">
              <Button
                type="button"
                variant="ghost"
                size="sm"
                disabled={tdBusy}
                onClick={() => void handleClearTredye()}
                className="text-rose-400 hover:text-rose-300"
              >
                Clear Saved
              </Button>
              <div className="flex items-center gap-2">
                <Button type="button" variant="outline" size="sm" onClick={() => setTredyeModalOpen(false)}>
                  Cancel
                </Button>
                <Button type="button" size="sm" disabled={tdBusy} onClick={() => void handleSaveTredye()}>
                  {tdBusy ? "Connecting…" : "Save & Test"}
                </Button>
              </div>
            </div>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}
