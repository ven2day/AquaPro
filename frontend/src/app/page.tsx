"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { getDecisionBoard, getSymbolDecision } from "@/lib/api";
import { useRecommendationWorkflowStore } from "@/lib/store";
import { useVisibleInterval } from "@/hooks/useVisibleInterval";
import { TickerSearch } from "@/components/TickerSearch";
import {
  DecisionVerdictBadge,
  type DecisionBoardPayload,
  type DecisionItem,
} from "@/components/decision/DecisionVerdictBadge";
import { DecisionSheetModal } from "@/components/decision/DecisionSheetModal";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { toast } from "sonner";
import { errorMessage } from "@/lib/utils";
import {
  AlertTriangle,
  ArrowDownWideNarrow,
  ArrowUpNarrowWide,
  Briefcase,
  CheckCircle2,
  Clock,
  ExternalLink,
  Loader2,
  Radar,
  RefreshCw,
  Search,
  ShieldAlert,
  ShieldCheck,
} from "lucide-react";

type DeskTab = "buy_now" | "holdings" | "wait_dip" | "blocked";
type SortDir = "asc" | "desc";

function fmtInr(v: number | null | undefined, digits = 0): string {
  if (v == null || !Number.isFinite(v)) return "—";
  return `₹${v.toLocaleString("en-IN", { maximumFractionDigits: digits })}`;
}

const HOLDING_RANK: Record<string, number> = {
  EXIT: 0,
  TRIM: 1,
  WATCH: 2,
  ADD: 3,
  HOLD: 4,
};

export default function ActionDeskPage() {
  const workflow = useRecommendationWorkflowStore();
  const universe = workflow.universe || "unified";

  const [activeTab, setActiveTab] = useState<DeskTab>("buy_now");
  const [budgetText, setBudgetText] = useState("50000");
  const budget = useMemo(() => {
    const n = Number(budgetText);
    return Number.isFinite(n) && n >= 5000 ? Math.min(10_000_000, n) : 50000;
  }, [budgetText]);

  const [board, setBoard] = useState<DecisionBoardPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [jumpTicker, setJumpTicker] = useState("");
  const [jumpBusy, setJumpBusy] = useState(false);
  const [selectedItem, setSelectedItem] = useState<DecisionItem | null>(null);
  const [filterText, setFilterText] = useState("");
  const [blockedSub, setBlockedSub] = useState<"ALL" | "AVOID" | "CONFLICT">("ALL");

  const [sortKey, setSortKey] = useState<string>("default");
  const [sortDir, setSortDir] = useState<SortDir>("desc");

  const hasDataRef = useRef(false);
  const seqRef = useRef(0);

  const loadBoard = useCallback(
    async (opts?: { force?: boolean; silent?: boolean }) => {
      const seq = ++seqRef.current;
      const force = Boolean(opts?.force);
      const silent = Boolean(opts?.silent);
      if (!silent) {
        setLoadError(null);
        if (force || hasDataRef.current) setRefreshing(true);
        if (!hasDataRef.current) setLoading(true);
      }
      try {
        const payload = (await getDecisionBoard(
          universe,
          budget,
          force,
        )) as DecisionBoardPayload;
        if (seq !== seqRef.current) return;
        hasDataRef.current = true;
        setBoard(payload);
        setLoadError(null);
      } catch (e) {
        if (seq !== seqRef.current) return;
        const msg = errorMessage(e, "Unable to compute Action Desk decisions");
        setLoadError(msg);
        if (!silent) toast.error(msg);
      } finally {
        if (seq === seqRef.current && !silent) {
          setLoading(false);
          setRefreshing(false);
        }
      }
    },
    [universe, budget],
  );

  useEffect(() => {
    void loadBoard({ force: false });
  }, [loadBoard]);

  useEffect(() => {
    const onRefreshed = () => {
      if (hasDataRef.current) void loadBoard({ force: false, silent: true });
    };
    window.addEventListener("aquapro:data-refreshed", onRefreshed);
    return () => window.removeEventListener("aquapro:data-refreshed", onRefreshed);
  }, [loadBoard]);

  useVisibleInterval(() => {
    if (hasDataRef.current) void loadBoard({ force: false, silent: true });
  }, 15_000);

  const switchTab = (tab: DeskTab) => {
    setActiveTab(tab);
    setSortKey("default");
    setSortDir("desc");
  };

  const toggleSort = (key: string) => {
    if (sortKey === key) {
      setSortDir((d) => (d === "desc" ? "asc" : "desc"));
    } else {
      setSortKey(key);
      setSortDir(key === "ticker" || key === "dist_s1" ? "asc" : "desc");
    }
  };

  const sortIcon = (key: string) => {
    if (sortKey !== key) return null;
    return sortDir === "desc" ? (
      <ArrowDownWideNarrow className="inline h-3 w-3 ml-1 text-primary" />
    ) : (
      <ArrowUpNarrowWide className="inline h-3 w-3 ml-1 text-primary" />
    );
  };

  const openSymbol = async (raw?: string) => {
    const sym = (raw ?? jumpTicker).trim().toUpperCase();
    if (!sym) return;
    setJumpBusy(true);
    try {
      const res = (await getSymbolDecision(sym, universe, budget, false)) as DecisionItem;
      setSelectedItem(res);
    } catch (e) {
      toast.error(errorMessage(e, `Could not evaluate ${sym}`));
    } finally {
      setJumpBusy(false);
    }
  };

  const q = filterText.trim().toUpperCase();
  const matchesFilter = useCallback(
    (it: DecisionItem) =>
      !q ||
      it.ticker.toUpperCase().includes(q) ||
      it.name.toUpperCase().includes(q) ||
      it.sector.toUpperCase().includes(q),
    [q],
  );

  const sortItems = useCallback(
    (list: DecisionItem[]) => {
      if (sortKey === "default") return list;
      const mult = sortDir === "desc" ? -1 : 1;
      return [...list].sort((a, b) => {
        if (sortKey === "ticker") return a.ticker.localeCompare(b.ticker) * mult;
        const val = (it: DecisionItem): number => {
          switch (sortKey) {
            case "conviction":
              return it.conviction_pct ?? -Infinity;
            case "families":
              return it.bull_families ?? -Infinity;
            case "price":
              return it.price ?? -Infinity;
            case "entry":
              return it.trade_plan.entry ?? -Infinity;
            case "rr":
              return it.trade_plan.rr_ratio ?? -Infinity;
            case "risk":
              return it.trade_plan.max_risk_inr ?? -Infinity;
            case "qty":
              return it.trade_plan.qty_for_budget ?? -Infinity;
            case "dist_s1":
              return it.dist_s1_pct ?? Infinity;
            case "ml":
              return it.ml_10d_up_pct ?? -Infinity;
            case "pnl":
              return it.holding?.pnl ?? -Infinity;
            case "pnl_pct":
              return it.holding?.pnl_pct ?? -Infinity;
            case "value":
              return it.holding?.current_value ?? -Infinity;
            case "h_action":
              return -(HOLDING_RANK[it.holding?.holding_action || "HOLD"] ?? 9);
            default:
              return 0;
          }
        };
        const av = val(a);
        const bv = val(b);
        if (av === bv) return a.ticker.localeCompare(b.ticker);
        return (av - bv) * mult;
      });
    },
    [sortKey, sortDir],
  );

  const buyNowRows = useMemo(
    () => sortItems((board?.buy_now || []).filter(matchesFilter)),
    [board?.buy_now, matchesFilter, sortItems],
  );
  const holdingsRows = useMemo(
    () => sortItems((board?.holdings_actions || []).filter(matchesFilter)),
    [board?.holdings_actions, matchesFilter, sortItems],
  );
  const waitDipRows = useMemo(
    () => sortItems((board?.wait_pullback || []).filter(matchesFilter)),
    [board?.wait_pullback, matchesFilter, sortItems],
  );
  const blockedRawCount = useMemo(() => {
    const conflicts = board?.conflicts || [];
    const avoids = board?.avoids || [];
    if (blockedSub === "CONFLICT") return conflicts.length;
    if (blockedSub === "AVOID") return avoids.length;
    return conflicts.length + avoids.length;
  }, [board?.conflicts, board?.avoids, blockedSub]);
  const blockedRows = useMemo(() => {
    const conflicts = board?.conflicts || [];
    const avoids = board?.avoids || [];
    const list =
      blockedSub === "CONFLICT"
        ? conflicts
        : blockedSub === "AVOID"
          ? avoids
          : [...avoids, ...conflicts];
    return sortItems(list.filter(matchesFilter));
  }, [board?.conflicts, board?.avoids, blockedSub, matchesFilter, sortItems]);

  const mkt = board?.market;
  const counts = board?.counts;
  const totalBlockedCount = (counts?.conflict ?? 0) + (counts?.avoid_or_sell ?? 0);

  const mktTone =
    mkt?.action === "TRADE"
      ? "border-emerald-500/45 bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
      : mkt?.action === "STAND_DOWN"
        ? "border-rose-500/45 bg-rose-500/15 text-rose-700 dark:text-rose-300"
        : "border-amber-500/45 bg-amber-500/15 text-amber-700 dark:text-amber-300";

  const activeRowsCount =
    activeTab === "buy_now"
      ? buyNowRows.length
      : activeTab === "holdings"
        ? holdingsRows.length
        : activeTab === "wait_dip"
          ? waitDipRows.length
          : blockedRows.length;

  return (
    <div className="p-2.5 sm:p-4 max-w-[1720px] mx-auto space-y-3">
      {/* Row 1: Compact Single-Line Header Bar */}
      <div className="rounded-lg border border-border/80 bg-card/95 px-3 py-2.5 flex flex-wrap items-center justify-between gap-2.5">
        <div className="flex flex-wrap items-center gap-2 min-w-0">
          <h1 className="text-sm sm:text-base font-mono font-bold tracking-tight">Desk</h1>
          {mkt ? (
            <Badge variant="outline" className={`font-mono text-[11px] font-bold ${mktTone}`}>
              {mkt.action === "TRADE"
                ? "TRADE"
                : mkt.action === "STAND_DOWN"
                  ? "STAND DOWN"
                  : "SELECTIVE"}
            </Badge>
          ) : (
            <span className="h-5 w-20 rounded bg-muted animate-pulse" />
          )}
          {mkt?.regime && (
            <Badge variant="secondary" className="font-mono text-[10px]">
              {mkt.regime}
            </Badge>
          )}
          {mkt?.fii_bias && (
            <span className="text-[11px] font-mono text-muted-foreground hidden md:inline">
              FII:{" "}
              <strong className="text-foreground">
                {mkt.fii_bias}
                {mkt.fii_net_cr != null
                  ? ` (${mkt.fii_net_cr >= 0 ? "+" : ""}${Math.round(mkt.fii_net_cr)} Cr)`
                  : ""}
              </strong>
            </span>
          )}
          {mkt && mkt.high_impact_events > 0 && (
            <Badge
              variant="outline"
              className="font-mono text-[10px] border-amber-500/40 text-amber-600 dark:text-amber-300 gap-1"
            >
              <AlertTriangle className="h-3 w-3" />
              {mkt.high_impact_events} Event{mkt.high_impact_events > 1 ? "s" : ""}
            </Badge>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <div className="flex items-center gap-1 rounded-md border border-border bg-background/70 px-2 h-8 text-[11px] font-mono">
            <span className="text-muted-foreground">Budget ₹</span>
            <Input
              type="number"
              min={5000}
              step={5000}
              value={budgetText}
              onChange={(e) => setBudgetText(e.target.value)}
              aria-label="Buy budget in INR"
              className="h-6 w-20 border-0 bg-transparent px-1 text-xs font-mono shadow-none focus-visible:ring-0"
            />
          </div>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              void openSymbol();
            }}
            className="flex items-center gap-1"
          >
            <div className="w-36 sm:w-44">
              <TickerSearch
                value={jumpTicker}
                onChange={(v) => setJumpTicker(v.toUpperCase())}
                placeholder="Check any ticker..."
                className="h-8 text-xs font-mono bg-background/70"
              />
            </div>
            <Button
              type="submit"
              size="sm"
              className="h-8 px-2.5 text-xs font-mono gap-1"
              disabled={jumpBusy || !jumpTicker.trim()}
            >
              {jumpBusy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Radar className="h-3.5 w-3.5" />}
              Verdict
            </Button>
          </form>

          <Button
            type="button"
            size="sm"
            variant="outline"
            className="h-8 w-8 p-0"
            disabled={refreshing}
            onClick={() => void loadBoard({ force: true })}
            title="Recompute 4-gate decisions"
            aria-label="Refresh Desk"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
          </Button>
        </div>
      </div>

      {/* Row 2: 4 Clickable Tab Cards — Strictly ONE View Shown Below */}
      <div role="tablist" aria-label="Desk views" className="grid grid-cols-2 lg:grid-cols-4 gap-2">
        <button
          role="tab"
          aria-selected={activeTab === "buy_now"}
          type="button"
          onClick={() => switchTab("buy_now")}
          className={`rounded-lg border p-3 text-left transition-all ${
            activeTab === "buy_now"
              ? "border-emerald-500 bg-emerald-500/10 ring-1 ring-emerald-500/40 shadow-xs"
              : "border-border/80 bg-card/90 hover:border-emerald-500/40"
          }`}
        >
          <div className="flex items-center justify-between text-[10px] font-mono uppercase tracking-wider text-emerald-700 dark:text-emerald-300 font-semibold">
            <span>BUY NOW</span>
            <CheckCircle2 className="h-3.5 w-3.5" />
          </div>
          <div className="mt-1 flex items-baseline gap-2 font-mono tabular-nums">
            <span className="text-xl font-bold text-emerald-600 dark:text-emerald-400">
              {counts ? counts.buy_now : "—"}
            </span>
            <span className="text-[11px] text-muted-foreground">
              4/4 gates · {counts?.strong_buy ?? 0} Strong
            </span>
          </div>
        </button>

        <button
          role="tab"
          aria-selected={activeTab === "holdings"}
          type="button"
          onClick={() => switchTab("holdings")}
          className={`rounded-lg border p-3 text-left transition-all ${
            activeTab === "holdings"
              ? "border-primary bg-primary/10 ring-1 ring-primary/40 shadow-xs"
              : "border-border/80 bg-card/90 hover:border-primary/40"
          }`}
        >
          <div className="flex items-center justify-between text-[10px] font-mono uppercase tracking-wider text-muted-foreground font-semibold">
            <span>Holdings</span>
            <Briefcase className="h-3.5 w-3.5" />
          </div>
          <div className="mt-1 flex items-baseline gap-2 font-mono tabular-nums">
            <span
              className={`text-xl font-bold ${
                (counts?.holdings_attention ?? 0) > 0
                  ? "text-rose-600 dark:text-rose-400"
                  : "text-foreground"
              }`}
            >
              {counts ? counts.holdings_attention : "—"}
            </span>
            <span className="text-[11px] text-muted-foreground">
              action / {counts?.holdings_total ?? 0} held
            </span>
          </div>
        </button>

        <button
          role="tab"
          aria-selected={activeTab === "wait_dip"}
          type="button"
          onClick={() => switchTab("wait_dip")}
          className={`rounded-lg border p-3 text-left transition-all ${
            activeTab === "wait_dip"
              ? "border-amber-500 bg-amber-500/10 ring-1 ring-amber-500/40 shadow-xs"
              : "border-border/80 bg-card/90 hover:border-amber-500/40"
          }`}
        >
          <div className="flex items-center justify-between text-[10px] font-mono uppercase tracking-wider text-amber-700 dark:text-amber-300 font-semibold">
            <span>Wait Dip</span>
            <Clock className="h-3.5 w-3.5" />
          </div>
          <div className="mt-1 flex items-baseline gap-2 font-mono tabular-nums">
            <span className="text-xl font-bold text-amber-600 dark:text-amber-400">
              {counts ? counts.wait_pullback : "—"}
            </span>
            <span className="text-[11px] text-muted-foreground">extended · don&apos;t chase</span>
          </div>
        </button>

        <button
          role="tab"
          aria-selected={activeTab === "blocked"}
          type="button"
          onClick={() => switchTab("blocked")}
          className={`rounded-lg border p-3 text-left transition-all ${
            activeTab === "blocked"
              ? "border-rose-500 bg-rose-500/10 ring-1 ring-rose-500/40 shadow-xs"
              : "border-border/80 bg-card/90 hover:border-rose-500/40"
          }`}
        >
          <div className="flex items-center justify-between text-[10px] font-mono uppercase tracking-wider text-rose-700 dark:text-rose-300 font-semibold">
            <span>Blocked</span>
            <ShieldAlert className="h-3.5 w-3.5" />
          </div>
          <div className="mt-1 flex items-baseline gap-2 font-mono tabular-nums">
            <span className="text-xl font-bold text-rose-600 dark:text-rose-400">
              {counts ? totalBlockedCount : "—"}
            </span>
            <span className="text-[11px] text-muted-foreground">
              {counts?.avoid_or_sell ?? 0} avoid · {counts?.conflict ?? 0} conflict
            </span>
          </div>
        </button>
      </div>

      {loadError && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-700 dark:text-rose-300">
          <span className="flex items-center gap-1.5">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
            {loadError}
          </span>
          <Button size="sm" variant="outline" className="h-6 text-[11px]" onClick={() => void loadBoard({ force: true })}>
            Retry
          </Button>
        </div>
      )}

      {/* Row 3: The ONLY Table Panel on the Page */}
      <section className="rounded-lg border border-border/80 bg-card/95 overflow-hidden">
        {/* Panel toolbar */}
        <div className="px-3.5 py-2 border-b border-border/70 bg-muted/25 flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2 min-w-0">
            <div className="relative w-52 sm:w-64">
              <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-muted-foreground" />
              <Input
                value={filterText}
                onChange={(e) => setFilterText(e.target.value)}
                placeholder="Filter ticker or sector..."
                className="h-7 pl-8 text-xs font-mono bg-background/80"
              />
            </div>

            {activeTab === "blocked" && (
              <div className="inline-flex rounded-md border border-border bg-background p-0.5 text-[11px] font-mono">
                {(["ALL", "AVOID", "CONFLICT"] as const).map((k) => (
                  <button
                    key={k}
                    type="button"
                    onClick={() => setBlockedSub(k)}
                    className={`px-2 py-0.5 rounded ${
                      blockedSub === k
                        ? "bg-secondary font-semibold text-foreground"
                        : "text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {k === "ALL" ? "All" : k === "AVOID" ? "Avoid / Sell" : "Conflicts"}
                  </button>
                ))}
              </div>
            )}
          </div>

          <div className="flex items-center gap-2.5 text-[11px] font-mono text-muted-foreground">
            <span>
              {activeTab === "blocked" && totalBlockedCount > blockedRawCount
                ? `Top ${activeRowsCount} of ${totalBlockedCount}`
                : `${activeRowsCount} rows`}
              {counts ? ` · ${counts.scanned} scanned` : ""}
              {board?.generated_at_epoch
                ? ` · ${new Date(board.generated_at_epoch * 1000).toLocaleTimeString("en-IN", {
                    hour12: false,
                    hour: "2-digit",
                    minute: "2-digit",
                  })} IST`
                : ""}
            </span>
            {activeTab === "holdings" && (
              <Link
                href="/equity-portfolio-analysis"
                className="inline-flex items-center gap-1 text-primary hover:underline"
              >
                Portfolio <ExternalLink className="h-3 w-3" />
              </Link>
            )}
          </div>
        </div>

        {/* Loading state */}
        {loading && !board ? (
          <div className="p-10 text-center text-xs text-muted-foreground font-mono animate-pulse">
            Evaluating {universe.toUpperCase()} through the 4-gate engine…
          </div>
        ) : activeTab === "buy_now" ? (
          buyNowRows.length === 0 ? (
            <div className="px-4 py-12 text-center space-y-2">
              <ShieldCheck className="h-6 w-6 text-emerald-500/70 mx-auto" />
              <p className="text-sm font-semibold">
                {q ? "No BUY NOW picks match your filter." : "0 stocks pass all 4 strict gates right now."}
              </p>
              <p className="text-xs text-muted-foreground max-w-md mx-auto">
                Protect capital instead of forcing marginal trades. Switch to{" "}
                <button type="button" onClick={() => switchTab("wait_dip")} className="underline text-amber-600 dark:text-amber-400">
                  Wait Dip
                </button>{" "}
                to see extended setups on watch.
              </p>
            </div>
          ) : (
            <div className="overflow-auto max-h-[calc(100vh-245px)] min-h-[300px]">
              <Table className="min-w-[920px]">
                <TableHeader className="sticky top-0 z-10 bg-card">
                  <TableRow className="bg-muted/30">
                    <TableHead className="text-[11px] font-mono cursor-pointer" onClick={() => toggleSort("ticker")}>
                      Stock {sortIcon("ticker")}
                    </TableHead>
                    <TableHead className="text-[11px] font-mono cursor-pointer" onClick={() => toggleSort("conviction")}>
                      Verdict {sortIcon("conviction")}
                    </TableHead>
                    <TableHead className="text-[11px] font-mono text-center cursor-pointer" onClick={() => toggleSort("families")}>
                      Families {sortIcon("families")}
                    </TableHead>
                    <TableHead className="text-[11px] font-mono text-right cursor-pointer" onClick={() => toggleSort("entry")}>
                      Entry {sortIcon("entry")}
                    </TableHead>
                    <TableHead className="text-[11px] font-mono text-right">Hard SL</TableHead>
                    <TableHead className="text-[11px] font-mono text-right">Target 1</TableHead>
                    <TableHead className="text-[11px] font-mono text-right cursor-pointer" onClick={() => toggleSort("rr")}>
                      R : R {sortIcon("rr")}
                    </TableHead>
                    <TableHead className="text-[11px] font-mono text-right cursor-pointer" onClick={() => toggleSort("qty")}>
                      Qty ({fmtInr(budget)}) {sortIcon("qty")}
                    </TableHead>
                    <TableHead className="text-[11px] font-mono text-right cursor-pointer" onClick={() => toggleSort("risk")}>
                      Max Risk {sortIcon("risk")}
                    </TableHead>
                    <TableHead className="text-[11px] font-mono">Why</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {buyNowRows.map((it) => {
                    const tp = it.trade_plan;
                    return (
                      <TableRow
                        key={it.ticker}
                        onClick={() => setSelectedItem(it)}
                        className="cursor-pointer hover:bg-emerald-500/[0.06] transition-colors"
                      >
                        <TableCell className="py-2.5">
                          <div className="font-mono font-bold text-xs">{it.ticker}</div>
                          <div className="text-[10px] text-muted-foreground truncate max-w-[140px]">
                            {it.sector || it.name}
                          </div>
                        </TableCell>
                        <TableCell className="py-2.5">
                          <DecisionVerdictBadge action={it.action} label={it.action_label} conviction={it.conviction_pct} />
                        </TableCell>
                        <TableCell className="py-2.5 text-center font-mono text-xs font-bold text-emerald-600 dark:text-emerald-400">
                          {it.bull_families}/3
                        </TableCell>
                        <TableCell className="py-2.5 text-right font-mono text-xs tabular-nums font-semibold">
                          {fmtInr(tp.entry, 2)}
                        </TableCell>
                        <TableCell className="py-2.5 text-right font-mono text-xs tabular-nums text-rose-600 dark:text-rose-400">
                          {fmtInr(tp.stop_loss, 2)}
                        </TableCell>
                        <TableCell className="py-2.5 text-right font-mono text-xs tabular-nums text-emerald-600 dark:text-emerald-400">
                          {fmtInr(tp.target_1, 2)}
                        </TableCell>
                        <TableCell className="py-2.5 text-right font-mono text-xs tabular-nums font-bold">
                          {tp.rr_ratio != null ? `1:${tp.rr_ratio.toFixed(2)}` : "—"}
                        </TableCell>
                        <TableCell className="py-2.5 text-right font-mono text-xs tabular-nums">
                          {tp.qty_for_budget || "—"}
                        </TableCell>
                        <TableCell className="py-2.5 text-right font-mono text-xs tabular-nums text-rose-600 dark:text-rose-400">
                          {fmtInr(tp.max_risk_inr)}
                        </TableCell>
                        <TableCell className="py-2.5 text-[11px] text-muted-foreground max-w-[260px] truncate">
                          {it.summary}
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </div>
          )
        ) : activeTab === "holdings" ? (
          holdingsRows.length === 0 ? (
            <div className="px-4 py-12 text-center text-xs text-muted-foreground">
              {q ? "No holdings match your filter." : (
                <>
                  No live holdings matched. Connect Dhan or Kite in{" "}
                  <Link href="/equity-portfolio-analysis" className="text-primary hover:underline">Holdings</Link>.
                </>
              )}
            </div>
          ) : (
            <div className="overflow-auto max-h-[calc(100vh-245px)] min-h-[300px]">
              <Table className="min-w-[820px]">
                <TableHeader className="sticky top-0 z-10 bg-card">
                  <TableRow className="bg-muted/30">
                    <TableHead className="text-[11px] font-mono cursor-pointer" onClick={() => toggleSort("ticker")}>
                      Stock {sortIcon("ticker")}
                    </TableHead>
                    <TableHead className="text-[11px] font-mono cursor-pointer" onClick={() => toggleSort("h_action")}>
                      Your Action {sortIcon("h_action")}
                    </TableHead>
                    <TableHead className="text-[11px] font-mono cursor-pointer" onClick={() => toggleSort("conviction")}>
                      Desk Verdict {sortIcon("conviction")}
                    </TableHead>
                    <TableHead className="text-[11px] font-mono text-right">Qty / Avg</TableHead>
                    <TableHead className="text-[11px] font-mono text-right cursor-pointer" onClick={() => toggleSort("value")}>
                      LTP / Value {sortIcon("value")}
                    </TableHead>
                    <TableHead className="text-[11px] font-mono text-right cursor-pointer" onClick={() => toggleSort("pnl")}>
                      P&amp;L {sortIcon("pnl")}
                    </TableHead>
                    <TableHead className="text-[11px] font-mono">Why</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {holdingsRows.map((it) => {
                    const h = it.holding!;
                    const pnlPos = (h.pnl ?? 0) >= 0;
                    return (
                      <TableRow
                        key={`h-${it.ticker}`}
                        onClick={() => setSelectedItem(it)}
                        className="cursor-pointer hover:bg-muted/40 transition-colors"
                      >
                        <TableCell className="py-2.5">
                          <div className="font-mono font-bold text-xs">{it.ticker}</div>
                          <div className="text-[10px] text-muted-foreground truncate max-w-[140px]">
                            {h.source} · {it.sector || "Equity"}
                          </div>
                        </TableCell>
                        <TableCell className="py-2.5">
                          <DecisionVerdictBadge action={h.holding_action} label={h.holding_action} />
                        </TableCell>
                        <TableCell className="py-2.5">
                          <DecisionVerdictBadge action={it.action} label={it.action_label} conviction={it.conviction_pct} />
                        </TableCell>
                        <TableCell className="py-2.5 text-right font-mono text-xs tabular-nums">
                          <div>{h.quantity} sh</div>
                          <div className="text-[10px] text-muted-foreground">Avg {fmtInr(h.average_price, 2)}</div>
                        </TableCell>
                        <TableCell className="py-2.5 text-right font-mono text-xs tabular-nums">
                          <div>{fmtInr(it.price, 2)}</div>
                          <div className="text-[10px] text-muted-foreground">{fmtInr(h.current_value)}</div>
                        </TableCell>
                        <TableCell className="py-2.5 text-right font-mono text-xs tabular-nums">
                          <div className={pnlPos ? "text-emerald-600 dark:text-emerald-400 font-semibold" : "text-rose-600 dark:text-rose-400 font-semibold"}>
                            {h.pnl != null ? `${pnlPos ? "+" : ""}${fmtInr(h.pnl)}` : "—"}
                          </div>
                          <div className={`text-[10px] ${pnlPos ? "text-emerald-600/80 dark:text-emerald-400/80" : "text-rose-600/80 dark:text-rose-400/80"}`}>
                            {h.pnl_pct != null ? `${pnlPos ? "+" : ""}${h.pnl_pct.toFixed(1)}%` : ""}
                          </div>
                        </TableCell>
                        <TableCell className="py-2.5 text-[11px] text-muted-foreground max-w-[300px] truncate">
                          {h.holding_reason}
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </div>
          )
        ) : activeTab === "wait_dip" ? (
          waitDipRows.length === 0 ? (
            <div className="px-4 py-12 text-center text-xs text-muted-foreground">
              No extended bullish stocks waiting for a pullback.
            </div>
          ) : (
            <div className="overflow-auto max-h-[calc(100vh-245px)] min-h-[300px]">
              <Table className="min-w-[780px]">
                <TableHeader className="sticky top-0 z-10 bg-card">
                  <TableRow className="bg-muted/30">
                    <TableHead className="text-[11px] font-mono cursor-pointer" onClick={() => toggleSort("ticker")}>
                      Stock {sortIcon("ticker")}
                    </TableHead>
                    <TableHead className="text-[11px] font-mono">Verdict</TableHead>
                    <TableHead className="text-[11px] font-mono text-right cursor-pointer" onClick={() => toggleSort("price")}>
                      LTP {sortIcon("price")}
                    </TableHead>
                    <TableHead className="text-[11px] font-mono text-right cursor-pointer" onClick={() => toggleSort("dist_s1")}>
                      Above S1 {sortIcon("dist_s1")}
                    </TableHead>
                    <TableHead className="text-[11px] font-mono text-right cursor-pointer" onClick={() => toggleSort("entry")}>
                      Ideal Entry {sortIcon("entry")}
                    </TableHead>
                    <TableHead className="text-[11px] font-mono text-right">SL / T1</TableHead>
                    <TableHead className="text-[11px] font-mono">Why Waiting</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {waitDipRows.map((it) => (
                    <TableRow
                      key={it.ticker}
                      onClick={() => setSelectedItem(it)}
                      className="cursor-pointer hover:bg-muted/40"
                    >
                      <TableCell className="py-2.5 font-mono font-bold text-xs">
                        {it.ticker}
                        <div className="text-[10px] font-normal text-muted-foreground truncate max-w-[140px]">
                          {it.sector}
                        </div>
                      </TableCell>
                      <TableCell className="py-2.5">
                        <DecisionVerdictBadge action={it.action} label={it.action_label} />
                      </TableCell>
                      <TableCell className="py-2.5 text-right font-mono text-xs tabular-nums">
                        {fmtInr(it.price, 2)}
                      </TableCell>
                      <TableCell className="py-2.5 text-right font-mono text-xs tabular-nums text-amber-600 dark:text-amber-400">
                        {it.dist_s1_pct != null ? `+${it.dist_s1_pct.toFixed(1)}%` : "—"}
                      </TableCell>
                      <TableCell className="py-2.5 text-right font-mono text-xs tabular-nums">
                        {fmtInr(it.trade_plan.entry, 2)}
                      </TableCell>
                      <TableCell className="py-2.5 text-right font-mono text-[11px] tabular-nums">
                        <span className="text-rose-600 dark:text-rose-400">{fmtInr(it.trade_plan.stop_loss, 1)}</span>
                        {" / "}
                        <span className="text-emerald-600 dark:text-emerald-400">{fmtInr(it.trade_plan.target_1, 1)}</span>
                      </TableCell>
                      <TableCell className="py-2.5 text-[11px] text-muted-foreground max-w-[280px] truncate">
                        {it.summary}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )
        ) : blockedRows.length === 0 ? (
          <div className="px-4 py-12 text-center text-xs text-muted-foreground">
            No blocked stocks match the current filter.
          </div>
        ) : (
          <div className="overflow-auto max-h-[calc(100vh-245px)] min-h-[300px]">
            <Table className="min-w-[780px]">
              <TableHeader className="sticky top-0 z-10 bg-card">
                <TableRow className="bg-muted/30">
                  <TableHead className="text-[11px] font-mono cursor-pointer" onClick={() => toggleSort("ticker")}>
                    Stock {sortIcon("ticker")}
                  </TableHead>
                  <TableHead className="text-[11px] font-mono">Blocked As</TableHead>
                  <TableHead className="text-[11px] font-mono text-center">Bull / Bear</TableHead>
                  <TableHead className="text-[11px] font-mono text-right cursor-pointer" onClick={() => toggleSort("price")}>
                    LTP {sortIcon("price")}
                  </TableHead>
                  <TableHead className="text-[11px] font-mono text-right cursor-pointer" onClick={() => toggleSort("ml")}>
                    ML 10D UP {sortIcon("ml")}
                  </TableHead>
                  <TableHead className="text-[11px] font-mono">Why Blocked</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {blockedRows.map((it) => (
                  <TableRow
                    key={it.ticker}
                    onClick={() => setSelectedItem(it)}
                    className="cursor-pointer hover:bg-muted/40"
                  >
                    <TableCell className="py-2.5 font-mono font-bold text-xs">
                      {it.ticker}
                      <div className="text-[10px] font-normal text-muted-foreground truncate max-w-[140px]">
                        {it.sector}
                      </div>
                    </TableCell>
                    <TableCell className="py-2.5">
                      <DecisionVerdictBadge action={it.action} label={it.action_label} />
                    </TableCell>
                    <TableCell className="py-2.5 text-center font-mono text-xs tabular-nums">
                      <span className="text-emerald-600 dark:text-emerald-400">{it.bull_families}</span>
                      {" / "}
                      <span className="text-rose-600 dark:text-rose-400">{it.bear_families}</span>
                    </TableCell>
                    <TableCell className="py-2.5 text-right font-mono text-xs tabular-nums">
                      {fmtInr(it.price, 2)}
                    </TableCell>
                    <TableCell className="py-2.5 text-right font-mono text-xs tabular-nums">
                      {it.ml_10d_up_pct != null ? `${it.ml_10d_up_pct.toFixed(1)}%` : "—"}
                    </TableCell>
                    <TableCell className="py-2.5 text-[11px] text-muted-foreground max-w-[340px] truncate">
                      {it.summary}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        )}
      </section>

      <DecisionSheetModal
        item={selectedItem}
        budget={budget}
        onClose={() => setSelectedItem(null)}
      />
    </div>
  );
}
