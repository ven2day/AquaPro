"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import {
  compareObVsAtrBacktest,
  getRecommenderBacktestResult,
  openPaperTrade,
  runRecommenderBacktest,
} from "@/lib/api";
import {
  type BacktestDateSummary,
  type ObCompareResult,
  type RecommenderBacktestResult,
  type RecommenderBacktestRow,
  type RecommenderBacktestRun,
  type SortState,
  OUTCOME_RANK,
  PnLCell,
  SIGNAL_RANK,
  SortableHead,
  isoDaysAgo,
  isoToday,
  sortRows,
  toggleSort,
} from "@/components/simulation/simulation-shared";
import {
  CanonicalSignalBadge,
  StrategyTagPills,
  inferStrategyTags,
} from "@/components/signals/UnifiedSignalView";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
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
import { errorMessage, formatISTDateTime } from "@/lib/utils";
import { toast } from "sonner";
import {
  ArrowDown,
  ArrowUp,
  BarChart3,
  Calendar,
  CandlestickChart,
  Download,
  FlaskConical,
  Loader2,
  Play,
  Search,
  ShieldAlert,
  Sparkles,
  Target,
} from "lucide-react";

export interface BacktestPanelProps {
  activeUniverse: string;
  bt_history: RecommenderBacktestRun[];
  onReloadHistory: () => void;
  onBacktestLoaded: (runId: string) => void;
  onPaperTradeOpened: () => void;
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

function csvCell(v: unknown): string {
  const s = v == null ? "" : String(v);
  if (/[",\r\n]/.test(s)) return `"${s.replace(/"/g, '""')}"`;
  return s;
}

export function BacktestPanel({
  activeUniverse,
  bt_history,
  onReloadHistory,
  onBacktestLoaded,
  onPaperTradeOpened,
  onOpenChart,
}: BacktestPanelProps) {
  const bt_universe = activeUniverse;
  const setChartModal = onOpenChart;
  const [showCustomBtDates, setShowCustomBtDates] = useState(false);
  const [showAdvancedBtTables, setShowAdvancedBtTables] = useState(false);

  const [bt_timeframe, setBtTimeframe] = useState<"1d" | "2h" | "4h">("1d");
  const [bt_slMode, setBtSlMode] = useState<"atr" | "ob_anchored">("atr");
  const [bt_start, setBtStart] = useState(() => isoDaysAgo(365));
  const [bt_end, setBtEnd] = useState(() => isoToday());
  const [bt_interval, setBtInterval] = useState(5);
  const [bt_running, setBtRunning] = useState(false);
  const [bt_loadingRun, setBtLoadingRun] = useState(false);
  const [bt_result, setBtResult] = useState<RecommenderBacktestResult | null>(null);
  const [obCompareLoading, setObCompareLoading] = useState(false);
  const [obCompareResult, setObCompareResult] = useState<ObCompareResult | null>(null);
  const [bt_selectedDate, setBtSelectedDate] = useState<string>("ALL");
  const [bt_signalFilter, setBtSignalFilter] = useState<string>("ALL");
  const [bt_tickerSearch, setBtTickerSearch] = useState<string>("");
  const [bt_showAllRows, setBtShowAllRows] = useState(false);

  const [btSignalTypeSort, setBtSignalTypeSort] = useState<SortState<string> | null>(null);
  const [btTickerSort, setBtTickerSort] = useState<SortState<string> | null>(null);
  const [btStrategySort, setBtStrategySort] = useState<SortState<string> | null>(null);
  const [btDateSort, setBtDateSort] = useState<SortState<string> | null>(null);
  const [btRowsSort, setBtRowsSort] = useState<SortState<string> | null>(null);
  const [btHistorySort, setBtHistorySort] = useState<SortState<string> | null>(null);
  const autoLoadedRunRef = useRef<string | null>(null);
  const loadSeqRef = useRef(0);

  const loadPaperData = async () => {
    onPaperTradeOpened();
  };

  const applyRangePreset = (preset: "3M" | "6M" | "1Y" | "YTD") => {
    const today = isoToday();
    setBtEnd(today);
    if (preset === "3M") setBtStart(isoDaysAgo(90));
    else if (preset === "6M") setBtStart(isoDaysAgo(180));
    else if (preset === "1Y") setBtStart(isoDaysAgo(365));
    else setBtStart(`${today.slice(0, 4)}-01-01`);
  };

  const handleTimeframeChange = (tf: "1d" | "2h" | "4h") => {
    setBtTimeframe(tf);
    if (tf !== "1d") {
      if (bt_interval > 3) setBtInterval(1);
      if (bt_start < isoDaysAgo(200)) setBtStart(isoDaysAgo(90));
    } else if (bt_interval < 3) {
      setBtInterval(5);
    }
  };

  const handleRunBacktest = async () => {
    if (bt_start && bt_end && bt_end < bt_start) {
      toast.error("End date must be on or after start date");
      return;
    }
    setBtRunning(true);
    setBtResult(null);
    setObCompareResult(null);
    setBtSelectedDate("ALL");
    setBtSignalFilter("ALL");
    setBtTickerSearch("");
    setBtShowAllRows(false);
    const clampedInterval = Math.min(90, Math.max(1, Math.round(Number(bt_interval) || 1)));
    try {
      const result = (await runRecommenderBacktest({
        universe: bt_universe,
        start_date: bt_start || undefined,
        end_date: bt_end || undefined,
        interval_days: clampedInterval,
        interval: bt_timeframe,
        sl_mode: bt_slMode,
      })) as RecommenderBacktestResult;
      setBtResult(result);
      const wr15 = result.win_rate_15d ?? result.horizons?.["15d"]?.win_rate ?? 0;
      const wr30 = result.win_rate_30d ?? result.horizons?.["30d"]?.win_rate ?? 0;
      const t1Rate = result.target_stats?.t1_hit_rate;
      const slLabel = bt_slMode === "ob_anchored" ? "OB 0.5×ATR SL" : "ATR SL";
      toast.success(
        `Backtest (${(result.interval || bt_timeframe).toUpperCase()} · ${slLabel}) complete: ${result.total_signals} signals (+15d: ${wr15}%, +30d: ${wr30}%${t1Rate != null ? `, T1 hit: ${t1Rate}%` : ""})`
      );
      onReloadHistory();
      onBacktestLoaded(result.run_id);
    } catch (e) {
      toast.error(errorMessage(e, "Backtest failed"));
    } finally {
      setBtRunning(false);
    }
  };

  const handleCompareObVsAtr = async () => {
    if (bt_start && bt_end && bt_end < bt_start) {
      toast.error("End date must be on or after start date");
      return;
    }
    setObCompareLoading(true);
    setObCompareResult(null);
    const clampedInterval = Math.min(90, Math.max(1, Math.round(Number(bt_interval) || 1)));
    try {
      const cmp = (await compareObVsAtrBacktest({
        universe: bt_universe,
        start_date: bt_start || undefined,
        end_date: bt_end || undefined,
        interval_days: clampedInterval,
        interval: bt_timeframe,
      })) as ObCompareResult;
      setObCompareResult(cmp);
      if (cmp?.ob_anchored?.run_id) {
        const loaded = (await getRecommenderBacktestResult(cmp.ob_anchored.run_id)) as RecommenderBacktestResult;
        setBtResult(loaded);
        setBtSlMode("ob_anchored");
        onBacktestLoaded(cmp.ob_anchored.run_id);
      }
      toast.success(cmp?.delta?.verdict || "ATR vs OB-Anchored SL comparison complete");
      onReloadHistory();
    } catch (e) {
      toast.error(errorMessage(e, "ATR vs OB comparison failed"));
    } finally {
      setObCompareLoading(false);
    }
  };

  const handleLoadHistoricalRun = useCallback(async (runId: string) => {
    const seq = ++loadSeqRef.current;
    setBtLoadingRun(true);
    try {
      const data = (await getRecommenderBacktestResult(runId)) as RecommenderBacktestResult;
      if (seq !== loadSeqRef.current) return;
      setBtSelectedDate("ALL");
      setBtSignalFilter("ALL");
      setBtTickerSearch("");
      setBtShowAllRows(false);
      setBtResult(data);
      onBacktestLoaded(runId);
    } catch {
      if (seq === loadSeqRef.current) toast.error("Failed to load backtest");
    } finally {
      if (seq === loadSeqRef.current) setBtLoadingRun(false);
    }
  }, [onBacktestLoaded]);

  useEffect(() => {
    if (bt_result || autoLoadedRunRef.current || !bt_history.length) return;
    const latestId = bt_history[0]?.run_id;
    if (!latestId) return;
    autoLoadedRunRef.current = latestId;
    void handleLoadHistoricalRun(latestId);
  }, [bt_result, bt_history, handleLoadHistoricalRun]);

  const handleExportCsv = (rowsToExport: RecommenderBacktestRow[]) => {
    if (!rowsToExport.length) return;
    const headers = [
      "trade_date", "interval", "ticker", "signal", "score", "confidence",
      "entry_price", "stop_loss", "sl_source", "ob_bot", "ob_top", "ob_status",
      "ob_quality", "target_1", "target_2", "trade_outcome", "bars_to_outcome",
      "max_favorable_pct", "max_adverse_pct", "trough_pct", "trough_bar",
      "recovery_bar", "peak_pct", "peak_bar", "return_1d", "return_3d",
      "return_5d", "return_10d", "return_15d", "return_30d", "triggered_signals",
    ];
    const lines = [
      headers.join(","),
      ...rowsToExport.map((r) =>
        [
          r.trade_date, r.interval || bt_result?.interval || "1d", r.ticker, r.signal,
          r.score, r.confidence, r.entry_price, r.stop_loss ?? "", r.sl_source ?? "",
          r.ob_bot ?? "", r.ob_top ?? "", r.ob_status ?? "", r.ob_quality ?? "",
          r.target_1 ?? "", r.target_2 ?? "", r.trade_outcome ?? "", r.bars_to_outcome ?? "",
          r.max_favorable_pct ?? "", r.max_adverse_pct ?? "", r.trough_pct ?? "",
          r.trough_bar ?? "", r.recovery_bar ?? "", r.peak_pct ?? "", r.peak_bar ?? "",
          r.return_1d ?? "", r.return_3d ?? "", r.return_5d ?? "", r.return_10d ?? "",
          r.return_15d ?? "", r.return_30d ?? "",
          (r.triggered_signals || []).map((s) => s.type).join(" | "),
        ].map(csvCell).join(",")
      ),
    ];
    const blob = new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `aquapro-backtest-${bt_result?.run_id || "signals"}-${bt_selectedDate}.csv`;
    a.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  const handleExportByDateCsv = (dateRowsToExport: BacktestDateSummary[]) => {
    if (!dateRowsToExport.length) return;
    const headers = [
      "trade_date", "signals", "bullish", "bearish",
      "count_5d", "win_rate_5d", "avg_return_5d",
      "count_10d", "win_rate_10d", "avg_return_10d",
      "count_15d", "win_rate_15d", "avg_return_15d",
      "count_30d", "win_rate_30d", "avg_return_30d",
    ];
    const lines = [
      headers.join(","),
      ...dateRowsToExport.map((d) =>
        [
          d.trade_date, d.signals, d.bullish, d.bearish,
          d.count_5d, d.win_rate_5d ?? "", d.avg_return_5d ?? "",
          d.count_10d, d.win_rate_10d ?? "", d.avg_return_10d ?? "",
          d.count_15d, d.win_rate_15d ?? "", d.avg_return_15d ?? "",
          d.count_30d, d.win_rate_30d ?? "", d.avg_return_30d ?? "",
        ].map(csvCell).join(",")
      ),
    ];
    const blob = new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `aquapro-backtest-${bt_result?.run_id || "dates"}-by-date-${bt_selectedDate}.csv`;
    a.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  const btMemo = useMemo(() => {
    if (!bt_result) return null;
    const allRows = bt_result.rows || [];
    const availableDates = Array.from(new Set(allRows.map((r) => r.trade_date))).sort();
    const searchQ = bt_tickerSearch.trim().toUpperCase();
    const filteredRows = allRows.filter((r) => {
      if (bt_selectedDate !== "ALL" && r.trade_date !== bt_selectedDate) return false;
      if (bt_signalFilter !== "ALL" && r.signal !== bt_signalFilter) return false;
      if (searchQ && !r.ticker.toUpperCase().includes(searchQ)) return false;
      return true;
    });
    const hasActiveFilter = bt_selectedDate !== "ALL" || bt_signalFilter !== "ALL" || searchQ.length > 0;
    let filteredByDate: BacktestDateSummary[];
    if (bt_signalFilter === "ALL" && !searchQ && bt_result.by_date) {
      filteredByDate = bt_selectedDate === "ALL"
        ? bt_result.by_date
        : bt_result.by_date.filter((d) => d.trade_date === bt_selectedDate);
    } else {
      const grouped = new Map<string, RecommenderBacktestRow[]>();
      for (const r of filteredRows) {
        const list = grouped.get(r.trade_date);
        if (list) list.push(r);
        else grouped.set(r.trade_date, [r]);
      }
      const calcHorizon = (rowsForDate: RecommenderBacktestRow[], key: "return_5d" | "return_10d" | "return_15d" | "return_30d") => {
        const vals = rowsForDate.map((r) => r[key]).filter((v): v is number => v != null);
        if (vals.length === 0) return { count: 0, wins: 0, win_rate: null, avg_return: null };
        const wins = vals.filter((v) => v > 0).length;
        const avg = vals.reduce((s, v) => s + v, 0) / vals.length;
        return {
          count: vals.length,
          wins,
          win_rate: Math.round((wins / vals.length) * 1000) / 10,
          avg_return: Math.round(avg * 100) / 100,
        };
      };
      filteredByDate = Array.from(grouped.keys())
        .sort()
        .map((trade_date) => {
          const dRows = grouped.get(trade_date) || [];
          const h5 = calcHorizon(dRows, "return_5d");
          const h10 = calcHorizon(dRows, "return_10d");
          const h15 = calcHorizon(dRows, "return_15d");
          const h30 = calcHorizon(dRows, "return_30d");
          return {
            trade_date,
            signals: dRows.length,
            bullish: dRows.filter((r) => r.signal === "STRONG BUY" || r.signal === "BUY").length,
            bearish: dRows.filter((r) => r.signal === "STRONG SELL" || r.signal === "SELL").length,
            count_5d: h5.count,
            wins_5d: h5.wins,
            win_rate_5d: h5.win_rate,
            avg_return_5d: h5.avg_return,
            count_10d: h10.count,
            wins_10d: h10.wins,
            win_rate_10d: h10.win_rate,
            avg_return_10d: h10.avg_return,
            count_15d: h15.count,
            wins_15d: h15.wins,
            win_rate_15d: h15.win_rate,
            avg_return_15d: h15.avg_return,
            count_30d: h30.count,
            wins_30d: h30.wins,
            win_rate_30d: h30.win_rate,
            avg_return_30d: h30.avg_return,
          };
        });
    }
    const sortedByDate = sortRows(filteredByDate, btDateSort, (d, key) => {
      switch (key) {
        case "trade_date": return d.trade_date;
        case "signals": return d.signals;
        case "bull_bear": return d.bullish - d.bearish;
        case "wr_5d": return d.win_rate_5d;
        case "wr_10d": return d.win_rate_10d;
        case "wr_15d": return d.win_rate_15d;
        case "wr_30d": return d.win_rate_30d;
        default: return null;
      }
    });
    const sortedRows = sortRows(filteredRows, btRowsSort, (r, key) => {
      switch (key) {
        case "trade_date": return r.trade_date;
        case "ticker": return r.ticker;
        case "signal": return SIGNAL_RANK[r.signal] ?? r.signal;
        case "score": return r.score;
        case "entry_price": return r.entry_price;
        case "stop_loss": return r.stop_loss;
        case "target_1": return r.target_1;
        case "target_2": return r.target_2;
        case "outcome":
          return r.trade_outcome
            ? (OUTCOME_RANK[r.trade_outcome] ?? 0) * 10000 +
              (r.trade_outcome === "STOP_HIT" ? (r.bars_to_outcome ?? 0) : -(r.bars_to_outcome ?? 0))
            : null;
        case "dip_peak": return r.peak_pct ?? r.max_favorable_pct;
        case "return_1d": return r.return_1d;
        case "return_3d": return r.return_3d;
        case "return_5d": return r.return_5d;
        case "return_10d": return r.return_10d;
        case "return_15d": return r.return_15d;
        case "return_30d": return r.return_30d;
        default: return null;
      }
    });
    return { allRows, availableDates, hasActiveFilter, filteredByDate, sortedByDate, sortedRows };
  }, [bt_result, bt_selectedDate, bt_signalFilter, bt_tickerSearch, btDateSort, btRowsSort]);

  return (
    <div className="space-y-4">
          <Card>
            <CardContent className="p-4 space-y-3">
              <div className="flex items-center justify-between flex-wrap gap-3">
                <div>
                  <p className="text-sm font-semibold">Historical Unified Signal Backtest</p>
                  <p className="text-xs text-muted-foreground">
                    Replays the unified signal engine on your active list ({activeUniverse === "nifty100_plus_csv" ? "NIFTY 100 + My CSV" : activeUniverse.toUpperCase()}) and grades +1d to +30d returns &amp; Target/Stop-Loss hits (₹0 AI cost).
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <div className="inline-flex items-center gap-1 rounded-lg border border-border bg-muted/40 p-0.5">
                    {(["3M", "6M", "1Y", "YTD"] as const).map((preset) => (
                      <Button
                        key={preset}
                        type="button"
                        size="sm"
                        variant="ghost"
                        className="h-7 px-2.5 text-xs"
                        onClick={() => applyRangePreset(preset)}
                        disabled={bt_running}
                      >
                        {preset}
                      </Button>
                    ))}
                  </div>
                  <div className="inline-flex items-center gap-1 rounded-lg border border-border bg-muted/40 p-0.5">
                    {(["1d", "4h", "2h"] as const).map((tf) => (
                      <Button
                        key={tf}
                        type="button"
                        size="sm"
                        variant={bt_timeframe === tf ? "default" : "ghost"}
                        className="h-7 px-2.5 text-xs font-mono uppercase"
                        onClick={() => handleTimeframeChange(tf)}
                        disabled={bt_running}
                      >
                        {tf.toUpperCase()}
                      </Button>
                    ))}
                  </div>
                  <div className="inline-flex items-center gap-1 rounded-lg border border-border bg-muted/40 p-0.5" title="Stop-loss calibration method">
                    <Button
                      type="button"
                      size="sm"
                      variant={bt_slMode === "atr" ? "default" : "ghost"}
                      className="h-7 px-2 text-xs font-mono"
                      onClick={() => setBtSlMode("atr")}
                      disabled={bt_running || obCompareLoading}
                    >
                      SL: ATR
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant={bt_slMode === "ob_anchored" ? "default" : "ghost"}
                      className="h-7 px-2 text-xs font-mono"
                      onClick={() => setBtSlMode("ob_anchored")}
                      disabled={bt_running || obCompareLoading}
                    >
                      SL: OB 0.5×ATR
                    </Button>
                  </div>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    className="h-8 text-xs"
                    onClick={() => setShowCustomBtDates((v) => !v)}
                  >
                    {showCustomBtDates ? "Hide Dates" : `${bt_start} → ${bt_end}`}
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    className="h-8 text-xs font-mono"
                    onClick={handleCompareObVsAtr}
                    disabled={bt_running || obCompareLoading}
                    title="Run paired A/B backtest comparing Current ATR SL vs OB Far-Edge 0.5×ATR SL"
                  >
                    {obCompareLoading ? (
                      <><Loader2 className="h-3.5 w-3.5 animate-spin mr-1.5" />Comparing...</>
                    ) : (
                      <>Compare ATR vs OB SL</>
                    )}
                  </Button>
                  <Button onClick={handleRunBacktest} disabled={bt_running || obCompareLoading} size="sm" className="h-8">
                    {bt_running ? (
                      <><Loader2 className="h-3.5 w-3.5 animate-spin mr-1.5" />Running...</>
                    ) : (
                      <><Play className="h-3.5 w-3.5 mr-1.5" />Run Backtest (₹0)</>
                    )}
                  </Button>
                  <Link
                    href="/predictor?tab=accuracy_scan"
                    className={buttonVariants({ variant: "outline", size: "sm", className: "h-8 text-xs gap-1.5 border-primary/40" })}
                  >
                    <Target className="h-3.5 w-3.5 text-primary" />
                    5-Model &amp; ZigZag Backtest
                  </Link>
                </div>
              </div>

              {showCustomBtDates && (
                <div className="flex gap-3 items-end flex-wrap pt-2 border-t border-border">
                  <div>
                    <label className="text-xs text-muted-foreground mb-1 block">Start Date</label>
                    <Input
                      type="date"
                      value={bt_start}
                      onChange={(e) => setBtStart(e.target.value)}
                      className="w-36 h-8 text-xs"
                      disabled={bt_running}
                    />
                  </div>
                  <div>
                    <label className="text-xs text-muted-foreground mb-1 block">End Date</label>
                    <Input
                      type="date"
                      value={bt_end}
                      onChange={(e) => setBtEnd(e.target.value)}
                      className="w-36 h-8 text-xs"
                      disabled={bt_running}
                    />
                  </div>
                  <div>
                    <label className="text-xs text-muted-foreground mb-1 block">
                      {bt_timeframe === "1d" ? "Sample Every N Days" : "Sample Every N Bars"}
                    </label>
                    <div className="flex items-center gap-1">
                      <Input
                        type="number"
                        min={1}
                        max={90}
                        value={bt_interval}
                        onChange={(e) => setBtInterval(Math.min(90, Math.max(1, Number(e.target.value) || 1)))}
                        className="w-16 h-8 text-xs"
                        disabled={bt_running}
                      />
                      {(bt_timeframe === "1d" ? [1, 5, 15, 30] : [1, 2, 3, 5]).map((iv) => (
                        <Button
                          key={iv}
                          type="button"
                          size="sm"
                          variant={bt_interval === iv ? "default" : "outline"}
                          className="h-8 px-2 text-xs"
                          onClick={() => setBtInterval(iv)}
                          disabled={bt_running}
                        >
                          {iv}{bt_timeframe === "1d" ? "d" : "b"}
                        </Button>
                      ))}
                    </div>
                  </div>
                </div>
              )}
            </CardContent>
          </Card>

          {obCompareResult && (
            <Card className="border-sky-500/40 bg-sky-500/[0.03]">
              <CardContent className="p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <p className="text-sm font-semibold">
                      ATR SL vs OB Far-Edge 0.5×ATR SL — Paired A/B Proof ({obCompareResult.interval.toUpperCase()})
                    </p>
                    <p className="text-xs text-muted-foreground">{obCompareResult.delta.verdict}</p>
                  </div>
                  <div className="flex items-center gap-1.5">
                    <Button
                      type="button"
                      size="sm"
                      variant={bt_result?.run_id === obCompareResult.atr.run_id ? "default" : "outline"}
                      className="h-7 px-2.5 text-xs font-mono"
                      onClick={() => void handleLoadHistoricalRun(obCompareResult.atr.run_id)}
                    >
                      Inspect ATR Run
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant={bt_result?.run_id === obCompareResult.ob_anchored.run_id ? "default" : "outline"}
                      className="h-7 px-2.5 text-xs font-mono"
                      onClick={() => void handleLoadHistoricalRun(obCompareResult.ob_anchored.run_id)}
                    >
                      Inspect OB Run
                    </Button>
                  </div>
                </div>

                <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5 text-xs">
                  <div className="rounded-lg border border-border bg-background p-3 space-y-1">
                    <div className="font-semibold text-muted-foreground uppercase text-[11px]">Current ATR SL</div>
                    <div className="font-mono tabular-nums space-y-0.5">
                      <div>Stop Hit Rate: <strong>{obCompareResult.atr.target_stats?.stop_hit_rate ?? 0}%</strong></div>
                      <div>T1 Hit (1.5R): <strong>{obCompareResult.atr.target_stats?.t1_hit_rate ?? 0}%</strong></div>
                      <div>Stopped → Rec +30d: <strong>{obCompareResult.atr.stop_recovery?.recovered_30d_pct ?? 0}%</strong></div>
                      <div>Avg +15d / +30d: <strong>{obCompareResult.atr.avg_return_15d ?? 0}% / {obCompareResult.atr.avg_return_30d ?? 0}%</strong></div>
                    </div>
                  </div>
                  <div className="rounded-lg border border-emerald-500/35 bg-emerald-500/[0.04] p-3 space-y-1">
                    <div className="font-semibold text-emerald-700 dark:text-emerald-300 uppercase text-[11px]">
                      OB Far-Edge 0.5×ATR SL ({obCompareResult.delta.ob_used_count} OB setups)
                    </div>
                    <div className="font-mono tabular-nums space-y-0.5">
                      <div>Stop Hit Rate: <strong>{obCompareResult.ob_anchored.target_stats?.stop_hit_rate ?? 0}%</strong></div>
                      <div>T1 Hit (1.5R): <strong>{obCompareResult.ob_anchored.target_stats?.t1_hit_rate ?? 0}%</strong></div>
                      <div>Stopped → Rec +30d: <strong>{obCompareResult.ob_anchored.stop_recovery?.recovered_30d_pct ?? 0}%</strong></div>
                      <div>Avg +15d / +30d: <strong>{obCompareResult.ob_anchored.avg_return_15d ?? 0}% / {obCompareResult.ob_anchored.avg_return_30d ?? 0}%</strong></div>
                    </div>
                  </div>
                  <div className="rounded-lg border border-sky-500/35 bg-sky-500/[0.04] p-3 space-y-1">
                    <div className="font-semibold text-sky-700 dark:text-sky-300 uppercase text-[11px]">Delta (OB − ATR)</div>
                    <div className="font-mono tabular-nums space-y-0.5">
                      <div>
                        Stop Hit Δ:{" "}
                        <strong className={obCompareResult.delta.stop_hit_rate_diff <= 0 ? "text-emerald-500" : "text-rose-500"}>
                          {obCompareResult.delta.stop_hit_rate_diff > 0 ? "+" : ""}{obCompareResult.delta.stop_hit_rate_diff}%
                        </strong>
                      </div>
                      <div>
                        T1 Hit Δ:{" "}
                        <strong className={obCompareResult.delta.t1_hit_rate_diff >= 0 ? "text-emerald-500" : "text-rose-500"}>
                          {obCompareResult.delta.t1_hit_rate_diff > 0 ? "+" : ""}{obCompareResult.delta.t1_hit_rate_diff}%
                        </strong>
                      </div>
                      <div>
                        Rec +30d Δ:{" "}
                        <strong>
                          {obCompareResult.delta.recovered_30d_pct_diff > 0 ? "+" : ""}{obCompareResult.delta.recovered_30d_pct_diff}%
                        </strong>
                      </div>
                      <div>
                        In-Zone OB +15d Win:{" "}
                        <strong>
                          {obCompareResult.ob_anchored.ob_stats?.in_zone_win_15d != null
                            ? `${obCompareResult.ob_anchored.ob_stats.in_zone_win_15d}%`
                            : "—"}
                        </strong>
                      </div>
                    </div>
                  </div>
                </div>
              </CardContent>
            </Card>
          )}

          {bt_loadingRun && (
            <div className="rounded-lg border border-border bg-card px-4 py-3 text-xs text-muted-foreground flex items-center gap-2">
              <Loader2 className="h-4 w-4 animate-spin" />
              Loading historical backtest run...
            </div>
          )}

          {/* Result */}
          {bt_result && btMemo && (() => {
            const isIntradayRun = bt_result.interval === "2h" || bt_result.interval === "4h";
            const barUnit = isIntradayRun ? "b" : "d";
            const tfBadge = (bt_result.interval || "1d").toUpperCase();
            const { allRows, availableDates, hasActiveFilter, filteredByDate, sortedByDate, sortedRows } = btMemo;
            const visibleRows = bt_showAllRows ? sortedRows : sortedRows.slice(0, 200);
            const horizonKeys = ["1d", "3d", "5d", "10d", "15d", "30d"] as const;
            const tStats = bt_result.target_stats;
            const sr = bt_result.stop_recovery;

            return (
              <>
                {/* Run meta strip */}
                <div className="flex items-center justify-between flex-wrap gap-2 text-xs text-muted-foreground px-1">
                  <div className="flex items-center gap-3 flex-wrap">
                    <span>
                      Run <span className="font-mono text-foreground">{bt_result.run_id}</span>
                    </span>
                    <Badge variant="outline" className="font-mono text-[10px] px-1.5 py-0">
                      {tfBadge}
                    </Badge>
                    <Badge
                      variant="outline"
                      className={`font-mono text-[10px] px-1.5 py-0 ${
                        bt_result.sl_mode === "ob_anchored"
                          ? "border-sky-500/40 bg-sky-500/10 text-sky-600 dark:text-sky-300"
                          : ""
                      }`}
                    >
                      SL: {bt_result.sl_mode === "ob_anchored" ? "OB 0.5×ATR" : "ATR"}
                    </Badge>
                    {bt_result.ob_stats && bt_result.ob_stats.ob_matched > 0 && (
                      <Badge variant="outline" className="font-mono text-[10px] px-1.5 py-0 border-emerald-500/35 text-emerald-600 dark:text-emerald-300">
                        OB Matched {bt_result.ob_stats.ob_matched} · In-Zone {bt_result.ob_stats.in_zone_count}
                        {bt_result.ob_stats.in_zone_win_15d != null ? ` (+15d ${bt_result.ob_stats.in_zone_win_15d}%)` : ""}
                      </Badge>
                    )}
                    {bt_result.start_date && bt_result.end_date && (
                      <span>
                        Window: <strong className="text-foreground">{bt_result.start_date}</strong> to{" "}
                        <strong className="text-foreground">{bt_result.end_date}</strong>
                      </span>
                    )}
                    <span>
                      <strong className="text-foreground">{bt_result.dates_tested ?? availableDates.length}</strong>{" "}
                      {isIntradayRun ? "bars" : "signal dates"} ·{" "}
                      <strong className="text-foreground">{bt_result.total_signals}</strong> non-HOLD signals
                    </span>
                  </div>
                </div>

                {/* Target / Stop-Loss Hit Summary */}
                {tStats && tStats.total_with_plan > 0 && (
                  <div className="grid grid-cols-2 lg:grid-cols-4 gap-2.5">
                    <Card className={tStats.t1_hit_rate >= 50 ? "border-emerald-500/40" : ""}>
                      <CardContent className="p-3">
                        <p className="text-[11px] font-medium text-muted-foreground uppercase">T1 Hit (1.5R)</p>
                        <p className={`text-xl font-bold mt-0.5 ${tStats.t1_hit_rate >= 50 ? "text-emerald-500" : ""}`}>
                          {tStats.t1_hit_rate}%
                        </p>
                        <p className="text-[10px] text-muted-foreground mt-0.5">
                          {tStats.t1_hits} of {tStats.total_with_plan} plans reached T1 before SL
                        </p>
                      </CardContent>
                    </Card>
                    <Card className={tStats.t2_hit_rate >= 30 ? "border-emerald-500/40" : ""}>
                      <CardContent className="p-3">
                        <p className="text-[11px] font-medium text-muted-foreground uppercase">T2 Hit (2.5R)</p>
                        <p className={`text-xl font-bold mt-0.5 ${tStats.t2_hit_rate >= 30 ? "text-emerald-500" : ""}`}>
                          {tStats.t2_hit_rate}%
                        </p>
                        <p className="text-[10px] text-muted-foreground mt-0.5">
                          {tStats.t2_hits} full T2 runner hits
                        </p>
                      </CardContent>
                    </Card>
                    <Card className={tStats.stop_hit_rate > 50 ? "border-rose-500/40" : ""}>
                      <CardContent className="p-3">
                        <p className="text-[11px] font-medium text-muted-foreground uppercase">Stop Hit</p>
                        <p className={`text-xl font-bold mt-0.5 ${tStats.stop_hit_rate > 50 ? "text-rose-500" : "text-amber-500"}`}>
                          {tStats.stop_hit_rate}%
                        </p>
                        <p className="text-[10px] text-muted-foreground mt-0.5">
                          {tStats.stop_hits} stopped · {tStats.expired} expired
                        </p>
                      </CardContent>
                    </Card>
                    <Card>
                      <CardContent className="p-3">
                        <p className="text-[11px] font-medium text-muted-foreground uppercase">Avg MFE / MAE</p>
                        <p className="text-lg font-bold mt-0.5 font-mono tabular-nums">
                          <span className="text-emerald-500">
                            {tStats.avg_mfe_pct != null ? `+${tStats.avg_mfe_pct}%` : "—"}
                          </span>
                          <span className="text-muted-foreground mx-1">/</span>
                          <span className="text-rose-500">
                            {tStats.avg_mae_pct != null ? `${tStats.avg_mae_pct}%` : "—"}
                          </span>
                        </p>
                        <p className="text-[10px] text-muted-foreground mt-0.5">
                          {tStats.avg_bars_to_outcome != null
                            ? `Avg ${tStats.avg_bars_to_outcome}${barUnit} to outcome`
                            : "Peak favorable vs adverse"}
                        </p>
                      </CardContent>
                    </Card>
                  </div>
                )}

                {/* False-Stop Recovery & Swing Insight */}
                {sr && sr.stopped_total > 0 && (
                  <Card className="border-amber-500/30 bg-amber-500/[0.04]">
                    <CardContent className="p-3.5 space-y-2.5">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <ShieldAlert className="h-4 w-4 text-amber-500 shrink-0" />
                          <span className="text-xs sm:text-sm font-semibold">
                            Stop-Out Recovery &amp; Swing Shakeout Insight
                          </span>
                        </div>
                        {sr.recommended_sl_pct != null && (
                          <Badge variant="outline" className="text-[11px] font-mono border-amber-500/40 text-amber-400">
                            Tight SL ~{sr.avg_tight_sl_pct ?? "—"}% → Recommended Buffer: {sr.recommended_sl_pct}%
                          </Badge>
                        )}
                      </div>
                      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs">
                        <div className="rounded-md border border-border/60 bg-background/70 p-2">
                          <p className="text-[10px] uppercase text-muted-foreground">Recovered +10d</p>
                          <p className="text-sm font-bold text-emerald-500 font-mono">
                            {sr.recovered_10d_pct}%{" "}
                            <span className="text-[10px] font-normal text-muted-foreground">
                              ({sr.recovered_10d}/{sr.recovered_10d_matured ?? sr.stopped_total})
                            </span>
                          </p>
                        </div>
                        <div className="rounded-md border border-border/60 bg-background/70 p-2">
                          <p className="text-[10px] uppercase text-muted-foreground">Recovered +15d</p>
                          <p className="text-sm font-bold text-emerald-500 font-mono">
                            {sr.recovered_15d_pct}%{" "}
                            <span className="text-[10px] font-normal text-muted-foreground">
                              ({sr.recovered_15d}/{sr.recovered_15d_matured ?? sr.stopped_total})
                            </span>
                          </p>
                        </div>
                        <div className="rounded-md border border-border/60 bg-background/70 p-2">
                          <p className="text-[10px] uppercase text-muted-foreground">Recovered +30d</p>
                          <p className="text-sm font-bold text-emerald-500 font-mono">
                            {sr.recovered_30d_pct}%{" "}
                            <span className="text-[10px] font-normal text-muted-foreground">
                              ({sr.recovered_30d}/{sr.recovered_30d_matured ?? sr.stopped_total})
                            </span>
                          </p>
                        </div>
                        <div className="rounded-md border border-border/60 bg-background/70 p-2">
                          <p className="text-[10px] uppercase text-muted-foreground">Stopped Avg +30d / ≥+5%</p>
                          <p className="text-sm font-bold font-mono">
                            <span className={(sr.avg_stopped_30d ?? 0) >= 0 ? "text-emerald-500" : "text-rose-500"}>
                              {sr.avg_stopped_30d != null ? `${sr.avg_stopped_30d >= 0 ? "+" : ""}${sr.avg_stopped_30d}%` : "—"}
                            </span>
                            <span className="text-[10px] font-normal text-muted-foreground ml-1.5">
                              · {sr.strong_recovered_30d} ≥+5%
                            </span>
                          </p>
                        </div>
                      </div>
                    </CardContent>
                  </Card>
                )}

                {/* Multi-horizon scorecard (+1d to +30d trading days) */}
                <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2.5">
                  {horizonKeys.map((hk) => {
                    const h = bt_result.horizons?.[hk] ?? (
                      hk === "5d"
                        ? {
                            count: bt_result.wins_5d + bt_result.losses_5d,
                            wins: bt_result.wins_5d,
                            losses: bt_result.losses_5d,
                            win_rate: bt_result.win_rate_5d,
                            avg_return: bt_result.avg_return_5d,
                            median_return: 0,
                            best: 0,
                            worst: 0,
                          }
                        : undefined
                    );
                    const isFocus = hk === "15d" || hk === "30d";
                    const hasData = (h?.count ?? 0) > 0;
                    const winRate = h?.win_rate ?? 0;
                    const avgRet = h?.avg_return ?? 0;
                    return (
                      <Card
                        key={hk}
                        className={
                          isFocus && hasData
                            ? winRate >= 55
                              ? "border-green-500/40"
                              : "border-primary/40"
                            : hasData && winRate >= 55
                            ? "border-green-200/70"
                            : ""
                        }
                      >
                        <CardContent className="p-3 text-center">
                          <p className="text-[11px] font-medium text-muted-foreground uppercase">
                            +{hk} {isFocus ? "Horizon" : ""}
                          </p>
                          <p
                            className={`text-xl font-bold mt-0.5 ${
                              !hasData
                                ? "text-muted-foreground"
                                : winRate >= 55
                                ? "text-green-600 dark:text-green-400"
                                : winRate < 45
                                ? "text-red-600 dark:text-red-400"
                                : ""
                            }`}
                          >
                            {hasData ? `${winRate}%` : "—"}
                          </p>
                          <p className={`text-xs font-medium ${!hasData ? "text-muted-foreground" : avgRet >= 0 ? "text-green-600 dark:text-green-400" : "text-red-600 dark:text-red-400"}`}>
                            {hasData ? `avg ${avgRet >= 0 ? "+" : ""}${avgRet}%` : "pending"}
                          </p>
                          <p className="text-[10px] text-muted-foreground mt-0.5">
                            {hasData ? `${h!.wins}W / ${h!.losses}L` : "0 matured"}
                          </p>
                        </CardContent>
                      </Card>
                    );
                  })}
                </div>

                {/* Multi-Horizon Visual Edge Curve */}
                <Card>
                  <CardHeader className="pb-2">
                    <div className="flex items-center justify-between flex-wrap gap-2">
                      <CardTitle className="text-sm flex items-center gap-2">
                        <BarChart3 className="h-4 w-4 text-primary" />
                        Holding Horizon Edge Curve (+1d to +30d trading days)
                      </CardTitle>
                      <span className="text-[11px] font-mono text-muted-foreground">
                        Target ≥55% win &amp; positive avg return
                      </span>
                    </div>
                  </CardHeader>
                  <CardContent className="p-4 pt-2 space-y-2.5">
                    {horizonKeys.map((hk) => {
                      const h = bt_result.horizons?.[hk];
                      const hasData = (h?.count ?? 0) > 0;
                      const wr = h?.win_rate ?? 0;
                      const avgRet = h?.avg_return ?? 0;
                      const barColor = !hasData
                        ? "bg-muted-foreground/20"
                        : wr >= 55 && avgRet > 0
                        ? "bg-emerald-500"
                        : wr >= 50
                        ? "bg-amber-500"
                        : "bg-rose-500";
                      return (
                        <div key={hk} className="grid grid-cols-12 items-center gap-2 text-xs">
                          <div className="col-span-2 sm:col-span-1 font-mono font-semibold text-foreground">
                            +{hk}
                          </div>
                          <div className="col-span-6 sm:col-span-8">
                            <div className="relative h-2.5 w-full rounded-full bg-muted overflow-hidden">
                              <div
                                className="absolute top-0 bottom-0 w-px bg-foreground/30 z-10"
                                style={{ left: "55%" }}
                                title="55% target threshold"
                              />
                              <div
                                className={`h-full rounded-full transition-all ${barColor}`}
                                style={{ width: `${hasData ? Math.max(3, Math.min(100, wr)) : 0}%` }}
                              />
                            </div>
                          </div>
                          <div className="col-span-4 sm:col-span-3 text-right font-mono tabular-nums">
                            {hasData ? (
                              <>
                                <span className={wr >= 55 ? "text-emerald-500 font-semibold" : wr < 45 ? "text-rose-500 font-semibold" : ""}>
                                  {wr}%
                                </span>
                                <span className={`ml-2 ${avgRet >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
                                  {avgRet >= 0 ? "+" : ""}{avgRet}%
                                </span>
                              </>
                            ) : (
                              <span className="text-muted-foreground">pending</span>
                            )}
                          </div>
                        </div>
                      );
                    })}
                  </CardContent>
                </Card>

                {/* Per-signal breakdown across 5 / 10 / 15 / 30 */}
                {bt_result.by_signal && Object.keys(bt_result.by_signal).length > 0 && (() => {
                  const signalEntries = sortRows(
                    Object.entries(bt_result.by_signal),
                    btSignalTypeSort,
                    ([sig, s], key) => {
                      switch (key) {
                        case "signal": return SIGNAL_RANK[sig] ?? sig;
                        case "count": return s.count;
                        case "5d": return s.horizons?.["5d"]?.win_rate ?? s.win_rate;
                        case "10d": return s.horizons?.["10d"]?.win_rate;
                        case "15d": return s.horizons?.["15d"]?.win_rate;
                        case "30d": return s.horizons?.["30d"]?.win_rate;
                        default: return null;
                      }
                    }
                  );
                  return (
                    <Card>
                      <CardHeader className="pb-2">
                        <CardTitle className="text-sm">
                          By Signal Type (+5d / +10d / +15d / +30d)
                        </CardTitle>
                      </CardHeader>
                      <CardContent className="p-0">
                        <Table>
                          <TableHeader>
                            <TableRow>
                              <SortableHead label="Signal" sortKey="signal" sort={btSignalTypeSort} onSort={(k, d) => setBtSignalTypeSort((p) => toggleSort(p, k, d))} defaultDir="desc" />
                              <SortableHead label="Signals" sortKey="count" sort={btSignalTypeSort} onSort={(k, d) => setBtSignalTypeSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="+5d Win / Avg" sortKey="5d" sort={btSignalTypeSort} onSort={(k, d) => setBtSignalTypeSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="+10d Win / Avg" sortKey="10d" sort={btSignalTypeSort} onSort={(k, d) => setBtSignalTypeSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="+15d Win / Avg" sortKey="15d" sort={btSignalTypeSort} onSort={(k, d) => setBtSignalTypeSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="+30d Win / Avg" sortKey="30d" sort={btSignalTypeSort} onSort={(k, d) => setBtSignalTypeSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                            </TableRow>
                          </TableHeader>
                          <TableBody>
                            {signalEntries.map(([sig, s]) => (
                              <TableRow key={sig}>
                                <TableCell>
                                  <CanonicalSignalBadge direction={sig} size="xs" />
                                </TableCell>
                                <TableCell className="text-right">{s.count}</TableCell>
                                {(["5d", "10d", "15d", "30d"] as const).map((hk) => {
                                  const h = s.horizons?.[hk] ?? (hk === "5d" ? { count: s.count, win_rate: s.win_rate, avg_return: s.avg_return } : undefined);
                                  if (!h || h.count === 0) {
                                    return <TableCell key={hk} className="text-right text-xs text-muted-foreground">—</TableCell>;
                                  }
                                  return (
                                    <TableCell key={hk} className="text-right text-xs">
                                      <span className={`font-semibold ${h.win_rate >= 55 ? "text-green-600 dark:text-green-400" : h.win_rate < 45 ? "text-red-600 dark:text-red-400" : ""}`}>
                                        {h.win_rate}%
                                      </span>
                                      <span className={`ml-1.5 ${h.avg_return >= 0 ? "text-green-600 dark:text-green-400" : "text-red-600 dark:text-red-400"}`}>
                                        ({h.avg_return >= 0 ? "+" : ""}{h.avg_return}%)
                                      </span>
                                    </TableCell>
                                  );
                                })}
                              </TableRow>
                            ))}
                          </TableBody>
                        </Table>
                      </CardContent>
                    </Card>
                  );
                })()}

                {/* By Strategy Family ("Why It Behaved") */}
                {bt_result.by_strategy && bt_result.by_strategy.length > 0 && (() => {
                  const sortedStrats = sortRows(bt_result.by_strategy, btStrategySort, (s, key) => {
                    switch (key) {
                      case "strategy": return s.strategy;
                      case "signals": return s.signals;
                      case "stop_rec": return s.stop_recovery_rate;
                        case "wr_5d": return s.win_rate_5d;
                        case "wr_10d": return s.win_rate_10d;
                        case "wr_15d": return s.win_rate_15d;
                        case "wr_30d": return s.win_rate_30d;
                      default: return null;
                    }
                  });
                  return (
                    <Card>
                      <CardHeader className="pb-2">
                        <div className="flex items-center justify-between flex-wrap gap-2">
                          <CardTitle className="text-sm flex items-center gap-2">
                            <Sparkles className="h-4 w-4 text-primary" />
                            By Strategy Driver — Why Trades Behaved (+5d / +10d / +15d / +30d)
                          </CardTitle>
                          {btStrategySort && (
                            <Button
                              type="button"
                              size="sm"
                              variant="ghost"
                              className="h-6 px-2 text-[11px] font-mono text-muted-foreground"
                              onClick={() => setBtStrategySort(null)}
                            >
                              Clear Sort
                            </Button>
                          )}
                        </div>
                      </CardHeader>
                      <CardContent className="p-0">
                      <div className="max-h-[300px] overflow-auto [&_[data-slot=table-container]]:overflow-visible">
                        <Table className="min-w-[680px]">
                            <TableHeader className="sticky top-0 z-10 bg-card shadow-[inset_0_-1px_0_hsl(var(--border))]">
                              <TableRow>
                                <SortableHead label="Strategy Driver" sortKey="strategy" sort={btStrategySort} onSort={(k, d) => setBtStrategySort((p) => toggleSort(p, k, d))} />
                                <SortableHead label="Signals" sortKey="signals" sort={btStrategySort} onSort={(k, d) => setBtStrategySort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                                <SortableHead label="Stop → Rec %" sortKey="stop_rec" sort={btStrategySort} onSort={(k, d) => setBtStrategySort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                                <SortableHead label="+5d Win / Avg" sortKey="wr_5d" sort={btStrategySort} onSort={(k, d) => setBtStrategySort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                                <SortableHead label="+10d Win / Avg" sortKey="wr_10d" sort={btStrategySort} onSort={(k, d) => setBtStrategySort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                                <SortableHead label="+15d Win / Avg" sortKey="wr_15d" sort={btStrategySort} onSort={(k, d) => setBtStrategySort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                                <SortableHead label="+30d Win / Avg" sortKey="wr_30d" sort={btStrategySort} onSort={(k, d) => setBtStrategySort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              </TableRow>
                            </TableHeader>
                            <TableBody>
                              {sortedStrats.map((s) => (
                                <TableRow key={s.strategy}>
                                  <TableCell className="font-medium text-xs">
                                    <div>{s.strategy}</div>
                                    <div className="text-[10px] text-muted-foreground font-mono">
                                      Dip {s.avg_dip_pct != null ? `${s.avg_dip_pct}%` : "—"} → Peak {s.avg_peak_pct != null ? `+${s.avg_peak_pct}%` : "—"}
                                    </div>
                                  </TableCell>
                                  <TableCell className="text-right text-xs">{s.signals}</TableCell>
                                  <TableCell className="text-right text-xs font-mono">
                                    {s.stop_hits > 0 ? (
                                      <span className={s.stop_recovery_rate >= 50 ? "text-emerald-500 font-semibold" : "text-amber-500"}>
                                        {s.stop_recovery_rate}% ({s.recovered_after_stop}/{s.stop_hits})
                                      </span>
                                    ) : (
                                      <span className="text-muted-foreground">—</span>
                                    )}
                                  </TableCell>
                                  {(
                                    [
                                      [s.win_rate_5d, s.avg_return_5d],
                                      [s.win_rate_10d, s.avg_return_10d],
                                      [s.win_rate_15d, s.avg_return_15d],
                                      [s.win_rate_30d, s.avg_return_30d],
                                    ] as Array<[number | null, number | null]>
                                  ).map(([wr, avg], idx) => (
                                    <TableCell key={idx} className="text-right text-xs">
                                      {wr == null || avg == null ? (
                                        <span className="text-muted-foreground">—</span>
                                      ) : (
                                        <>
                                          <span className={`font-semibold ${wr >= 55 ? "text-green-600 dark:text-green-400" : wr < 45 ? "text-red-600 dark:text-red-400" : ""}`}>
                                            {wr}%
                                          </span>
                                          <span className={`ml-1.5 ${avg >= 0 ? "text-green-600 dark:text-green-400" : "text-red-600 dark:text-red-400"}`}>
                                            ({avg >= 0 ? "+" : ""}{avg}%)
                                          </span>
                                        </>
                                      )}
                                    </TableCell>
                                  ))}
                                </TableRow>
                              ))}
                            </TableBody>
                          </Table>
                        </div>
                      </CardContent>
                    </Card>
                  );
                })()}

                {/* By Stock: Optimal Hold Window & Swing Path */}
                {bt_result.by_ticker && bt_result.by_ticker.length > 0 && (() => {
                  const sortedTickers = sortRows(bt_result.by_ticker, btTickerSort, (t, key) => {
                    switch (key) {
                      case "ticker": return t.ticker;
                      case "signals": return t.signals;
                      case "best_horizon": return t.best_win_rate ?? 0;
                      case "avg_10d": return t.avg_10d;
                      case "avg_15d": return t.avg_15d;
                      case "avg_30d": return t.avg_30d;
                      case "avg_dip": return t.avg_dip_pct;
                      case "avg_peak": return t.avg_peak_pct;
                      case "sl_pct": return t.suggested_sl_pct;
                      default: return null;
                    }
                  });
                  return (
                    <Card>
                      <CardHeader className="pb-2">
                        <div className="flex items-center justify-between flex-wrap gap-2">
                          <CardTitle className="text-sm flex items-center gap-2 flex-wrap">
                            <Target className="h-4 w-4 text-primary" />
                            By Stock: Optimal Hold &amp; Swing Path ({bt_result.by_ticker.length} stocks)
                            <span className="text-xs font-normal text-muted-foreground">
                              Click any stock row to inspect all its trades below
                            </span>
                          </CardTitle>
                          {btTickerSort && (
                            <Button
                              type="button"
                              size="sm"
                              variant="ghost"
                              className="h-6 px-2 text-[11px] font-mono text-muted-foreground"
                              onClick={() => setBtTickerSort(null)}
                            >
                              Clear Sort
                            </Button>
                          )}
                        </div>
                      </CardHeader>
                      <CardContent className="p-0">
                      <div className="max-h-[340px] overflow-auto [&_[data-slot=table-container]]:overflow-visible">
                        <Table className="min-w-[860px]">
                            <TableHeader className="sticky top-0 z-10 bg-card shadow-[inset_0_-1px_0_hsl(var(--border))]">
                              <TableRow>
                                <SortableHead label="Ticker" sortKey="ticker" sort={btTickerSort} onSort={(k, d) => setBtTickerSort((p) => toggleSort(p, k, d))} />
                                <SortableHead label="Signals" sortKey="signals" sort={btTickerSort} onSort={(k, d) => setBtTickerSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                                <SortableHead label="Best Hold" sortKey="best_horizon" sort={btTickerSort} onSort={(k, d) => setBtTickerSort((p) => toggleSort(p, k, d))} align="center" defaultDir="desc" />
                                <SortableHead label="Avg Dip (Bar)" sortKey="avg_dip" sort={btTickerSort} onSort={(k, d) => setBtTickerSort((p) => toggleSort(p, k, d))} align="right" defaultDir="asc" />
                                <SortableHead label="Avg Peak (Bar)" sortKey="avg_peak" sort={btTickerSort} onSort={(k, d) => setBtTickerSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                                <SortableHead label="+10d" sortKey="avg_10d" sort={btTickerSort} onSort={(k, d) => setBtTickerSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                                <SortableHead label="+15d" sortKey="avg_15d" sort={btTickerSort} onSort={(k, d) => setBtTickerSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                                <SortableHead label="+30d" sortKey="avg_30d" sort={btTickerSort} onSort={(k, d) => setBtTickerSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                                <SortableHead label="SL Buffer" sortKey="sl_pct" sort={btTickerSort} onSort={(k, d) => setBtTickerSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                                <TableHead>Top Drivers</TableHead>
                              </TableRow>
                            </TableHeader>
                            <TableBody>
                              {sortedTickers.map((t) => {
                                const isFiltered = bt_tickerSearch.trim().toUpperCase() === t.ticker.toUpperCase();
                                return (
                                  <TableRow
                                    key={t.ticker}
                                    className={`cursor-pointer hover:bg-muted/50 ${isFiltered ? "bg-primary/10" : ""}`}
                                    onClick={() => {
                                      if (isFiltered) {
                                        setBtTickerSearch("");
                                      } else {
                                        setBtTickerSearch(t.ticker);
                                        setShowAdvancedBtTables(true);
                                      }
                                    }}
                                  >
                                    <TableCell className="font-semibold text-xs">
                                      <div>{t.ticker}</div>
                                      {t.recovered_after_stop > 0 && (
                                        <span className="text-[10px] font-mono text-amber-400">
                                          {t.recovered_after_stop}/{t.stop_hits} stop→win
                                        </span>
                                      )}
                                    </TableCell>
                                    <TableCell className="text-right text-xs">{t.signals}</TableCell>
                                    <TableCell className="text-center text-xs">
                                      {t.best_horizon ? (
                                        <Badge variant="outline" className="text-[10px] font-mono border-primary/40 text-primary">
                                          {t.best_horizon} · {t.best_win_rate}%
                                        </Badge>
                                      ) : (
                                        <span className="text-muted-foreground">—</span>
                                      )}
                                    </TableCell>
                                    <TableCell className="text-right text-xs font-mono text-rose-500">
                                      {t.avg_dip_pct != null ? `${t.avg_dip_pct}%` : "—"}
                                      {t.avg_dip_bar != null ? ` (${t.avg_dip_bar}${barUnit})` : ""}
                                    </TableCell>
                                    <TableCell className="text-right text-xs font-mono text-emerald-500">
                                      {t.avg_peak_pct != null ? `+${t.avg_peak_pct}%` : "—"}
                                      {t.avg_peak_bar != null ? ` (${t.avg_peak_bar}${barUnit})` : ""}
                                    </TableCell>
                                    <TableCell className="text-right text-xs"><PnLCell value={t.avg_10d} /></TableCell>
                                    <TableCell className="text-right text-xs"><PnLCell value={t.avg_15d} /></TableCell>
                                    <TableCell className="text-right text-xs"><PnLCell value={t.avg_30d} /></TableCell>
                                    <TableCell className="text-right text-xs font-mono text-amber-400">
                                      {t.suggested_sl_pct != null ? `-${t.suggested_sl_pct}%` : "—"}
                                    </TableCell>
                                    <TableCell className="text-[11px] text-muted-foreground max-w-[200px] truncate" title={(t.top_reasons || []).join(", ")}>
                                      {(t.top_reasons || []).slice(0, 2).join(" · ") || "—"}
                                    </TableCell>
                                  </TableRow>
                                );
                              })}
                            </TableBody>
                          </Table>
                        </div>
                      </CardContent>
                    </Card>
                  );
                })()}

                {/* Progressive Disclosure Toggle for Detailed Dates & Trade-by-Trade Rows */}
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border bg-card px-4 py-2.5">
                  <div>
                    <p className="text-xs sm:text-sm font-semibold">
                      Detailed Signal Dates, Trade-by-Trade Ledger &amp; CSV Export
                    </p>
                    <p className="text-[11px] text-muted-foreground">
                      {allRows.length} individual historical signals across {availableDates.length} {isIntradayRun ? "bars" : "dates"}
                    </p>
                  </div>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="h-7 text-xs"
                    onClick={() => setShowAdvancedBtTables((v) => !v)}
                  >
                    {showAdvancedBtTables ? "Hide Detailed Tables" : "Inspect Individual Signals & Export CSV"}
                  </Button>
                </div>

                {/* Per-date / per-bar breakdown */}
                {showAdvancedBtTables && bt_result.by_date && bt_result.by_date.length > 0 && (
                  <Card>
                    <CardHeader className="pb-2">
                      <div className="flex items-center justify-between flex-wrap gap-2">
                        <CardTitle className="text-sm flex items-center gap-2 flex-wrap">
                          <Calendar className="h-4 w-4" />
                          By Signal {isIntradayRun ? "Bar" : "Date"} ({filteredByDate.length}
                          {filteredByDate.length !== bt_result.by_date.length ? ` of ${bt_result.by_date.length}` : ""}{" "}
                          {isIntradayRun ? "bars" : "dates"})
                          <span className="text-xs font-normal text-muted-foreground">
                            Click any {isIntradayRun ? "bar" : "date"} to inspect its signals at +15d &amp; +30d
                          </span>
                        </CardTitle>
                        <div className="flex items-center gap-2 flex-wrap">
                          <select
                            aria-label="Filter dates by signal date"
                            value={bt_selectedDate}
                            onChange={(e) => setBtSelectedDate(e.target.value)}
                            className="h-8 rounded-md border border-input bg-background px-2 text-xs"
                          >
                            <option value="ALL">All {isIntradayRun ? "bars" : "dates"} ({availableDates.length})</option>
                            {availableDates.map((dt) => (
                              <option key={dt} value={dt}>{dt}</option>
                            ))}
                          </select>
                          <select
                            aria-label="Filter dates by signal type"
                            value={bt_signalFilter}
                            onChange={(e) => setBtSignalFilter(e.target.value)}
                            className="h-8 rounded-md border border-input bg-background px-2 text-xs"
                          >
                            <option value="ALL">All signals</option>
                            <option value="STRONG BUY">STRONG BUY</option>
                            <option value="BUY">BUY</option>
                            <option value="SELL">SELL</option>
                            <option value="STRONG SELL">STRONG SELL</option>
                          </select>
                          <div className="relative">
                            <Search className="h-3 w-3 absolute left-2 top-1/2 -translate-y-1/2 text-muted-foreground" />
                            <Input
                              value={bt_tickerSearch}
                              onChange={(e) => setBtTickerSearch(e.target.value)}
                              placeholder="Ticker..."
                              className="h-8 w-28 pl-6 text-xs"
                            />
                          </div>
                          <Button
                            size="sm"
                            variant="outline"
                            className="h-8 text-xs"
                            onClick={() => handleExportByDateCsv(sortedByDate)}
                            disabled={sortedByDate.length === 0}
                          >
                            <Download className="h-3 w-3 mr-1" />CSV
                          </Button>
                          {btDateSort && (
                            <Button
                              size="sm"
                              variant="ghost"
                              className="h-8 text-xs font-mono text-muted-foreground"
                              onClick={() => setBtDateSort(null)}
                            >
                              Clear Sort
                            </Button>
                          )}
                          {hasActiveFilter && (
                            <Button
                              size="sm"
                              variant="ghost"
                              className="h-8 text-xs"
                              onClick={() => {
                                setBtSelectedDate("ALL");
                                setBtSignalFilter("ALL");
                                setBtTickerSearch("");
                              }}
                            >
                              Reset
                            </Button>
                          )}
                        </div>
                      </div>
                    </CardHeader>
                    <CardContent className="p-0">
                      <div className="max-h-[280px] overflow-auto [&_[data-slot=table-container]]:overflow-visible">
                        <Table className="min-w-[660px]">
                          <TableHeader className="sticky top-0 z-10 bg-card shadow-[inset_0_-1px_0_hsl(var(--border))]">
                            <TableRow>
                              <SortableHead label={isIntradayRun ? "Signal Bar" : "Signal Date"} sortKey="trade_date" sort={btDateSort} onSort={(k, d) => setBtDateSort((p) => toggleSort(p, k, d))} defaultDir="desc" />
                              <SortableHead label="Signals" sortKey="signals" sort={btDateSort} onSort={(k, d) => setBtDateSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="Bull / Bear" sortKey="bull_bear" sort={btDateSort} onSort={(k, d) => setBtDateSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="+5d Win / Avg" sortKey="wr_5d" sort={btDateSort} onSort={(k, d) => setBtDateSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="+10d Win / Avg" sortKey="wr_10d" sort={btDateSort} onSort={(k, d) => setBtDateSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="+15d Win / Avg" sortKey="wr_15d" sort={btDateSort} onSort={(k, d) => setBtDateSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="+30d Win / Avg" sortKey="wr_30d" sort={btDateSort} onSort={(k, d) => setBtDateSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                            </TableRow>
                          </TableHeader>
                          <TableBody>
                            {sortedByDate.length === 0 ? (
                              <TableRow>
                                <TableCell colSpan={7} className="text-center py-6 text-xs text-muted-foreground">
                                  No signal {isIntradayRun ? "bars" : "dates"} match the selected filters.
                                </TableCell>
                              </TableRow>
                            ) : (
                              sortedByDate.map((d) => {
                                const isSelected = bt_selectedDate === d.trade_date;
                                return (
                                  <TableRow
                                    key={d.trade_date}
                                    className={`cursor-pointer hover:bg-muted/50 ${isSelected ? "bg-primary/10" : ""}`}
                                    onClick={() => setBtSelectedDate(isSelected ? "ALL" : d.trade_date)}
                                  >
                                    <TableCell className="font-mono text-xs font-medium">{d.trade_date}</TableCell>
                                    <TableCell className="text-right text-xs">{d.signals}</TableCell>
                                    <TableCell className="text-right text-xs">
                                      <span className="text-green-600 dark:text-green-400">{d.bullish}</span> /{" "}
                                      <span className="text-red-600 dark:text-red-400">{d.bearish}</span>
                                    </TableCell>
                                    {(
                                      [
                                        [d.win_rate_5d, d.avg_return_5d],
                                        [d.win_rate_10d, d.avg_return_10d],
                                        [d.win_rate_15d, d.avg_return_15d],
                                        [d.win_rate_30d, d.avg_return_30d],
                                      ] as Array<[number | null, number | null]>
                                    ).map(([wr, avg], idx) => (
                                      <TableCell key={idx} className="text-right text-xs">
                                        {wr == null || avg == null ? (
                                          <span className="text-muted-foreground">—</span>
                                        ) : (
                                          <>
                                            <span className={`font-semibold ${wr >= 55 ? "text-green-600 dark:text-green-400" : wr < 45 ? "text-red-600 dark:text-red-400" : ""}`}>
                                              {wr}%
                                            </span>
                                            <span className={`ml-1.5 ${avg >= 0 ? "text-green-600 dark:text-green-400" : "text-red-600 dark:text-red-400"}`}>
                                              ({avg >= 0 ? "+" : ""}{avg}%)
                                            </span>
                                          </>
                                        )}
                                      </TableCell>
                                    ))}
                                  </TableRow>
                                );
                              })
                            )}
                          </TableBody>
                        </Table>
                      </div>
                    </CardContent>
                  </Card>
                )}

                {/* Trade details */}
                {showAdvancedBtTables && bt_result.rows && (
                  <Card>
                    <CardHeader className="pb-2">
                      <div className="flex items-center justify-between flex-wrap gap-2">
                        <div className="flex items-center gap-2 flex-wrap">
                          <CardTitle className="text-sm">
                            Actionable Signals ({sortedRows.length}{sortedRows.length !== allRows.length ? ` of ${allRows.length}` : ""} non-HOLD)
                          </CardTitle>
                          {btRowsSort && (
                            <Button
                              type="button"
                              size="sm"
                              variant="ghost"
                              className="h-6 px-2 text-[11px] font-mono text-primary"
                              onClick={() => setBtRowsSort(null)}
                            >
                              Sorted: {btRowsSort.key} ({btRowsSort.dir === "asc" ? "↑" : "↓"}) · Clear
                            </Button>
                          )}
                        </div>
                        <div className="flex items-center gap-2 flex-wrap">
                          <select
                            aria-label="Filter by signal date"
                            value={bt_selectedDate}
                            onChange={(e) => setBtSelectedDate(e.target.value)}
                            className="h-8 rounded-md border border-input bg-background px-2 text-xs"
                          >
                            <option value="ALL">All {isIntradayRun ? "bars" : "dates"} ({availableDates.length})</option>
                            {availableDates.map((dt) => (
                              <option key={dt} value={dt}>{dt}</option>
                            ))}
                          </select>
                          <select
                            aria-label="Filter by signal type"
                            value={bt_signalFilter}
                            onChange={(e) => setBtSignalFilter(e.target.value)}
                            className="h-8 rounded-md border border-input bg-background px-2 text-xs"
                          >
                            <option value="ALL">All signals</option>
                            <option value="STRONG BUY">STRONG BUY</option>
                            <option value="BUY">BUY</option>
                            <option value="SELL">SELL</option>
                            <option value="STRONG SELL">STRONG SELL</option>
                          </select>
                          <div className="relative">
                            <Search className="h-3 w-3 absolute left-2 top-1/2 -translate-y-1/2 text-muted-foreground" />
                            <Input
                              value={bt_tickerSearch}
                              onChange={(e) => setBtTickerSearch(e.target.value)}
                              placeholder="Ticker..."
                              className="h-8 w-28 pl-6 text-xs"
                            />
                          </div>
                          <Button
                            size="sm"
                            variant="outline"
                            className="h-8 text-xs"
                            onClick={() => handleExportCsv(sortedRows)}
                            disabled={sortedRows.length === 0}
                          >
                            <Download className="h-3 w-3 mr-1" />CSV
                          </Button>
                        </div>
                      </div>
                    </CardHeader>
                    <CardContent className="p-0">
                      <div className={`${bt_showAllRows ? "max-h-[680px]" : "max-h-[440px]"} overflow-auto [&_[data-slot=table-container]]:overflow-visible`}>
                        <Table className="min-w-[1180px]">
                          <TableHeader className="sticky top-0 z-10 bg-card shadow-[inset_0_-1px_0_hsl(var(--border))]">
                            <TableRow>
                              <SortableHead label={isIntradayRun ? "Bar Time" : "Date"} sortKey="trade_date" sort={btRowsSort} onSort={(k, d) => setBtRowsSort((p) => toggleSort(p, k, d))} defaultDir="desc" />
                              <SortableHead label="Ticker" sortKey="ticker" sort={btRowsSort} onSort={(k, d) => setBtRowsSort((p) => toggleSort(p, k, d))} />
                              <SortableHead label="Signal" sortKey="signal" sort={btRowsSort} onSort={(k, d) => setBtRowsSort((p) => toggleSort(p, k, d))} defaultDir="desc" />
                              <SortableHead label="Score" sortKey="score" sort={btRowsSort} onSort={(k, d) => setBtRowsSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="Entry" sortKey="entry_price" sort={btRowsSort} onSort={(k, d) => setBtRowsSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="SL" sortKey="stop_loss" sort={btRowsSort} onSort={(k, d) => setBtRowsSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="T1" sortKey="target_1" sort={btRowsSort} onSort={(k, d) => setBtRowsSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="T2" sortKey="target_2" sort={btRowsSort} onSort={(k, d) => setBtRowsSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="Outcome" sortKey="outcome" sort={btRowsSort} onSort={(k, d) => setBtRowsSort((p) => toggleSort(p, k, d))} align="center" defaultDir="desc" />
                              <SortableHead label="Dip → Peak" sortKey="dip_peak" sort={btRowsSort} onSort={(k, d) => setBtRowsSort((p) => toggleSort(p, k, d))} align="center" defaultDir="desc" />
                              <TableHead>Why</TableHead>
                              <SortableHead label="+1d" sortKey="return_1d" sort={btRowsSort} onSort={(k, d) => setBtRowsSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="+3d" sortKey="return_3d" sort={btRowsSort} onSort={(k, d) => setBtRowsSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="+5d" sortKey="return_5d" sort={btRowsSort} onSort={(k, d) => setBtRowsSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="+10d" sortKey="return_10d" sort={btRowsSort} onSort={(k, d) => setBtRowsSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="+15d" sortKey="return_15d" sort={btRowsSort} onSort={(k, d) => setBtRowsSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <SortableHead label="+30d" sortKey="return_30d" sort={btRowsSort} onSort={(k, d) => setBtRowsSort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                              <TableHead className="text-right">Bars</TableHead>
                            </TableRow>
                          </TableHeader>
                          <TableBody>
                            {visibleRows.length === 0 ? (
                              <TableRow>
                                <TableCell colSpan={18} className="text-center py-6 text-xs text-muted-foreground">
                                  No signals match the selected filters.
                                </TableCell>
                              </TableRow>
                            ) : visibleRows.map((r, i) => {
                              const outcome = r.trade_outcome;
                              const recoveredAfterStop =
                                outcome === "STOP_HIT" &&
                                [r.return_10d, r.return_15d, r.return_30d].some((v) => v != null && v > 0);
                              const outcomeBadge =
                                outcome === "T2_HIT"
                                  ? "bg-emerald-500/15 text-emerald-500 border-emerald-500/30"
                                  : outcome === "T1_HIT"
                                  ? "bg-green-500/15 text-green-500 border-green-500/30"
                                  : outcome === "STOP_HIT"
                                  ? "bg-rose-500/15 text-rose-500 border-rose-500/30"
                                  : "bg-muted text-muted-foreground border-border";
                              const outcomeText =
                                outcome === "T2_HIT"
                                  ? "T2 HIT"
                                  : outcome === "T1_HIT"
                                  ? "T1 HIT"
                                  : outcome === "STOP_HIT"
                                  ? "STOP"
                                  : outcome === "EXPIRED"
                                  ? "EXP"
                                  : null;
                              const dipVal = r.trough_pct ?? r.max_adverse_pct;
                              const peakVal = r.peak_pct ?? r.max_favorable_pct;
                              const outcomeTooltip = [
                                r.bars_to_outcome != null ? `Resolved in ${r.bars_to_outcome}${barUnit}` : null,
                                peakVal != null
                                  ? `Peak: +${peakVal}%${r.peak_bar != null ? ` @${r.peak_bar}${barUnit}` : ""}`
                                  : null,
                                dipVal != null
                                  ? `Dip: ${dipVal}%${r.trough_bar != null ? ` @${r.trough_bar}${barUnit}` : ""}`
                                  : null,
                                r.recovery_bar != null ? `Recovered @${r.recovery_bar}${barUnit}` : null,
                              ]
                                .filter(Boolean)
                                .join(" · ");
                              const sigList = Array.isArray(r.triggered_signals) ? r.triggered_signals : [];
                              const sortedSigs = [...sigList].sort(
                                (a, b) => Math.abs(b.weight ?? 0) - Math.abs(a.weight ?? 0)
                              );
                              const whyTitle = sortedSigs
                                .map((s) => `${s.type}${s.value ? `: ${s.value}` : ""}`)
                                .join(" | ");
                              return (
                                <TableRow key={`${r.trade_date}-${r.ticker}-${i}`}>
                                  <TableCell className="text-xs font-mono whitespace-nowrap">{r.trade_date}</TableCell>
                                  <TableCell className="font-medium">{r.ticker}</TableCell>
                                  <TableCell>
                                    <CanonicalSignalBadge direction={r.signal} size="xs" />
                                  </TableCell>
                                  <TableCell className="text-right text-xs">{r.score}</TableCell>
                                  <TableCell className="text-right text-xs font-mono">₹{r.entry_price}</TableCell>
                                  <TableCell className="text-right text-xs font-mono text-rose-500">
                                    <div>{r.stop_loss != null ? `₹${r.stop_loss}` : "—"}</div>
                                    {(r.sl_source || (r.ob_bot != null && r.ob_top != null)) && (
                                      <div className="text-[9px] text-muted-foreground leading-tight mt-0.5">
                                        {r.sl_source === "OB_0.5ATR" ? (
                                          <span className="text-sky-500 font-semibold">OB 0.5×ATR</span>
                                        ) : r.sl_source ? (
                                          <span>{r.sl_source}</span>
                                        ) : null}
                                        {r.ob_bot != null && r.ob_top != null && (
                                          <span
                                            className="block"
                                            title={`OB ${r.ob_status || ""} Q${r.ob_quality ?? "-"}`}
                                          >
                                            OB ₹{r.ob_bot}–{r.ob_top}
                                          </span>
                                        )}
                                      </div>
                                    )}
                                  </TableCell>
                                  <TableCell className="text-right text-xs font-mono text-emerald-500">
                                    {r.target_1 != null ? `₹${r.target_1}` : "—"}
                                  </TableCell>
                                  <TableCell className="text-right text-xs font-mono text-emerald-500">
                                    {r.target_2 != null ? `₹${r.target_2}` : "—"}
                                  </TableCell>
                                  <TableCell className="text-center text-xs" title={outcomeTooltip || undefined}>
                                    {outcomeText ? (
                                      <div className="inline-flex flex-col items-center gap-0.5">
                                        <Badge variant="outline" className={`text-[10px] px-1.5 py-0 font-mono ${outcomeBadge}`}>
                                          {outcomeText}
                                          {r.bars_to_outcome != null ? ` ${r.bars_to_outcome}${barUnit}` : ""}
                                        </Badge>
                                        {recoveredAfterStop && (
                                          <Badge
                                            variant="outline"
                                            className="text-[9px] px-1 py-0 font-mono bg-emerald-500/15 text-emerald-500 border-emerald-500/30"
                                          >
                                            RECOVERED
                                          </Badge>
                                        )}
                                      </div>
                                    ) : (
                                      <span className="text-muted-foreground">—</span>
                                    )}
                                  </TableCell>
                                  <TableCell className="text-center text-[11px] font-mono whitespace-nowrap" title={outcomeTooltip || undefined}>
                                    {dipVal != null || peakVal != null ? (
                                      <div className="inline-flex flex-col items-center leading-tight">
                                        <div>
                                          <span className="text-rose-400">
                                            {dipVal != null ? `${dipVal}%` : "—"}
                                            {r.trough_bar != null ? `(${r.trough_bar}${barUnit})` : ""}
                                          </span>
                                          <span className="text-muted-foreground mx-1">→</span>
                                          <span className="text-emerald-400">
                                            {peakVal != null ? `+${peakVal}%` : "—"}
                                            {r.peak_bar != null ? `(${r.peak_bar}${barUnit})` : ""}
                                          </span>
                                        </div>
                                        {r.recovery_bar != null && (
                                          <span className="text-[9px] text-amber-400">
                                            Rec {r.recovery_bar}{barUnit}
                                          </span>
                                        )}
                                      </div>
                                    ) : (
                                      <span className="text-muted-foreground">—</span>
                                    )}
                                  </TableCell>
                                  <TableCell className="text-xs max-w-[160px]" title={whyTitle || undefined}>
                                    {sortedSigs.length > 0 ? (
                                      <div className="flex flex-wrap gap-1">
                                        {sortedSigs.slice(0, 2).map((s, idx) => (
                                          <Badge
                                            key={idx}
                                            variant="outline"
                                            className="text-[9px] px-1 py-0 font-normal truncate max-w-[140px]"
                                          >
                                            {s.type}
                                          </Badge>
                                        ))}
                                        {sortedSigs.length > 2 && (
                                          <span className="text-[9px] text-muted-foreground font-mono">
                                            +{sortedSigs.length - 2}
                                          </span>
                                        )}
                                      </div>
                                    ) : (
                                      <span className="text-muted-foreground">—</span>
                                    )}
                                  </TableCell>
                                  <TableCell className="text-right text-xs"><PnLCell value={r.return_1d} /></TableCell>
                                  <TableCell className="text-right text-xs"><PnLCell value={r.return_3d} /></TableCell>
                                  <TableCell className="text-right text-xs"><PnLCell value={r.return_5d} /></TableCell>
                                  <TableCell className="text-right text-xs"><PnLCell value={r.return_10d} /></TableCell>
                                  <TableCell className="text-right text-xs"><PnLCell value={r.return_15d} /></TableCell>
                                  <TableCell className="text-right text-xs"><PnLCell value={r.return_30d} /></TableCell>
                                  <TableCell className="text-right">
                                    <Button
                                      type="button"
                                      size="sm"
                                      variant="ghost"
                                      className="h-6 w-6 p-0"
                                      title="Inspect 2H / 4H / 1D bars & SL/T1/T2 lines"
                                      onClick={() =>
                                        setChartModal({
                                          symbol: r.ticker,
                                          interval: r.interval || bt_result.interval || "1d",
                                          subtitle: `${r.trade_date} · ${r.signal} @ ₹${r.entry_price}`,
                                          tradePlan: {
                                            entry: r.entry_price,
                                            stopLoss: r.stop_loss,
                                            target1: r.target_1,
                                            target2: r.target_2,
                                          },
                                        })
                                      }
                                    >
                                      <CandlestickChart className="h-3.5 w-3.5" />
                                    </Button>
                                  </TableCell>
                                </TableRow>
                              );
                            })}
                          </TableBody>
                        </Table>
                      </div>
                      {sortedRows.length > 200 && (
                        <div className="px-3 py-2 border-t bg-muted/20 flex flex-wrap items-center justify-between gap-2 text-xs">
                          <span className="text-muted-foreground font-mono">
                            Showing {visibleRows.length} of {sortedRows.length} signals
                          </span>
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            className="h-7 text-xs"
                            onClick={() => setBtShowAllRows((prev) => !prev)}
                          >
                            {bt_showAllRows ? "Collapse to 200" : `Show all ${sortedRows.length} signals`}
                          </Button>
                        </div>
                      )}
                    </CardContent>
                  </Card>
                )}
              </>
            );
          })()}

          {/* Past runs */}
          {bt_history.length > 0 && (() => {
            const sortedHistory = sortRows(bt_history, btHistorySort, (h, key) => {
              const t1Pct =
                h.plan_total && h.plan_total > 0 && h.t1_hits != null
                  ? Math.round((h.t1_hits / h.plan_total) * 1000) / 10
                  : null;
              switch (key) {
                case "run_id": return h.run_id;
                case "interval": return (h.interval || "1d").toUpperCase();
                case "window": return h.start_date || h.trade_date;
                case "signals": return h.signals;
                case "t1_pct": return t1Pct;
                case "avg_5d": return h.avg_return_5d;
                case "avg_15d": return h.avg_return_15d;
                case "avg_30d": return h.avg_return_30d;
                case "created_at": return h.created_at;
                default: return null;
              }
            });
            return (
              <Card>
                <CardHeader className="pb-2">
                  <div className="flex items-center justify-between gap-2 flex-wrap">
                    <CardTitle className="text-sm flex items-center gap-2">
                      <BarChart3 className="h-4 w-4" /> Past Backtest Runs ({bt_history.length})
                    </CardTitle>
                    {btHistorySort && (
                      <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        className="h-7 text-xs font-mono text-muted-foreground"
                        onClick={() => setBtHistorySort(null)}
                      >
                        Sorted: {btHistorySort.key} ({btHistorySort.dir === "asc" ? "↑" : "↓"}) · Clear
                      </Button>
                    )}
                  </div>
                </CardHeader>
                <CardContent className="p-0">
                  <div className="max-h-[360px] overflow-auto [&_[data-slot=table-container]]:overflow-visible">
                    <Table className="min-w-[820px]">
                      <TableHeader className="sticky top-0 z-10 bg-card shadow-[inset_0_-1px_0_hsl(var(--border))]">
                        <TableRow>
                          <SortableHead label="Run ID" sortKey="run_id" sort={btHistorySort} onSort={(k, d) => setBtHistorySort((p) => toggleSort(p, k, d))} />
                          <SortableHead label="TF" sortKey="interval" sort={btHistorySort} onSort={(k, d) => setBtHistorySort((p) => toggleSort(p, k, d))} />
                          <TableHead className="text-xs">Strategy / SL Engine</TableHead>
                          <SortableHead label="Signal Window" sortKey="window" sort={btHistorySort} onSort={(k, d) => setBtHistorySort((p) => toggleSort(p, k, d))} defaultDir="desc" />
                          <SortableHead label="Signals" sortKey="signals" sort={btHistorySort} onSort={(k, d) => setBtHistorySort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                          <SortableHead label="T1 Hit %" sortKey="t1_pct" sort={btHistorySort} onSort={(k, d) => setBtHistorySort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                          <SortableHead label="+5 Avg" sortKey="avg_5d" sort={btHistorySort} onSort={(k, d) => setBtHistorySort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                          <SortableHead label="+15 Avg" sortKey="avg_15d" sort={btHistorySort} onSort={(k, d) => setBtHistorySort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                          <SortableHead label="+30 Avg" sortKey="avg_30d" sort={btHistorySort} onSort={(k, d) => setBtHistorySort((p) => toggleSort(p, k, d))} align="right" defaultDir="desc" />
                          <SortableHead label="Created" sortKey="created_at" sort={btHistorySort} onSort={(k, d) => setBtHistorySort((p) => toggleSort(p, k, d))} defaultDir="desc" />
                          <TableHead></TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {sortedHistory.map((h) => {
                          const t1Pct =
                            h.plan_total && h.plan_total > 0 && h.t1_hits != null
                              ? Math.round((h.t1_hits / h.plan_total) * 1000) / 10
                              : null;
                          return (
                            <TableRow key={h.run_id}>
                              <TableCell className="font-mono text-xs">{h.run_id}</TableCell>
                              <TableCell>
                                <Badge variant="outline" className="font-mono text-[10px] px-1.5 py-0 uppercase">
                                  {(h.interval || "1d").toUpperCase()}
                                </Badge>
                              </TableCell>
                              <TableCell className="text-xs whitespace-nowrap">
                                <Badge variant="secondary" className="font-mono text-[10px] px-1.5 py-0">
                                  Unified ({h.sl_mode === "ob_anchored" ? "OB 0.5×ATR SL" : "ATR SL"})
                                </Badge>
                              </TableCell>
                              <TableCell className="text-xs font-mono">
                                {h.start_date && h.end_date ? `${h.start_date} → ${h.end_date}` : h.trade_date}
                              </TableCell>
                              <TableCell className="text-right">{h.signals}</TableCell>
                              <TableCell className={`text-right text-xs font-mono ${t1Pct == null ? "text-muted-foreground" : t1Pct >= 50 ? "text-emerald-500 font-semibold" : "text-amber-500"}`}>
                                {t1Pct == null ? "—" : `${t1Pct}%`}
                              </TableCell>
                              <TableCell className={`text-right text-xs ${h.avg_return_5d == null ? "text-muted-foreground" : h.avg_return_5d >= 0 ? "text-green-600 dark:text-green-400" : "text-red-600 dark:text-red-400"}`}>
                                {h.avg_return_5d == null ? "—" : `${h.avg_return_5d >= 0 ? "+" : ""}${h.avg_return_5d.toFixed(2)}%`}
                              </TableCell>
                              <TableCell className={`text-right text-xs ${h.avg_return_15d == null ? "text-muted-foreground" : h.avg_return_15d >= 0 ? "text-green-600 dark:text-green-400" : "text-red-600 dark:text-red-400"}`}>
                                {h.avg_return_15d == null ? "—" : `${h.avg_return_15d >= 0 ? "+" : ""}${h.avg_return_15d.toFixed(2)}%`}
                              </TableCell>
                              <TableCell className={`text-right text-xs ${h.avg_return_30d == null ? "text-muted-foreground" : h.avg_return_30d >= 0 ? "text-green-600 dark:text-green-400" : "text-red-600 dark:text-red-400"}`}>
                                {h.avg_return_30d == null ? "—" : `${h.avg_return_30d >= 0 ? "+" : ""}${h.avg_return_30d.toFixed(2)}%`}
                              </TableCell>
                              <TableCell className="text-xs text-muted-foreground">{formatISTDateTime(h.created_at)}</TableCell>
                              <TableCell>
                                <Button size="sm" variant="ghost" className="h-6" onClick={() => handleLoadHistoricalRun(h.run_id)}>
                                  View
                                </Button>
                              </TableCell>
                            </TableRow>
                          );
                        })}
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
