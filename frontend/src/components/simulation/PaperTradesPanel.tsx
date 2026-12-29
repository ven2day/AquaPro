"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import {
  bulkDeletePaperTrades,
  closePaperTrade,
  deletePaperTrade,
  openPaperTrade,
  refreshPaperTrades,
} from "@/lib/api";
import {
  type ClosePaperTradeResponse,
  type PaperTrade,
  type PaperTradingStats,
  type RefreshPaperTradesResponse,
  type SortState,
  SortableHead,
  PaperTradeRow,
  sourceConfig,
  sortRows,
  toggleSort,
} from "@/components/simulation/simulation-shared";
import type { SimulationDecisionSummary } from "@/components/simulation/SimulationAdvisorDeck";
import { TickerSearch } from "@/components/TickerSearch";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { errorMessage } from "@/lib/utils";
import { toast } from "sonner";
import {
  CandlestickChart,
  Loader2,
  PlusCircle,
  RefreshCw,
  Rocket,
  Search,
  Trash2,
  TrendingDown,
  TrendingUp,
} from "lucide-react";

export interface PaperTradesPanelProps {
  trades: PaperTrade[];
  stats: PaperTradingStats | null;
  loading: boolean;
  decisionSummary: SimulationDecisionSummary | null;
  onReload: () => Promise<void>;
  onReloadSummary: () => void;
  onOpenChart: (modal: {
    symbol: string;
    interval: string;
    subtitle?: string;
    tradePlan?: {
      entry?: number | null;
      stopLoss?: number | null;
      target1?: number | null;
      target2?: number | null;
    };
  }) => void;
}

type StatusFilter = "all" | "active" | "closed";
type SignalFilter = "ALL" | "STRONG BUY" | "BUY" | "SELL" | "STRONG SELL";

function normalizeBlotterSignal(sig: string | null | undefined, dir?: string | null): string {
  const s = (sig || "").trim().toUpperCase().replace(/_/g, " ");
  if (s === "STRONG BUY" || s === "OVERWEIGHT") return "STRONG BUY";
  if (s === "BUY" || s === "LONG") return "BUY";
  if (s === "STRONG SELL") return "STRONG SELL";
  if (s === "SELL" || s === "SHORT" || s === "UNDERWEIGHT") return "SELL";
  return (dir || "").toUpperCase() === "SHORT" ? "SELL" : "BUY";
}

function fmtInr(v: number): string {
  const abs = Math.abs(Math.round(v));
  return `${v < 0 ? "−" : ""}₹${abs.toLocaleString("en-IN")}`;
}

export function PaperTradesPanel({
  trades,
  stats,
  loading,
  decisionSummary,
  onReload,
  onReloadSummary,
  onOpenChart,
}: PaperTradesPanelProps) {
  const [refreshing, setRefreshing] = useState(false);

  // Order ticket state
  const [quickTicker, setQuickTicker] = useState("");
  const [quickSignal, setQuickSignal] = useState<"BUY" | "STRONG BUY" | "SELL" | "STRONG SELL">("BUY");
  const [quickTimeframe, setQuickTimeframe] = useState<"1d" | "4h" | "2h">("1d");
  const [sizingMode, setSizingMode] = useState<"capital" | "shares">("capital");
  const [capitalText, setCapitalText] = useState("50000");
  const [sharesText, setSharesText] = useState("10");
  const [slText, setSlText] = useState("");
  const [t1Text, setT1Text] = useState("");
  const [quickNotes, setQuickNotes] = useState("");
  const [launchingQuick, setLaunchingQuick] = useState(false);

  // Blotter controls
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [dirFilter, setDirFilter] = useState<SignalFilter>("ALL");
  const [searchText, setSearchText] = useState("");
  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set());
  const [closingId, setClosingId] = useState<number | null>(null);
  const [confirmClearClosed, setConfirmClearClosed] = useState(false);
  const [bulkBusy, setBulkBusy] = useState(false);

  const [showAllPaperHorizons, setShowAllPaperHorizons] = useState(false);
  const [paperSort, setPaperSort] = useState<SortState<string> | null>(null);
  const [strategyStatsSort, setStrategyStatsSort] = useState<SortState<string> | null>(null);

  const setChartModal = onOpenChart;
  const p5 = stats?.horizon_5d ?? decisionSummary?.paper?.horizon_5d;
  const p15 = stats?.horizon_15d;
  const p30 = stats?.horizon_30d;
  const liveSum = stats?.live_summary;

  const activeTradesCount = useMemo(() => trades.filter((t) => t.status === "active").length, [trades]);
  const closedTradesCount = trades.length - activeTradesCount;

  const existingOpenForTicker = useMemo(() => {
    const clean = quickTicker.trim().toUpperCase();
    if (!clean) return null;
    return trades.find((t) => t.ticker === clean && t.status === "active") || null;
  }, [trades, quickTicker]);

  const handleRefresh = async () => {
    setRefreshing(true);
    try {
      const r = (await refreshPaperTrades()) as RefreshPaperTradesResponse;
      toast.success(`Live prices & outcomes updated (${r.total_active} active, ${r.updated} milestones)`);
      await onReload();
      onReloadSummary();
    } catch (e) {
      toast.error(errorMessage(e, "Refresh failed"));
    } finally {
      setRefreshing(false);
    }
  };

  const handleQuickLaunchPaper = async () => {
    const ticker = quickTicker.trim().toUpperCase();
    if (!ticker) {
      toast.error("Enter an NSE/BSE ticker symbol first");
      return;
    }

    const capVal = Number(capitalText);
    const qtyVal = Number(sharesText);
    const slVal = Number(slText);
    const t1Val = Number(t1Text);

    if (sizingMode === "capital" && (!Number.isFinite(capVal) || capVal <= 0)) {
      toast.error("Enter a valid positive capital amount in ₹");
      return;
    }
    if (sizingMode === "shares" && (!Number.isFinite(qtyVal) || qtyVal < 1)) {
      toast.error("Enter at least 1 share");
      return;
    }
    if (slText.trim() && (!Number.isFinite(slVal) || slVal <= 0)) {
      toast.error("Invalid Stop-Loss price");
      return;
    }
    if (t1Text.trim() && (!Number.isFinite(t1Val) || t1Val <= 0)) {
      toast.error("Invalid Target 1 price");
      return;
    }

    setLaunchingQuick(true);
    try {
      const res = (await openPaperTrade({
        ticker,
        source: "manual",
        strategy: `Manual Desk (${quickTimeframe.toUpperCase()} · ${quickSignal})`,
        signal: quickSignal,
        timeframe: quickTimeframe,
        quantity: sizingMode === "shares" ? Math.round(qtyVal) : undefined,
        capital_inr: sizingMode === "capital" ? capVal : undefined,
        stop_loss: slText.trim() ? slVal : undefined,
        target_1: t1Text.trim() ? t1Val : undefined,
        notes: quickNotes.trim() || undefined,
      })) as {
        ok?: boolean;
        error?: string;
        entry_price?: number;
        quantity?: number;
        capital_inr?: number;
        stop_loss?: number;
        target_1?: number;
        timeframe?: string;
        action?: string;
      };
      if (res.ok === false) {
        toast.error(res.error || `Failed to open ${ticker}`);
      } else if (res.action === "closed_existing") {
        toast.success(`Closed existing ${ticker} holding (${quickSignal})`, {
          description: "Matches NSE cash-delivery rules (no overnight short).",
        });
        setQuickTicker("");
        setSlText("");
        setT1Text("");
        setQuickNotes("");
        await onReload();
        onReloadSummary();
      } else {
        const tfLabel = (res.timeframe || quickTimeframe).toUpperCase();
        toast.success(`Paper Order Filled: ${ticker} (${tfLabel} · ${quickSignal})`, {
          description: `${res.quantity ?? 1} sh @ ₹${res.entry_price} · SL ₹${res.stop_loss ?? "—"} · T1 ₹${res.target_1 ?? "—"}`,
        });
        setQuickTicker("");
        setSlText("");
        setT1Text("");
        setQuickNotes("");
        await onReload();
        onReloadSummary();
      }
    } catch (e) {
      toast.error(errorMessage(e, "Failed to open paper trade"));
    } finally {
      setLaunchingQuick(false);
    }
  };

  const handleClose = async (id: number) => {
    setClosingId(id);
    try {
      const result = (await closePaperTrade(id)) as ClosePaperTradeResponse;
      if (result.ok) {
        const pnl = result.pnl_pct;
        toast.success(
          `Closed ${result.ticker} @ ₹${result.close_price} (${pnl >= 0 ? "+" : ""}${pnl}%)`,
        );
      } else {
        toast.error(result.error || "Close failed");
      }
    } catch (e) {
      toast.error(errorMessage(e, "Failed to close trade"));
    } finally {
      setClosingId(null);
    }
    await onReload();
    onReloadSummary();
  };

  const handleDelete = async (id: number) => {
    try {
      await deletePaperTrade(id);
      setSelectedIds((prev) => {
        const next = new Set(prev);
        next.delete(id);
        return next;
      });
      toast.success("Paper trade removed");
      await onReload();
      onReloadSummary();
    } catch (e) {
      toast.error(errorMessage(e, "Delete failed"));
    }
  };

  const handleBulkDelete = async (opts: { ids?: number[]; status?: string }) => {
    setBulkBusy(true);
    try {
      const res = (await bulkDeletePaperTrades(opts)) as { ok?: boolean; deleted?: number };
      const cnt = res?.deleted ?? 0;
      setSelectedIds(new Set());
      setConfirmClearClosed(false);
      toast.success(`Removed ${cnt} paper trade${cnt === 1 ? "" : "s"}`);
      await onReload();
      onReloadSummary();
    } catch (e) {
      toast.error(errorMessage(e, "Bulk delete failed"));
    } finally {
      setBulkBusy(false);
    }
  };

  const handleBulkClose = async () => {
    const ids = Array.from(selectedIds);
    const activeSelected = sortedTrades.filter((t) => ids.includes(t.id) && t.status === "active");
    if (activeSelected.length === 0) return;
    setBulkBusy(true);
    let okCount = 0;
    let failCount = 0;
    try {
      for (const t of activeSelected) {
        try {
          const res = (await closePaperTrade(t.id)) as ClosePaperTradeResponse;
          if (res?.ok) okCount += 1;
          else failCount += 1;
        } catch {
          failCount += 1;
        }
      }
      if (okCount > 0 && failCount === 0) {
        toast.success(`Closed ${okCount} active trade${okCount === 1 ? "" : "s"} at LTP`);
      } else if (okCount > 0) {
        toast.warning(`Closed ${okCount} trade(s), ${failCount} failed`);
      } else {
        toast.error(`Failed to close ${failCount} selected trade(s)`);
      }
      setSelectedIds(new Set());
      await onReload();
      onReloadSummary();
    } finally {
      setBulkBusy(false);
    }
  };

  const filteredTrades = useMemo(() => {
    const q = searchText.trim().toUpperCase();
    return trades.filter((t) => {
      if (statusFilter === "active" && t.status !== "active") return false;
      if (statusFilter === "closed" && t.status === "active") return false;
      if (dirFilter !== "ALL" && normalizeBlotterSignal(t.signal, t.direction) !== dirFilter) return false;
      if (q) {
        const hit =
          t.ticker.toUpperCase().includes(q) ||
          (t.strategy || "").toUpperCase().includes(q) ||
          (t.notes || "").toUpperCase().includes(q);
        if (!hit) return false;
      }
      return true;
    });
  }, [trades, statusFilter, dirFilter, searchText]);

  const sortedTrades = useMemo(() => {
    return sortRows(filteredTrades, paperSort, (t, key) => {
      switch (key) {
        case "entry_date": return t.entry_datetime || t.entry_date;
        case "ticker": return t.ticker;
        case "quantity": return Number(t.capital_inr || (t.quantity || 1) * t.entry_price);
        case "entry_price": return t.entry_price;
        case "live_pnl": return t.live_pnl_inr;
        case "pnl_1d_pct": return t.pnl_1d_pct;
        case "pnl_3d_pct": return t.pnl_3d_pct;
        case "pnl_5d_pct": return t.pnl_5d_pct;
        case "pnl_10d_pct": return t.pnl_10d_pct;
        case "pnl_15d_pct": return t.pnl_15d_pct;
        case "pnl_30d_pct": return t.pnl_30d_pct;
        case "status": return t.status;
        default: return null;
      }
    });
  }, [filteredTrades, paperSort]);

  const allVisibleSelected =
    sortedTrades.length > 0 && sortedTrades.every((t) => selectedIds.has(t.id));

  const toggleAllVisible = () => {
    const visIds = new Set(sortedTrades.map((t) => t.id));
    if (allVisibleSelected) {
      setSelectedIds((prev) => new Set(Array.from(prev).filter((id) => !visIds.has(id))));
    } else {
      setSelectedIds((prev) => {
        const next = new Set(prev);
        visIds.forEach((id) => next.add(id));
        return next;
      });
    }
  };

  const toggleOne = (id: number) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  return (
    <div className="space-y-3.5">
      {/* Live Portfolio Mark-to-Market KPI Strip */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">
        <Card className="py-0">
          <CardContent className="p-3.5">
            <p className="text-[11px] uppercase tracking-wider text-muted-foreground font-semibold">
              Open Exposure
            </p>
            <div className="flex items-baseline gap-2 mt-1">
              <span className="text-xl font-bold tabular-nums font-mono">
                {fmtInr(liveSum?.capital_deployed_inr ?? 0)}
              </span>
              <Badge variant="outline" className="text-[10px] font-mono">
                {activeTradesCount} active
              </Badge>
            </div>
            <p className="text-[11px] text-muted-foreground mt-0.5">
              {trades.length} total trades ({closedTradesCount} closed)
            </p>
          </CardContent>
        </Card>

        <Card className={`py-0 ${(liveSum?.unrealized_pnl_inr ?? 0) > 0 ? "border-emerald-500/35" : (liveSum?.unrealized_pnl_inr ?? 0) < 0 ? "border-rose-500/35" : ""}`}>
          <CardContent className="p-3.5">
            <p className="text-[11px] uppercase tracking-wider text-muted-foreground font-semibold">
              Live Open P&amp;L
            </p>
            <div className="flex items-baseline gap-2 mt-1 font-mono tabular-nums">
              <span className={`text-xl font-bold ${(liveSum?.unrealized_pnl_inr ?? 0) > 0 ? "text-emerald-500" : (liveSum?.unrealized_pnl_inr ?? 0) < 0 ? "text-rose-500" : "text-foreground"}`}>
                {(liveSum?.unrealized_pnl_inr ?? 0) >= 0 ? "+" : ""}{fmtInr(liveSum?.unrealized_pnl_inr ?? 0)}
              </span>
              <span className={`text-xs font-semibold ${(liveSum?.unrealized_pnl_pct ?? 0) >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
                {(liveSum?.unrealized_pnl_pct ?? 0) >= 0 ? "+" : ""}{(liveSum?.unrealized_pnl_pct ?? 0).toFixed(2)}%
              </span>
            </div>
            <p className="text-[11px] text-muted-foreground mt-0.5">
              Mark-to-market across active trades
            </p>
          </CardContent>
        </Card>

        <Card className="py-0">
          <CardContent className="p-3.5">
            <p className="text-[11px] uppercase tracking-wider text-muted-foreground font-semibold">
              Realized / Closed
            </p>
            <div className="flex items-baseline gap-2 mt-1 font-mono tabular-nums">
              <span className={`text-xl font-bold ${(liveSum?.realized_pnl_inr ?? 0) > 0 ? "text-emerald-500" : (liveSum?.realized_pnl_inr ?? 0) < 0 ? "text-rose-500" : "text-foreground"}`}>
                {(liveSum?.realized_pnl_inr ?? 0) >= 0 ? "+" : ""}{fmtInr(liveSum?.realized_pnl_inr ?? 0)}
              </span>
              {closedTradesCount > 0 && (
                <Badge variant="outline" className="text-[10px]">
                  {liveSum?.closed_win_rate ?? 0}% win
                </Badge>
              )}
            </div>
            <p className="text-[11px] text-muted-foreground mt-0.5">
              {closedTradesCount > 0 ? `${closedTradesCount} settled paper trades` : "Close an active trade to realize P&L"}
            </p>
          </CardContent>
        </Card>

        <Card className="py-0">
          <CardContent className="p-3.5">
            <p className="text-[11px] uppercase tracking-wider text-muted-foreground font-semibold">
              Multi-Day Hit Rate
            </p>
            <div className="grid grid-cols-3 gap-1.5 mt-1.5 text-center font-mono tabular-nums">
              {(
                [
                  ["5D", p5],
                  ["15D", p15],
                  ["30D", p30],
                ] as const
              ).map(([tag, h]) => (
                <div key={tag} className="rounded border border-border/70 bg-muted/30 px-1.5 py-1">
                  <div className="text-[10px] text-muted-foreground">{tag}</div>
                  <div className={`text-xs font-bold ${(h?.count ?? 0) > 0 && (h?.win_rate ?? 0) >= 55 ? "text-emerald-500" : ""}`}>
                    {(h?.count ?? 0) > 0 ? `${h!.win_rate}%` : "—"}
                  </div>
                </div>
              ))}
            </div>
          </CardContent>
        </Card>
      </div>

      {/* Pro Paper Order Ticket */}
      <Card className="border-primary/25 bg-card/90 py-0">
        <CardContent className="p-3.5 sm:p-4 space-y-3">
          <div className="flex items-center justify-between flex-wrap gap-2">
            <div className="flex items-center gap-2 flex-wrap">
              <PlusCircle className="h-4 w-4 text-primary" />
              <span className="text-sm font-semibold">Paper Order Ticket</span>
              <Badge variant="outline" className="text-[10px] font-mono">
                Auto-computes 1.5× ATR SL &amp; Targets
              </Badge>
              {existingOpenForTicker && (
                <Badge variant="outline" className="text-[10px] border-amber-500/45 bg-amber-500/10 text-amber-600 dark:text-amber-300">
                  Already holding {existingOpenForTicker.ticker} ({existingOpenForTicker.direction})
                </Badge>
              )}
            </div>
            <div className="flex items-center gap-2">
              <Link href="/recommendations" className="text-xs text-primary hover:underline">
                Pick from Signals →
              </Link>
              <Button onClick={handleRefresh} disabled={refreshing} variant="outline" size="sm" className="h-7 text-xs gap-1">
                {refreshing ? <Loader2 className="h-3 w-3 animate-spin" /> : <RefreshCw className="h-3 w-3" />}
                Sync LTP
              </Button>
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-6 lg:grid-cols-12 gap-2 items-end">
            {/* Ticker */}
            <div className="sm:col-span-3 lg:col-span-3">
              <label className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground block mb-1">
                Symbol
              </label>
              <TickerSearch
                value={quickTicker}
                onChange={(v) => setQuickTicker(v.toUpperCase())}
                placeholder="RELIANCE, TCS, HAL..."
                className="h-9 text-xs"
                disabled={launchingQuick}
              />
            </div>

            {/* Signal */}
            <div className="sm:col-span-3 lg:col-span-3">
              <label className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground block mb-1">
                Signal
              </label>
              <div className="grid grid-cols-4 gap-0.5 rounded-md border border-input p-0.5 bg-muted/30 h-9">
                {(
                  [
                    ["STRONG BUY", "S.BUY", "bg-emerald-700 text-white"],
                    ["BUY", "BUY", "bg-emerald-600 text-white"],
                    ["SELL", "SELL", "bg-rose-600 text-white"],
                    ["STRONG SELL", "S.SELL", "bg-rose-700 text-white"],
                  ] as const
                ).map(([sig, label, activeCls]) => (
                  <button
                    key={sig}
                    type="button"
                    title={sig}
                    onClick={() => setQuickSignal(sig)}
                    className={`rounded text-[10px] font-semibold flex items-center justify-center transition-colors ${
                      quickSignal === sig
                        ? `${activeCls} shadow-xs`
                        : "text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>

            {/* Capital / Qty */}
            <div className="sm:col-span-2 lg:col-span-2">
              <div className="flex items-center justify-between mb-1">
                <label className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
                  {sizingMode === "capital" ? "Capital (₹)" : "Shares"}
                </label>
                <button
                  type="button"
                  onClick={() => setSizingMode((m) => (m === "capital" ? "shares" : "capital"))}
                  className="text-[10px] font-mono text-primary hover:underline"
                >
                  {sizingMode === "capital" ? "Switch to Qty" : "Switch to ₹"}
                </button>
              </div>
              {sizingMode === "capital" ? (
                <Input
                  type="number"
                  min={1000}
                  step={5000}
                  value={capitalText}
                  onChange={(e) => setCapitalText(e.target.value)}
                  className="h-9 text-xs font-mono"
                  disabled={launchingQuick}
                />
              ) : (
                <Input
                  type="number"
                  min={1}
                  step={1}
                  value={sharesText}
                  onChange={(e) => setSharesText(e.target.value)}
                  className="h-9 text-xs font-mono"
                  disabled={launchingQuick}
                />
              )}
            </div>

            {/* TF */}
            <div className="sm:col-span-1 lg:col-span-1">
              <label className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground block mb-1">
                TF
              </label>
              <select
                aria-label="Trade timeframe"
                value={quickTimeframe}
                onChange={(e) => setQuickTimeframe(e.target.value as "1d" | "4h" | "2h")}
                disabled={launchingQuick}
                className="h-9 w-full rounded-md border border-input bg-background px-1.5 text-xs font-mono"
              >
                <option value="1d">1D</option>
                <option value="4h">4H</option>
                <option value="2h">2H</option>
              </select>
            </div>

            {/* SL & T1 optional */}
            <div className="sm:col-span-3 lg:col-span-2 grid grid-cols-2 gap-1.5">
              <div>
                <label className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground block mb-1">
                  SL (opt)
                </label>
                <Input
                  type="number"
                  placeholder="Auto"
                  value={slText}
                  onChange={(e) => setSlText(e.target.value)}
                  className="h-9 text-xs font-mono"
                  disabled={launchingQuick}
                />
              </div>
              <div>
                <label className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground block mb-1">
                  T1 (opt)
                </label>
                <Input
                  type="number"
                  placeholder="Auto"
                  value={t1Text}
                  onChange={(e) => setT1Text(e.target.value)}
                  className="h-9 text-xs font-mono"
                  disabled={launchingQuick}
                />
              </div>
            </div>

            {/* Bars + Execute */}
            <div className="sm:col-span-6 lg:col-span-2 flex gap-1.5">
              <Button
                type="button"
                variant="outline"
                disabled={!quickTicker.trim()}
                className="h-9 px-2.5 text-xs gap-1"
                title="Preview candlestick chart before placing paper order"
                onClick={() =>
                  setChartModal({
                    symbol: quickTicker.trim().toUpperCase(),
                    interval: quickTimeframe,
                    subtitle: `Preview ${quickTimeframe.toUpperCase()} · ${quickSignal}`,
                  })
                }
              >
                <CandlestickChart className="h-3.5 w-3.5" />
              </Button>
              <Button
                type="button"
                onClick={handleQuickLaunchPaper}
                disabled={launchingQuick}
                className="flex-1 h-9 text-xs gap-1 font-semibold"
              >
                {launchingQuick ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Rocket className="h-3.5 w-3.5" />}
                Open Trade
              </Button>
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
            <div className="flex items-center gap-1.5 flex-wrap text-[11px]">
              <span className="text-muted-foreground">Presets:</span>
              {[25000, 50000, 100000].map((amt) => (
                <button
                  key={amt}
                  type="button"
                  onClick={() => {
                    setSizingMode("capital");
                    setCapitalText(String(amt));
                  }}
                  className={`rounded border px-2 py-0.5 font-mono transition-colors ${
                    sizingMode === "capital" && capitalText === String(amt)
                      ? "border-primary bg-primary/10 text-primary font-semibold"
                      : "border-border text-muted-foreground hover:text-foreground"
                  }`}
                >
                  ₹{(amt / 1000).toFixed(0)}k
                </button>
              ))}
            </div>
            <div className="w-full sm:w-64">
              <Input
                value={quickNotes}
                onChange={(e) => setQuickNotes(e.target.value)}
                placeholder="Optional thesis / setup note..."
                className="h-7 text-xs"
                disabled={launchingQuick}
              />
            </div>
          </div>
        </CardContent>
      </Card>

      {/* Live Blotter & Positions Table */}
      <Card className="overflow-hidden py-0">
        <CardHeader className="px-4 py-3 border-b border-border/70 space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 flex-wrap">
              <CardTitle className="text-sm">Paper Trading Blotter</CardTitle>
              <div className="inline-flex rounded-lg border border-border bg-muted/40 p-0.5 text-xs">
                {(
                  [
                    ["all", `All (${trades.length})`],
                    ["active", `Active (${activeTradesCount})`],
                    ["closed", `Closed (${closedTradesCount})`],
                  ] as const
                ).map(([k, lbl]) => (
                  <button
                    key={k}
                    type="button"
                    onClick={() => setStatusFilter(k)}
                    className={`px-2.5 py-1 rounded-md font-medium transition-colors ${
                      statusFilter === k
                        ? "bg-background text-foreground shadow-xs"
                        : "text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {lbl}
                  </button>
                ))}
              </div>

              <div className="inline-flex rounded-lg border border-border bg-muted/40 p-0.5 text-xs">
                {(["ALL", "STRONG BUY", "BUY", "SELL", "STRONG SELL"] as const).map((df) => (
                  <button
                    key={df}
                    type="button"
                    onClick={() => setDirFilter(df)}
                    className={`px-2 py-1 rounded-md font-mono text-[10px] transition-colors ${
                      dirFilter === df
                        ? "bg-background text-foreground font-semibold shadow-xs"
                        : "text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {df}
                  </button>
                ))}
              </div>
            </div>

            <div className="flex items-center gap-1.5 flex-wrap">
              <div className="relative w-full sm:w-44">
                <Search className="h-3.5 w-3.5 text-muted-foreground absolute left-2.5 top-1/2 -translate-y-1/2" />
                <Input
                  value={searchText}
                  onChange={(e) => setSearchText(e.target.value)}
                  placeholder="Filter symbol / strategy..."
                  className="h-7 pl-8 text-xs"
                />
              </div>

              {selectedIds.size > 0 && (
                <>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={bulkBusy}
                    className="h-7 text-xs font-mono"
                    onClick={() => void handleBulkClose()}
                  >
                    Exit Selected ({selectedIds.size})
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="destructive"
                    disabled={bulkBusy}
                    className="h-7 text-xs gap-1"
                    onClick={() => void handleBulkDelete({ ids: Array.from(selectedIds) })}
                  >
                    <Trash2 className="h-3 w-3" /> Delete ({selectedIds.size})
                  </Button>
                </>
              )}

              {closedTradesCount > 0 && (
                confirmClearClosed ? (
                  <div className="inline-flex items-center gap-1">
                    <Button
                      type="button"
                      size="sm"
                      variant="destructive"
                      disabled={bulkBusy}
                      className="h-7 text-xs"
                      onClick={() => void handleBulkDelete({ status: "closed" })}
                    >
                      Confirm Clear {closedTradesCount}
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      disabled={bulkBusy}
                      className="h-7 px-2 text-xs"
                      onClick={() => setConfirmClearClosed(false)}
                    >
                      Cancel
                    </Button>
                  </div>
                ) : (
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    className="h-7 text-xs text-muted-foreground hover:text-rose-500"
                    onClick={() => setConfirmClearClosed(true)}
                  >
                    Clear Closed
                  </Button>
                )
              )}

              <Button
                type="button"
                size="sm"
                variant="outline"
                className="h-7 text-xs"
                onClick={() => setShowAllPaperHorizons((v) => !v)}
              >
                {showAllPaperHorizons ? "Hide +1D..+30D" : "+1D..+30D Grid"}
              </Button>
            </div>
          </div>
        </CardHeader>

        <CardContent className="p-0">
          <div className="max-h-[540px] overflow-auto [&_[data-slot=table-container]]:overflow-visible">
            <Table className="min-w-[820px]">
              <TableHeader className="sticky top-0 z-10 bg-card shadow-[inset_0_-1px_0_hsl(var(--border))]">
                <TableRow>
                  <TableHead className="w-8 pr-1">
                    <input
                      type="checkbox"
                      checked={allVisibleSelected}
                      onChange={toggleAllVisible}
                      aria-label="Select all visible trades"
                      className="h-3.5 w-3.5 rounded border-border accent-primary cursor-pointer"
                    />
                  </TableHead>
                  <SortableHead label="Opened" sortKey="entry_date" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} defaultDir="desc" />
                  <SortableHead label="Symbol & Setup" sortKey="ticker" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} />
                  <SortableHead label="Size" sortKey="quantity" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                  <SortableHead label="Entry → LTP" sortKey="entry_price" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                  <SortableHead label="Live / Net P&L" sortKey="live_pnl" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                  <TableHead className="text-xs">SL / Target Range</TableHead>
                  {showAllPaperHorizons && (
                    <>
                      <SortableHead label="+1d" sortKey="pnl_1d_pct" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                      <SortableHead label="+3d" sortKey="pnl_3d_pct" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                      <SortableHead label="+5d" sortKey="pnl_5d_pct" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                      <SortableHead label="+10d" sortKey="pnl_10d_pct" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                      <SortableHead label="+15d" sortKey="pnl_15d_pct" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                      <SortableHead label="+30d" sortKey="pnl_30d_pct" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                    </>
                  )}
                  <SortableHead label="Status" sortKey="status" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} />
                  <TableHead className="text-right text-xs">Actions</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {loading ? (
                  [0, 1, 2, 3, 4].map((idx) => (
                    <TableRow key={idx} className="animate-pulse">
                      <TableCell colSpan={showAllPaperHorizons ? 15 : 9} className="py-3">
                        <div className="h-5 rounded bg-muted/50 w-full" />
                      </TableCell>
                    </TableRow>
                  ))
                ) : sortedTrades.length === 0 ? (
                  <TableRow>
                    <TableCell colSpan={showAllPaperHorizons ? 15 : 9} className="text-center py-10 text-sm text-muted-foreground">
                      {trades.length === 0
                        ? "No paper trades yet. Place your first paper order above or launch one from Live Signals."
                        : "No paper trades match the current filters."}
                    </TableCell>
                  </TableRow>
                ) : (
                  sortedTrades.map((t) => (
                    <PaperTradeRow
                      key={t.id}
                      t={t}
                      selected={selectedIds.has(t.id)}
                      onToggleSelect={toggleOne}
                      showAllHorizons={showAllPaperHorizons}
                      closing={closingId === t.id}
                      onClose={handleClose}
                      onDelete={handleDelete}
                      onInspectChart={(tr) =>
                        setChartModal({
                          symbol: tr.ticker,
                          interval: tr.timeframe || "1d",
                          subtitle: `${tr.entry_date} · ${(tr.timeframe || "1d").toUpperCase()} · ${tr.signal || tr.direction} @ ₹${tr.entry_price}`,
                          tradePlan: {
                            entry: tr.entry_price,
                            stopLoss: tr.stop_loss,
                            target1: tr.target_1,
                            target2: tr.target_2,
                          },
                        })
                      }
                    />
                  ))
                )}
              </TableBody>
            </Table>
          </div>
        </CardContent>
      </Card>

      {/* Performance by Strategy (live MTM + settled P&L from Day 1) */}
      {trades.length > 0 && (() => {
        const byStrategy: Record<string, PaperTrade[]> = {};
        trades.forEach((t) => {
          const key = t.strategy || sourceConfig[t.source]?.label || t.source || "manual";
          if (!byStrategy[key]) byStrategy[key] = [];
          byStrategy[key].push(t);
        });

        const statsPerStrategy = Object.entries(byStrategy).map(([strategy, list]) => {
          const withLive = list.map((t) => ({
            pct: Number(t.live_pnl_pct ?? t.closed_pnl_pct ?? t.pnl_5d_pct ?? 0),
            inr: Number(t.live_pnl_inr ?? 0),
          }));
          const withInr = list.filter((t) => t.live_pnl_inr != null);
          const wins = withLive.filter((x) => x.pct > 0).length;
          const totalInr = withInr.reduce((s, t) => s + Number(t.live_pnl_inr || 0), 0);
          const avgPct = withLive.reduce((s, x) => s + x.pct, 0) / Math.max(1, withLive.length);
          const activeCnt = list.filter((t) => t.status === "active").length;
          return {
            strategy,
            count: list.length,
            activeCnt,
            hasInr: withInr.length > 0,
            win_rate: Math.round((wins / Math.max(1, withLive.length)) * 100),
            avg_pct: Math.round(avgPct * 100) / 100,
            net_inr: Math.round(totalInr),
          };
        });

        const sortedStrategyStats = sortRows(statsPerStrategy, strategyStatsSort, (s, key) => {
          switch (key) {
            case "strategy": return s.strategy;
            case "count": return s.count;
            case "active": return s.activeCnt;
            case "win_rate": return s.win_rate;
            case "avg": return s.avg_pct;
            case "net_inr": return s.net_inr;
            default: return null;
          }
        });

        return statsPerStrategy.length > 1 ? (
          <Card className="py-0 overflow-hidden">
            <CardHeader className="px-4 py-2.5 border-b border-border/60">
              <CardTitle className="text-sm">Strategy Attribution (Live + Closed P&amp;L)</CardTitle>
            </CardHeader>
            <CardContent className="p-0 overflow-x-auto">
              <Table className="min-w-[560px]">
                <TableHeader>
                  <TableRow>
                    <SortableHead label="Strategy" sortKey="strategy" sort={strategyStatsSort} onSort={(k, d) => setStrategyStatsSort((p) => toggleSort(p, k, d))} />
                    <SortableHead label="Trades" sortKey="count" sort={strategyStatsSort} onSort={(k, d) => setStrategyStatsSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                    <SortableHead label="Active" sortKey="active" sort={strategyStatsSort} onSort={(k, d) => setStrategyStatsSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                    <SortableHead label="Win %" sortKey="win_rate" sort={strategyStatsSort} onSort={(k, d) => setStrategyStatsSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                    <SortableHead label="Avg %" sortKey="avg" sort={strategyStatsSort} onSort={(k, d) => setStrategyStatsSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                    <SortableHead label="Net P&L" sortKey="net_inr" sort={strategyStatsSort} onSort={(k, d) => setStrategyStatsSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {sortedStrategyStats.map((s) => (
                    <TableRow key={s.strategy}>
                      <TableCell className="font-medium text-xs sm:text-sm">{s.strategy}</TableCell>
                      <TableCell className="text-right font-mono text-xs">{s.count}</TableCell>
                      <TableCell className="text-right font-mono text-xs">{s.activeCnt}</TableCell>
                      <TableCell className={`text-right font-mono text-xs font-semibold ${s.win_rate >= 55 ? "text-emerald-500" : s.win_rate < 45 ? "text-rose-500" : ""}`}>
                        {s.win_rate}%
                      </TableCell>
                      <TableCell className={`text-right font-mono text-xs ${s.avg_pct >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
                        {s.avg_pct >= 0 ? "+" : ""}{s.avg_pct}%
                      </TableCell>
                      <TableCell className={`text-right font-mono text-xs font-bold ${!s.hasInr ? "text-muted-foreground" : s.net_inr >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
                        {s.hasInr ? `${s.net_inr >= 0 ? "+" : ""}${fmtInr(s.net_inr)}` : "—"}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </CardContent>
          </Card>
        ) : null;
      })()}
    </div>
  );
}
