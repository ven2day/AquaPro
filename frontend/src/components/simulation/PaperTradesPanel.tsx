"use client";

import { useState } from "react";
import Link from "next/link";
import {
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
  SIGNAL_RANK,
  SortableHead,
  PaperTradeRow,
  sourceConfig,
  sortRows,
  toggleSort,
} from "@/components/simulation/simulation-shared";
import type { SimulationDecisionSummary } from "@/components/simulation/SimulationAdvisorDeck";
import { TickerSearch } from "@/components/TickerSearch";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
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
import { errorMessage, getISTDateInputValue } from "@/lib/utils";
import { toast } from "sonner";
import {
  CandlestickChart,
  Loader2,
  PlusCircle,
  RefreshCw,
  Rocket,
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
  const [quickTicker, setQuickTicker] = useState("");
  const [quickSignal, setQuickSignal] = useState("BUY");
  const [quickTimeframe, setQuickTimeframe] = useState<"4h" | "1d" | "2h">("4h");
  const [quickNotes, setQuickNotes] = useState("");
  const [launchingQuick, setLaunchingQuick] = useState(false);
  const [showAllPaperHorizons, setShowAllPaperHorizons] = useState(false);
  const [paperSort, setPaperSort] = useState<SortState<string> | null>(null);
  const [strategyStatsSort, setStrategyStatsSort] = useState<SortState<string> | null>(null);
  const setChartModal = onOpenChart;

  const p5 = stats?.horizon_5d ?? decisionSummary?.paper?.horizon_5d;
  const p15 = stats?.horizon_15d;
  const p30 = stats?.horizon_30d;

  const handleRefresh = async () => {
    setRefreshing(true);
    try {
      const r = (await refreshPaperTrades()) as RefreshPaperTradesResponse;
      toast.success(`Refreshed ${r.updated} trades`);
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
    const todayIst = getISTDateInputValue();
    const duplicate = trades.find(
      (tr) =>
        tr.ticker === ticker &&
        (tr.timeframe || "1d").toLowerCase() === quickTimeframe &&
        tr.entry_date === todayIst &&
        tr.status === "active",
    );
    if (
      duplicate &&
      !confirm(
        `You already have an active ${quickTimeframe.toUpperCase()} paper trade for ${ticker} opened today (${todayIst}). Open another one?`,
      )
    ) {
      return;
    }
    setLaunchingQuick(true);
    try {
      const res = (await openPaperTrade({
        ticker,
        source: "manual",
        strategy: `Manual Launch (${quickTimeframe.toUpperCase()} · ${quickSignal})`,
        signal: quickSignal,
        timeframe: quickTimeframe,
        notes: quickNotes.trim() || undefined,
      })) as { ok?: boolean; error?: string; entry_price?: number; timeframe?: string };
      if (res.ok === false) {
        toast.error(res.error || `Failed to open ${ticker}`);
      } else {
        const tfLabel = (res.timeframe || quickTimeframe).toUpperCase();
        toast.success(`Opened ${ticker} (${tfLabel} · ${quickSignal}) @ ₹${res.entry_price}`);
        setQuickTicker("");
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

  const handleDelete = async (id: number) => {
    if (!confirm("Delete this paper trade?")) return;
    await deletePaperTrade(id);
    toast.success("Deleted");
    await onReload();
    onReloadSummary();
  };

  const handleClose = async (id: number) => {
    try {
      const result = (await closePaperTrade(id)) as ClosePaperTradeResponse;
      if (result.ok) {
        const pnl = result.pnl_pct;
        toast.success(
          `Closed ${result.ticker} at ₹${result.close_price} — ${pnl >= 0 ? "+" : ""}${pnl}% P&L`
        );
      } else {
        toast.success("Trade closed");
      }
    } catch {
      toast.success("Trade closed");
    }
    await onReload();
    onReloadSummary();
  };

  return (
    <div className="space-y-4">
          {/* Quick Paper Trade Rocket Launcher */}
          <Card className="border-primary/25 bg-card/80">
            <CardContent className="p-4 space-y-3">
              <div className="flex items-center justify-between flex-wrap gap-2">
                <div>
                  <p className="text-sm font-semibold flex items-center gap-1.5">
                    <PlusCircle className="h-4 w-4 text-primary" />
                    Quick Paper Trade Launcher
                  </p>
                  <p className="text-xs text-muted-foreground">
                    Inspect 2H / 4H / 1D bars, pick your trade timeframe (4H or 1D), and track outcomes +5d, +10d, +15d &amp; +30d — or launch from{" "}
                    <Link href="/recommendations" className="text-primary hover:underline">Top Picks</Link>.
                  </p>
                </div>
                <Button onClick={handleRefresh} disabled={refreshing} variant="outline" size="sm" className="h-8 text-xs">
                  {refreshing ? <Loader2 className="h-3 w-3 animate-spin mr-1" /> : <RefreshCw className="h-3 w-3 mr-1" />}
                  Refresh Prices
                </Button>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-12 gap-2 items-end">
                <div className="sm:col-span-3">
                  <label className="text-[11px] text-muted-foreground block mb-1">Ticker</label>
                  <TickerSearch
                    value={quickTicker}
                    onChange={(v) => setQuickTicker(v.toUpperCase())}
                    placeholder="RELIANCE, TCS, HDFCBANK..."
                    className="h-9 text-xs"
                    disabled={launchingQuick}
                  />
                </div>
                <div className="sm:col-span-2">
                  <label className="text-[11px] text-muted-foreground block mb-1">Timeframe</label>
                  <div className="flex items-center gap-1">
                    {(["4h", "1d", "2h"] as const).map((tf) => (
                      <Button
                        key={tf}
                        type="button"
                        size="sm"
                        variant={quickTimeframe === tf ? "default" : "outline"}
                        className="h-9 flex-1 px-1.5 text-xs font-mono uppercase"
                        onClick={() => setQuickTimeframe(tf)}
                        disabled={launchingQuick}
                      >
                        {tf.toUpperCase()}
                      </Button>
                    ))}
                  </div>
                </div>
                <div className="sm:col-span-2">
                  <label className="text-[11px] text-muted-foreground block mb-1">Signal / Side</label>
                  <select
                    aria-label="Paper trade signal"
                    value={quickSignal}
                    onChange={(e) => setQuickSignal(e.target.value)}
                    disabled={launchingQuick}
                    className="h-9 w-full rounded-md border border-input bg-background px-2 text-xs"
                  >
                    <option value="STRONG BUY">STRONG BUY</option>
                    <option value="BUY">BUY (Long)</option>
                    <option value="SELL">SELL (Short)</option>
                    <option value="STRONG SELL">STRONG SELL</option>
                  </select>
                </div>
                <div className="sm:col-span-2">
                  <label className="text-[11px] text-muted-foreground block mb-1">Setup Note</label>
                  <Input
                    value={quickNotes}
                    onChange={(e) => setQuickNotes(e.target.value)}
                    placeholder="e.g. 4h breakout"
                    className="h-9 text-xs"
                    disabled={launchingQuick}
                  />
                </div>
                <div className="sm:col-span-3 flex gap-1.5">
                  <span
                    className="shrink-0"
                    title={
                      quickTicker.trim()
                        ? `View ${quickTimeframe.toUpperCase()} bars for ${quickTicker.trim().toUpperCase()} before placing trade`
                        : "Enter a ticker symbol first to inspect 2H / 4H / 1D bars"
                    }
                  >
                    <Button
                      type="button"
                      variant="outline"
                      disabled={!quickTicker.trim()}
                      className="h-9 px-2.5 text-xs gap-1"
                      aria-label={
                        quickTicker.trim()
                          ? `View ${quickTimeframe.toUpperCase()} bars for ${quickTicker.trim().toUpperCase()}`
                          : "View bars (enter a ticker symbol first)"
                      }
                      onClick={() =>
                        setChartModal({
                          symbol: quickTicker.trim().toUpperCase(),
                          interval: quickTimeframe,
                          subtitle: `Preview ${quickTimeframe.toUpperCase()} bars · ${quickSignal}`,
                        })
                      }
                    >
                      <CandlestickChart className="h-3.5 w-3.5" />
                      Bars
                    </Button>
                  </span>
                  <Button
                    type="button"
                    onClick={handleQuickLaunchPaper}
                    disabled={launchingQuick}
                    className="flex-1 h-9 text-xs gap-1"
                  >
                    {launchingQuick ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Rocket className="h-3.5 w-3.5" />}
                    Launch {quickTimeframe.toUpperCase()}
                  </Button>
                </div>
              </div>
            </CardContent>
          </Card>

          {/* Clean 4-Card Summary (with optional toggle for all 6 horizons) */}
          {stats && (
            <div className="space-y-2.5">
              <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
                <Card className="py-0">
                  <CardContent className="p-3.5">
                    <p className="text-xs text-muted-foreground">Virtual Trades</p>
                    <p className="text-2xl font-bold tabular-nums mt-0.5">{stats.total_trades}</p>
                    <p className="text-xs text-muted-foreground">{stats.active} active · {stats.expired} completed</p>
                  </CardContent>
                </Card>
                {(
                  [
                    ["5-Day Outcome", p5],
                    ["15-Day Outcome", p15],
                    ["30-Day Outcome", p30],
                  ] as const
                ).map(([lbl, h]) => (
                  <Card key={lbl} className={`py-0 ${(h?.count ?? 0) > 0 && (h?.win_rate ?? 0) >= 55 ? "border-emerald-500/40" : ""}`}>
                    <CardContent className="p-3.5">
                      <p className="text-xs text-muted-foreground">{lbl}</p>
                      <p className={`text-xl font-bold tabular-nums mt-0.5 ${(h?.count ?? 0) > 0 && (h?.win_rate ?? 0) >= 55 ? "text-emerald-500" : ""}`}>
                        {(h?.count ?? 0) > 0 ? `${h!.win_rate}% win` : "Pending"}
                      </p>
                      <p className="text-xs text-muted-foreground tabular-nums">
                        {(h?.count ?? 0) > 0
                          ? `Avg ${h!.avg_return >= 0 ? "+" : ""}${h!.avg_return}% (${h!.count} trades)`
                          : "Awaiting elapsed days"}
                      </p>
                    </CardContent>
                  </Card>
                ))}
              </div>
            </div>
          )}

          {/* Stats by Strategy */}
          {trades.length > 0 && (() => {
            const byStrategy: Record<string, PaperTrade[]> = {};
            trades.forEach((t) => {
              const key = t.strategy || sourceConfig[t.source]?.label || t.source || "manual";
              if (!byStrategy[key]) byStrategy[key] = [];
              byStrategy[key].push(t);
            });

            const statsPerStrategy = Object.entries(byStrategy).map(([strategy, list]) => {
              const with5d = list.filter((t): t is PaperTrade & { pnl_5d_pct: number } => t.pnl_5d_pct != null);
              if (with5d.length === 0) return { strategy, count: list.length, closed: 0, win_rate: null, avg: null };
              const wins = with5d.filter((t) => t.pnl_5d_pct > 0).length;
              const avg = with5d.reduce((s: number, t) => s + t.pnl_5d_pct, 0) / with5d.length;
              return {
                strategy,
                count: list.length,
                closed: with5d.length,
                win_rate: Math.round(wins / with5d.length * 100),
                avg: Math.round(avg * 100) / 100,
              };
            });

            const sortedStrategyStats = sortRows(statsPerStrategy, strategyStatsSort, (s, key) => {
              switch (key) {
                case "strategy": return s.strategy;
                case "count": return s.count;
                case "closed": return s.closed;
                case "win_rate": return s.win_rate;
                case "avg": return s.avg;
                default: return null;
              }
            });

            return statsPerStrategy.length > 1 ? (
              <Card>
                <CardHeader className="pb-2">
                  <CardTitle className="text-sm">Performance by Strategy (5-day horizon)</CardTitle>
                </CardHeader>
                <CardContent className="p-0">
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <SortableHead label="Strategy" sortKey="strategy" sort={strategyStatsSort} onSort={(k, d) => setStrategyStatsSort((p) => toggleSort(p, k, d))} />
                        <SortableHead label="Total" sortKey="count" sort={strategyStatsSort} onSort={(k, d) => setStrategyStatsSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                        <SortableHead label="Closed" sortKey="closed" sort={strategyStatsSort} onSort={(k, d) => setStrategyStatsSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                        <SortableHead label="Win Rate" sortKey="win_rate" sort={strategyStatsSort} onSort={(k, d) => setStrategyStatsSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                        <SortableHead label="Avg Return" sortKey="avg" sort={strategyStatsSort} onSort={(k, d) => setStrategyStatsSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {sortedStrategyStats.map((s) => (
                        <TableRow key={s.strategy}>
                          <TableCell className="font-medium">{s.strategy}</TableCell>
                          <TableCell className="text-right">{s.count}</TableCell>
                          <TableCell className="text-right">{s.closed || 0}</TableCell>
                          <TableCell className={`text-right font-semibold ${s.win_rate != null && s.win_rate >= 55 ? "text-green-600" : s.win_rate != null && s.win_rate < 45 ? "text-red-600" : ""}`}>
                            {s.win_rate != null ? `${s.win_rate}%` : "—"}
                          </TableCell>
                          <TableCell className={`text-right ${s.avg == null ? "" : s.avg >= 0 ? "text-green-600" : "text-red-600"}`}>
                            {s.avg != null ? `${s.avg >= 0 ? "+" : ""}${s.avg}%` : "—"}
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </CardContent>
              </Card>
            ) : null;
          })()}

          {/* Trades table */}
          {(() => {
            const sortedTrades = sortRows(trades, paperSort, (t, key) => {
              switch (key) {
                case "entry_date": return t.entry_datetime || t.entry_date;
                case "ticker": return t.ticker;
                case "timeframe": return (t.timeframe || "1d").toUpperCase();
                case "source": return t.source;
                case "signal": return SIGNAL_RANK[t.signal || ""] ?? t.signal;
                case "direction": return t.direction;
                case "entry_price": return t.entry_price;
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
            return (
              <Card>
                <CardHeader className="pb-2">
                  <div className="flex items-center justify-between gap-2 flex-wrap">
                    <CardTitle className="text-sm">Paper Trades ({trades.length})</CardTitle>
                    <div className="flex items-center gap-1.5">
                      {paperSort && (
                        <Button
                          type="button"
                          size="sm"
                          variant="ghost"
                          className="h-7 text-xs font-mono text-muted-foreground"
                          onClick={() => setPaperSort(null)}
                        >
                          Clear Sort
                        </Button>
                      )}
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        className="h-7 text-xs"
                        onClick={() => setShowAllPaperHorizons((v) => !v)}
                      >
                        {showAllPaperHorizons ? "Compact Columns (+5d/+15d/+30d)" : "Show All 6 Horizons (+1d..+30d)"}
                      </Button>
                    </div>
                  </div>
                </CardHeader>
                <CardContent className="p-0">
                  <div className="max-h-[500px] overflow-auto [&_[data-slot=table-container]]:overflow-visible">
                    <Table>
                      <TableHeader className="sticky top-0 z-10 bg-card shadow-[inset_0_-1px_0_hsl(var(--border))]">
                        <TableRow>
                          <TableHead className="w-6"></TableHead>
                          <SortableHead label="Date" sortKey="entry_date" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} defaultDir="desc" />
                          <SortableHead label="Stock & TF" sortKey="ticker" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} />
                          <SortableHead label="Signal" sortKey="signal" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} defaultDir="desc" />
                          <SortableHead label="Strategies Fired" sortKey="source" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} />
                          <SortableHead label="Entry" sortKey="entry_price" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                          {showAllPaperHorizons && (
                            <>
                              <SortableHead label="+1d" sortKey="pnl_1d_pct" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="+3d" sortKey="pnl_3d_pct" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                            </>
                          )}
                          <SortableHead label="+5d" sortKey="pnl_5d_pct" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                          {showAllPaperHorizons && (
                            <SortableHead label="+10d" sortKey="pnl_10d_pct" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                          )}
                          <SortableHead label="+15d" sortKey="pnl_15d_pct" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                          <SortableHead label="+30d" sortKey="pnl_30d_pct" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                          <SortableHead label="Status" sortKey="status" sort={paperSort} onSort={(k, d) => setPaperSort((p) => toggleSort(p, k, d))} />
                          <TableHead className="text-right">Actions</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {loading ? (
                          <TableRow><TableCell colSpan={showAllPaperHorizons ? 14 : 11} className="text-center py-6 text-muted-foreground">Loading...</TableCell></TableRow>
                        ) : sortedTrades.length === 0 ? (
                          <TableRow>
                            <TableCell colSpan={showAllPaperHorizons ? 14 : 11} className="text-center py-8 text-muted-foreground">
                              No paper trades yet. Launch a virtual trade above or click &quot;Paper&quot; on any stock in Live Signals.
                            </TableCell>
                          </TableRow>
                        ) : sortedTrades.map((t) => (
                          <PaperTradeRow
                            key={t.id}
                            t={t}
                            showAllHorizons={showAllPaperHorizons}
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
                        ))}
                      </TableBody>
                    </Table>
                  </div>
                </CardContent>
              </Card>
            );
          })()}

    </div>
  );
}
