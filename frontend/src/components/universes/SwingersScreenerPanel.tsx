"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { getSwingMovers } from "@/lib/api";
import { useRecommendationWorkflowStore, useUniverseStore } from "@/lib/store";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { errorMessage } from "@/lib/utils";
import { toast } from "sonner";
import {
  Activity,
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  BookmarkPlus,
  Copy,
  Download,
  Flame,
  HelpCircle,
  Loader2,
  RefreshCw,
  Search,
  Shuffle,
} from "lucide-react";

type SwingMoverItem = {
  symbol: string;
  sector: string;
  price: number;
  atr14_pct: number;
  med_range_pct: number;
  med_5d_swing_pct: number;
  pct_days_2pct: number;
  pct_days_3pct: number;
  pct_days_5pct: number;
  flip_rate_pct: number;
  turnover_cr: number;
  swing_score: number;
  bars: number;
  hist_years?: number;
  hist_weeks?: number;
  hist_5y_med_5d_pct?: number;
  hist_pace_target_pct?: number;
  hist_repeat_pct?: number;
  hist_hit_5pct?: number;
  hist_pred_acc_pct?: number;
  hist_pred_tests?: number;
  tags: string[];
};

type SwingMoversResponse = {
  universe: string;
  preset: string;
  sort_by: string;
  total_universe_analyzed: number;
  matched_count: number;
  returned_count: number;
  summary: {
    high_swing_count: number;
    liquid_swinger_count: number;
    whipsaw_count: number;
  };
  csv_presets: {
    top_50_csv: string;
    liquid_30_csv: string;
    whipsaw_30_csv: string;
    filtered_csv: string;
  };
  items: SwingMoverItem[];
};

type SortCol =
  | "symbol"
  | "sector"
  | "price"
  | "swing_score"
  | "atr14_pct"
  | "med_range_pct"
  | "med_5d_swing_pct"
  | "pct_days_2pct"
  | "pct_days_3pct"
  | "flip_rate_pct"
  | "turnover_cr"
  | "hist_repeat_pct"
  | "hist_pred_acc_pct";

export function SwingersScreenerPanel() {
  const { items: universeItems, saveCsvUniverse } = useUniverseStore();
  const universe = useRecommendationWorkflowStore((s) => s.universe) || "unified";
  const universeLabel = useMemo(
    () => universeItems.find((u) => u.slug === universe)?.label || universe,
    [universeItems, universe],
  );
  const [preset, setPreset] = useState<"all" | "liquid" | "whipsaw">("all");
  const [sortCol, setSortCol] = useState<SortCol>("swing_score");
  const [sortDir, setSortDir] = useState<"asc" | "desc">("desc");
  const [showGuide, setShowGuide] = useState<boolean>(true);
  const [minTurnoverCr, setMinTurnoverCr] = useState<string>("0");
  const [minDays2Pct, setMinDays2Pct] = useState<string>("0");
  const [minAtrPct, setMinAtrPct] = useState<string>("0");
  const [minFlipRate, setMinFlipRate] = useState<string>("0");
  const [debouncedFilters, setDebouncedFilters] = useState({
    turnover: 0,
    days2: 0,
    atr: 0,
    flip: 0,
  });
  const [query, setQuery] = useState<string>("");
  const [customListName, setCustomListName] = useState<string>("High Swingers");
  const [pageLimit, setPageLimit] = useState<number>(80);

  const [data, setData] = useState<SwingMoversResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [fetchError, setFetchError] = useState<string | null>(null);
  const [savingList, setSavingList] = useState<boolean>(false);
  const seqRef = useRef(0);

  useEffect(() => {
    const t = setTimeout(() => {
      setDebouncedFilters({
        turnover: Number(minTurnoverCr) || 0,
        days2: Number(minDays2Pct) || 0,
        atr: Number(minAtrPct) || 0,
        flip: Number(minFlipRate) || 0,
      });
      setPageLimit(80);
    }, 300);
    return () => clearTimeout(t);
  }, [minTurnoverCr, minDays2Pct, minAtrPct, minFlipRate]);

  const loadData = useCallback(
    async (forceRefresh = false) => {
      const seq = ++seqRef.current;
      setLoading(true);
      setFetchError(null);
      try {
        const res = (await getSwingMovers({
          universe,
          preset,
          sort_by: "swing_score",
          min_turnover_cr: debouncedFilters.turnover,
          min_days_2pct: debouncedFilters.days2,
          min_atr_pct: debouncedFilters.atr,
          min_flip_rate: debouncedFilters.flip,
          limit: 650,
          force_refresh: forceRefresh,
        })) as SwingMoversResponse;
        if (seq !== seqRef.current) return;
        setData(res);
      } catch (e) {
        if (seq !== seqRef.current) return;
        const msg = errorMessage(e, "Failed to analyze high-swinging symbols");
        setFetchError(msg);
        toast.error(msg);
      } finally {
        if (seq === seqRef.current) setLoading(false);
      }
    },
    [universe, preset, debouncedFilters],
  );

  useEffect(() => {
    void loadData(false);
  }, [loadData]);

  const handleColumnSort = (col: SortCol) => {
    if (sortCol === col) {
      setSortDir((prev) => (prev === "desc" ? "asc" : "desc"));
    } else {
      setSortCol(col);
      setSortDir(col === "symbol" || col === "sector" ? "asc" : "desc");
    }
  };

  const renderSortIcon = (col: SortCol) => {
    if (sortCol !== col) {
      return <ArrowUpDown className="h-3 w-3 opacity-40 shrink-0" aria-hidden="true" />;
    }
    return sortDir === "asc" ? (
      <ArrowUp className="h-3 w-3 text-primary shrink-0" aria-hidden="true" />
    ) : (
      <ArrowDown className="h-3 w-3 text-primary shrink-0" aria-hidden="true" />
    );
  };

  const filteredItems = useMemo(() => {
    const items = data?.items || [];
    const q = query.trim().toUpperCase();
    const matched = q
      ? items.filter(
          (it) => it.symbol.includes(q) || (it.sector || "").toUpperCase().includes(q),
        )
      : [...items];

    matched.sort((a, b) => {
      if (sortCol === "symbol") {
        const cmp = a.symbol.localeCompare(b.symbol);
        return sortDir === "asc" ? cmp : -cmp;
      }
      if (sortCol === "sector") {
        const cmp = (a.sector || "").localeCompare(b.sector || "");
        return sortDir === "asc" ? cmp : -cmp;
      }
      const av = a[sortCol];
      const bv = b[sortCol];
      const aOk = av != null && Number.isFinite(av);
      const bOk = bv != null && Number.isFinite(bv);
      if (!aOk && !bOk) return 0;
      if (!aOk) return 1;
      if (!bOk) return -1;
      return sortDir === "asc" ? (av as number) - (bv as number) : (bv as number) - (av as number);
    });
    return matched;
  }, [data, query, sortCol, sortDir]);

  const activeCsvText = useMemo(() => {
    if (filteredItems.length > 0) {
      return filteredItems.map((it) => it.symbol).join(",");
    }
    return data?.csv_presets?.filtered_csv || "";
  }, [filteredItems, data]);

  const handlePresetClick = (nextPreset: "all" | "liquid" | "whipsaw") => {
    setPreset(nextPreset);
    setSortDir("desc");
    setPageLimit(80);
    if (nextPreset === "liquid") {
      setSortCol("swing_score");
      setCustomListName("Liquid High Swingers");
    } else if (nextPreset === "whipsaw") {
      setSortCol("flip_rate_pct");
      setCustomListName("Choppy Whipsaw List");
    } else {
      setSortCol("swing_score");
      setCustomListName("High Swingers");
    }
  };

  const handleCopyCsv = async () => {
    if (!activeCsvText) {
      toast.error("No symbols to copy");
      return;
    }
    try {
      await navigator.clipboard.writeText(activeCsvText);
      toast.success(`Copied ${filteredItems.length} symbols as CSV`);
    } catch {
      toast.error("Clipboard access failed");
    }
  };

  const handleDownloadCsv = () => {
    if (filteredItems.length === 0) return;
    const header =
      "Symbol,Sector,Price,ATR14_Pct,Med_Day_Range_Pct,Med_5D_Swing_Pct,Days_GE_2Pct,Days_GE_3Pct,Flip_Rate_Pct,Avg_Turnover_Cr,Swing_Score,Hist_Years,Hist_5Y_Med_Week_Pct,Hist_Repeat_Pct,Hist_20D_Pred_Acc_Pct";
    const rows = filteredItems.map(
      (it) =>
        `${it.symbol},"${(it.sector || "").replaceAll('"', '""')}",${it.price},${it.atr14_pct},${it.med_range_pct},${it.med_5d_swing_pct},${it.pct_days_2pct},${it.pct_days_3pct},${it.flip_rate_pct},${it.turnover_cr},${it.swing_score},${it.hist_years ?? 1},${it.hist_5y_med_5d_pct ?? it.med_5d_swing_pct},${it.hist_repeat_pct ?? 0},${it.hist_pred_acc_pct ?? 0}`,
    );
    const blob = new Blob([[header, ...rows].join("\n")], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `swing_movers_${universe}_${preset}.csv`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  const handleSaveAsCustomCsv = async () => {
    const symbols = filteredItems.slice(0, 50).map((it) => it.symbol);
    if (symbols.length === 0) {
      toast.error("No matching symbols to save");
      return;
    }
    setSavingList(true);
    try {
      const label = customListName.trim() || "High Swingers";
      const created = await saveCsvUniverse(label, symbols.join("\n"));
      toast.success(`Saved "${created.label}" (${created.count} symbols) to Custom CSV Lists`);
    } catch (e) {
      toast.error(errorMessage(e, "Failed to save custom CSV list"));
    } finally {
      setSavingList(false);
    }
  };

  return (
    <div className="space-y-5">
      {/* KPI Summary */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        <Card>
          <CardContent className="p-3.5">
            <div className="text-[11px] uppercase tracking-wider text-muted-foreground">Universe Analyzed</div>
            <div className="text-2xl font-bold font-mono mt-0.5">
              {data?.total_universe_analyzed ?? "—"}
            </div>
            <div className="text-[11px] text-muted-foreground mt-0.5">
              Showing {filteredItems.length} of {data?.matched_count ?? 0} matched
            </div>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="p-3.5">
            <div className="text-[11px] uppercase tracking-wider text-muted-foreground">High-Swing Movers</div>
            <div className="text-2xl font-bold font-mono text-amber-500 mt-0.5">
              {data?.summary?.high_swing_count ?? "—"}
            </div>
            <div className="text-[11px] text-muted-foreground mt-0.5">Big daily/weekly movers (5D ≥ 9.5%)</div>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="p-3.5">
            <div className="text-[11px] uppercase tracking-wider text-muted-foreground">Easy To Trade (Liquid)</div>
            <div className="text-2xl font-bold font-mono text-emerald-500 mt-0.5">
              {data?.summary?.liquid_swinger_count ?? "—"}
            </div>
            <div className="text-[11px] text-muted-foreground mt-0.5">₹50+ Cr traded/day (low slippage)</div>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="p-3.5">
            <div className="text-[11px] uppercase tracking-wider text-muted-foreground">Back-and-Forth Reversals</div>
            <div className="text-2xl font-bold font-mono text-rose-500 mt-0.5">
              {data?.summary?.whipsaw_count ?? "—"}
            </div>
            <div className="text-[11px] text-muted-foreground mt-0.5">Flips up/down often (≥52% days reverse)</div>
          </CardContent>
        </Card>
      </div>

      {/* Controls & Filters */}
      <Card>
        <CardHeader className="pb-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-xs font-medium text-muted-foreground">Active Universe:</span>
              <Badge variant="outline" className="h-7 px-2.5 text-xs">
                {universeLabel}
              </Badge>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="h-7 px-2 text-xs gap-1 text-muted-foreground"
                onClick={() => setShowGuide((v) => !v)}
              >
                <HelpCircle className="h-3.5 w-3.5" />
                {showGuide ? "Hide Guide" : "How to Read"}
              </Button>
            </div>

            <div className="flex flex-wrap items-center gap-1.5">
              <Button
                type="button"
                size="sm"
                variant={preset === "all" ? "default" : "outline"}
                className="h-7 text-xs gap-1"
                onClick={() => handlePresetClick("all")}
              >
                <Flame className="h-3 w-3" />
                Top Swingers
              </Button>
              <Button
                type="button"
                size="sm"
                variant={preset === "liquid" ? "default" : "outline"}
                className="h-7 text-xs gap-1"
                onClick={() => handlePresetClick("liquid")}
              >
                <Activity className="h-3 w-3" />
                Liquid (≥ ₹50 Cr)
              </Button>
              <Button
                type="button"
                size="sm"
                variant={preset === "whipsaw" ? "default" : "outline"}
                className="h-7 text-xs gap-1"
                onClick={() => handlePresetClick("whipsaw")}
              >
                <Shuffle className="h-3 w-3" />
                Choppy / Whipsaw
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                className="h-7 text-xs gap-1"
                disabled={loading}
                onClick={() => void loadData(true)}
              >
                {loading ? <Loader2 className="h-3 w-3 animate-spin" /> : <RefreshCw className="h-3 w-3" />}
                Recompute
              </Button>
            </div>
          </div>
        </CardHeader>

        <CardContent className="space-y-3">
          {showGuide && (
            <div className="rounded-lg border border-primary/20 bg-primary/5 p-3 text-xs space-y-1.5">
              <div className="font-semibold text-foreground">What this table helps you find (1-Year Daily History):</div>
              <div className="grid grid-cols-1 md:grid-cols-3 gap-2 text-muted-foreground">
                <div>
                  <span className="font-semibold text-amber-500">SWING (Daily &amp; 5D Move):</span> How big the stock moves on a typical day (<code>Daily ATR%</code>) and across 5 trading days (<code>Weekly 5D</code>).
                </div>
                <div>
                  <span className="font-semibold text-emerald-500">LIQ (Turnover ₹ Cr):</span> Average money traded per day. Stick to <strong>₹50+ Cr</strong> so your orders fill cleanly with low slippage.
                </div>
                <div>
                  <span className="font-semibold text-rose-500">CHOP (Reversal %):</span> % of days where price flips opposite to yesterday. <strong>Low (&lt;46%)</strong> trends smoothly; <strong>High (≥52%)</strong> whipsaws for mean-reversion.
                </div>
              </div>
            </div>
          )}

          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2.5 items-end">
            <div className="col-span-2 sm:col-span-1 lg:col-span-2">
              <label className="text-[11px] text-muted-foreground block mb-1">Filter Symbol / Sector</label>
              <div className="relative">
                <Search className="h-3.5 w-3.5 text-muted-foreground absolute left-2.5 top-1/2 -translate-y-1/2" />
                <Input
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="STLTECH, Defense, Pharma..."
                  className="h-8 pl-8 text-xs"
                />
              </div>
            </div>
            <div>
              <label className="text-[11px] text-muted-foreground block mb-1">Min Turnover (₹ Cr)</label>
              <Input
                type="number"
                value={minTurnoverCr}
                onChange={(e) => setMinTurnoverCr(e.target.value)}
                className="h-8 text-xs font-mono"
              />
            </div>
            <div>
              <label className="text-[11px] text-muted-foreground block mb-1">Min Days ≥ 2% (%)</label>
              <Input
                type="number"
                value={minDays2Pct}
                onChange={(e) => setMinDays2Pct(e.target.value)}
                className="h-8 text-xs font-mono"
              />
            </div>
            <div>
              <label className="text-[11px] text-muted-foreground block mb-1">Min ATR14 (%)</label>
              <Input
                type="number"
                step="0.5"
                value={minAtrPct}
                onChange={(e) => setMinAtrPct(e.target.value)}
                className="h-8 text-xs font-mono"
              />
            </div>
            <div>
              <label className="text-[11px] text-muted-foreground block mb-1">Min Flip Rate (%)</label>
              <Input
                type="number"
                value={minFlipRate}
                onChange={(e) => setMinFlipRate(e.target.value)}
                className="h-8 text-xs font-mono"
              />
            </div>
          </div>

          {/* Export / Save as Custom CSV Bar */}
          <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-border">
            <div className="flex flex-wrap items-center gap-2">
              <Input
                value={customListName}
                onChange={(e) => setCustomListName(e.target.value)}
                placeholder="Custom CSV Name"
                className="h-7 w-full sm:w-44 text-xs"
              />
              <Button
                type="button"
                size="sm"
                className="h-7 text-xs gap-1"
                disabled={savingList || filteredItems.length === 0}
                onClick={() => void handleSaveAsCustomCsv()}
                title="Save top 50 filtered symbols as a reusable custom CSV universe"
              >
                {savingList ? <Loader2 className="h-3 w-3 animate-spin" /> : <BookmarkPlus className="h-3 w-3" />}
                Save Top {Math.min(50, filteredItems.length)} as CSV List
              </Button>
            </div>

            <div className="flex flex-wrap items-center gap-1.5">
              <Button
                type="button"
                size="sm"
                variant="outline"
                className="h-7 text-xs gap-1"
                onClick={() => void handleCopyCsv()}
                disabled={filteredItems.length === 0}
              >
                <Copy className="h-3 w-3" />
                Copy CSV ({filteredItems.length})
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                className="h-7 text-xs gap-1"
                onClick={handleDownloadCsv}
                disabled={filteredItems.length === 0}
              >
                <Download className="h-3 w-3" />
                Download .CSV
              </Button>
            </div>
          </div>
        </CardContent>
      </Card>

      {/* Results Table */}
      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="text-sm flex flex-wrap items-center justify-between gap-2">
            <span>
              Ranked Swing Symbols ({filteredItems.length})
              <span className="ml-2 text-[11px] font-normal text-muted-foreground">
                Click any column header to sort ↑ / ↓
              </span>
            </span>
            <div className="flex items-center gap-1.5 text-xs font-normal text-muted-foreground">
              <span>Sort:</span>
              <select
                aria-label="Sort swing movers by"
                value={sortCol}
                onChange={(e) => {
                  const col = e.target.value as SortCol;
                  setSortCol(col);
                  setSortDir(col === "symbol" || col === "sector" ? "asc" : "desc");
                  setPageLimit(80);
                }}
                className="h-7 rounded border border-input bg-background px-2 text-xs text-foreground"
              >
                <option value="swing_score">Swing Score (Overall)</option>
                <option value="hist_repeat_pct">5Y Swing Repeat %</option>
                <option value="hist_pred_acc_pct">5Y Pred Accuracy %</option>
                <option value="med_5d_swing_pct">Weekly 5D Swing %</option>
                <option value="atr14_pct">Daily Move (ATR14 %)</option>
                <option value="med_range_pct">Typical Day Range %</option>
                <option value="pct_days_2pct">Big Days ≥ 2%</option>
                <option value="pct_days_3pct">Huge Days ≥ 3%</option>
                <option value="flip_rate_pct">Reversal / Flip Rate %</option>
                <option value="turnover_cr">Daily Turnover (₹ Cr)</option>
                <option value="price">Price (₹)</option>
                <option value="symbol">Symbol (A–Z)</option>
                <option value="sector">Sector (A–Z)</option>
              </select>
              <Button
                type="button"
                variant="outline"
                size="icon-sm"
                className="h-7 w-7"
                onClick={() => setSortDir((d) => (d === "desc" ? "asc" : "desc"))}
                title={`Currently sorting ${sortDir === "desc" ? "Highest first" : "Lowest first"} (click to flip)`}
              >
                {sortDir === "asc" ? <ArrowUp className="h-3.5 w-3.5" /> : <ArrowDown className="h-3.5 w-3.5" />}
              </Button>
            </div>
          </CardTitle>
        </CardHeader>

        <CardContent className="p-0">
          {loading && !data ? (
            <div className="py-12 text-center text-sm text-muted-foreground flex items-center justify-center gap-2">
              <Loader2 className="h-4 w-4 animate-spin" />
              Analyzing 1Y daily swing behavior across universe...
            </div>
          ) : !data && fetchError ? (
            <div className="py-12 text-center space-y-3 px-4">
              <p className="text-sm text-rose-500">{fetchError}</p>
              <Button size="sm" variant="outline" onClick={() => void loadData(true)}>
                Retry Scan
              </Button>
            </div>
          ) : filteredItems.length === 0 ? (
            <div className="py-10 text-center text-sm text-muted-foreground">
              No symbols match your current thresholds. Lower the filters or switch preset.
            </div>
          ) : (
            <div className="space-y-2">
            {fetchError && (
              <div className="mx-3 mt-2 flex flex-wrap items-center justify-between gap-2 rounded-md border border-rose-500/40 bg-rose-500/10 px-3 py-1.5 text-xs text-rose-700 dark:text-rose-300">
                <span>{fetchError} (showing last loaded scan)</span>
                <Button size="sm" variant="outline" className="h-6 px-2 text-[11px]" onClick={() => void loadData(true)}>
                  Retry
                </Button>
              </div>
            )}
            <div className="overflow-auto max-h-[68vh]">
              <Table className="min-w-[980px]">
                <TableHeader className="sticky top-0 z-20 bg-card">
                  <TableRow className="text-[11px] select-none">
                    <TableHead className="w-10">#</TableHead>
                    <TableHead>
                      <button
                        type="button"
                        onClick={() => handleColumnSort("symbol")}
                        className="inline-flex items-center gap-1 font-medium hover:text-foreground cursor-pointer"
                      >
                        Symbol {renderSortIcon("symbol")}
                      </button>
                    </TableHead>
                    <TableHead>
                      <button
                        type="button"
                        onClick={() => handleColumnSort("sector")}
                        className="inline-flex items-center gap-1 font-medium hover:text-foreground cursor-pointer"
                      >
                        Sector {renderSortIcon("sector")}
                      </button>
                    </TableHead>
                    <TableHead className="text-right">
                      <button
                        type="button"
                        onClick={() => handleColumnSort("price")}
                        className="inline-flex items-center justify-end gap-1 w-full font-medium hover:text-foreground cursor-pointer"
                      >
                        Price {renderSortIcon("price")}
                      </button>
                    </TableHead>
                    <TableHead className="text-right" title="14-day Average True Range %: expected normal daily move">
                      <button
                        type="button"
                        onClick={() => handleColumnSort("atr14_pct")}
                        className="inline-flex items-center justify-end gap-1 w-full font-medium hover:text-foreground cursor-pointer"
                      >
                        Daily (ATR%) {renderSortIcon("atr14_pct")}
                      </button>
                    </TableHead>
                    <TableHead className="text-right" title="Median intraday High-to-Low range %">
                      <button
                        type="button"
                        onClick={() => handleColumnSort("med_range_pct")}
                        className="inline-flex items-center justify-end gap-1 w-full font-medium hover:text-foreground cursor-pointer"
                      >
                        Typ. Day {renderSortIcon("med_range_pct")}
                      </button>
                    </TableHead>
                    <TableHead className="text-right" title="Median 5-day price swing % (typical 1-week move)">
                      <button
                        type="button"
                        onClick={() => handleColumnSort("med_5d_swing_pct")}
                        className="inline-flex items-center justify-end gap-1 w-full font-medium hover:text-foreground cursor-pointer"
                      >
                        Weekly (5D) {renderSortIcon("med_5d_swing_pct")}
                      </button>
                    </TableHead>
                    <TableHead className="text-right" title="Percentage of days in the past year that moved 2% or more">
                      <button
                        type="button"
                        onClick={() => handleColumnSort("pct_days_2pct")}
                        className="inline-flex items-center justify-end gap-1 w-full font-medium hover:text-foreground cursor-pointer"
                      >
                        Days ≥2% {renderSortIcon("pct_days_2pct")}
                      </button>
                    </TableHead>
                    <TableHead className="text-right" title="Percentage of days in the past year that moved 3% or more">
                      <button
                        type="button"
                        onClick={() => handleColumnSort("pct_days_3pct")}
                        className="inline-flex items-center justify-end gap-1 w-full font-medium hover:text-foreground cursor-pointer"
                      >
                        Days ≥3% {renderSortIcon("pct_days_3pct")}
                      </button>
                    </TableHead>
                    <TableHead className="text-right" title="Reversal %: how often close flips opposite to yesterday (high = choppy, low = trending)">
                      <button
                        type="button"
                        onClick={() => handleColumnSort("flip_rate_pct")}
                        className="inline-flex items-center justify-end gap-1 w-full font-medium hover:text-foreground cursor-pointer"
                      >
                        Reversal % {renderSortIcon("flip_rate_pct")}
                      </button>
                    </TableHead>
                    <TableHead className="text-right" title="Average daily value traded in ₹ Crores">
                      <button
                        type="button"
                        onClick={() => handleColumnSort("turnover_cr")}
                        className="inline-flex items-center justify-end gap-1 w-full font-medium hover:text-foreground cursor-pointer"
                      >
                        Turnover (Cr) {renderSortIcon("turnover_cr")}
                      </button>
                    </TableHead>
                    <TableHead className="text-right" title="Overall Swing Score combining ATR, 5D move & big-day frequency">
                      <button
                        type="button"
                        onClick={() => handleColumnSort("swing_score")}
                        className="inline-flex items-center justify-end gap-1 w-full font-medium hover:text-foreground cursor-pointer"
                      >
                        Score {renderSortIcon("swing_score")}
                      </button>
                    </TableHead>
                    <TableHead title="Tags: SWING = fast mover, LIQ = ₹50+ Cr/day, CHOP = flips often">Profile</TableHead>
                    <TableHead
                      className="text-right"
                      title="5Y Weekly Repeatability: % of all historical 5-day weeks over up to 5 years that matched at least 75% of this stock's current weekly swing pace (and 5Y Median Weekly Swing %)"
                    >
                      <button
                        type="button"
                        onClick={() => handleColumnSort("hist_repeat_pct")}
                        className="inline-flex items-center justify-end gap-1 w-full font-medium hover:text-foreground cursor-pointer"
                      >
                        5Y Repeat % {renderSortIcon("hist_repeat_pct")}
                      </button>
                    </TableHead>
                    <TableHead
                      className="text-right"
                      title="Zero-Lookahead Historical Accuracy %: how accurately 20-day swing direction & targets held across historical checkpoints over up to 5 years"
                    >
                      <button
                        type="button"
                        onClick={() => handleColumnSort("hist_pred_acc_pct")}
                        className="inline-flex items-center justify-end gap-1 w-full font-medium hover:text-foreground cursor-pointer"
                      >
                        Hist. Acc % {renderSortIcon("hist_pred_acc_pct")}
                      </button>
                    </TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {filteredItems.slice(0, pageLimit).map((it, idx) => {
                    const fmtMove = (pct: number) => {
                      const val = (it.price * pct) / 100;
                      return val >= 100 ? Math.round(val).toLocaleString("en-IN") : val.toFixed(1);
                    };
                    const atrRs = fmtMove(it.atr14_pct);
                    const atrStop15 = fmtMove(it.atr14_pct * 1.5);
                    const atrStop20 = fmtMove(it.atr14_pct * 2.0);
                    const dayRngRs = fmtMove(it.med_range_pct);
                    const w5Rs = fmtMove(it.med_5d_swing_pct);
                    const mv2Rs = fmtMove(2.0);
                    const mv3Rs = fmtMove(3.0);
                    const daysAnalyzed = it.bars || 250;
                    const days2Count = Math.round((daysAnalyzed * it.pct_days_2pct) / 100);
                    const days3Count = Math.round((daysAnalyzed * it.pct_days_3pct) / 100);

                    return (
                      <TableRow key={it.symbol} className="text-xs">
                        <TableCell className="font-mono text-muted-foreground">{idx + 1}</TableCell>
                        <TableCell className="font-mono font-semibold sticky left-0 z-10 bg-card">
                          <Link
                            href={`/universes/swing-history?symbol=${encodeURIComponent(it.symbol)}`}
                            className="text-primary hover:underline"
                            title={`Open full-page 1Y / 2Y / 3Y / 5Y ZigZag Swings, Low/Top & Proof for ${it.symbol}`}
                          >
                            {it.symbol}
                          </Link>
                        </TableCell>
                        <TableCell className="text-muted-foreground max-w-[140px] truncate" title={it.sector || undefined}>
                          {it.sector || "—"}
                        </TableCell>
                        <TableCell className="text-right font-mono tabular-nums">
                          {Number.isFinite(it.price) ? `₹${it.price.toFixed(2)}` : "—"}
                        </TableCell>
                        <TableCell
                          className="text-right font-mono font-medium text-amber-500 cursor-help whitespace-nowrap"
                          title={`Daily ATR14: ${it.symbol} moves an average of ${it.atr14_pct.toFixed(2)}% (~₹${atrRs}/day) over the last 14 sessions.\nRecommended swing SL room (1.5×–2× ATR): ₹${atrStop15}–₹${atrStop20} below entry so normal daily noise won't stop you out.`}
                        >
                          {it.atr14_pct.toFixed(2)}%{" "}
                          <span className="text-[11px] font-normal text-muted-foreground">(₹{atrRs})</span>
                        </TableCell>
                        <TableCell
                          className="text-right font-mono cursor-help whitespace-nowrap"
                          title={`Typical Intraday Spread: Over the past ${daysAnalyzed} trading days, ${it.symbol}'s median High-to-Low daily range was ${it.med_range_pct.toFixed(2)}% (~₹${dayRngRs} from day low to day high).`}
                        >
                          {it.med_range_pct.toFixed(2)}%{" "}
                          <span className="text-[11px] text-muted-foreground">(₹{dayRngRs})</span>
                        </TableCell>
                        <TableCell
                          className="text-right font-mono font-semibold cursor-help whitespace-nowrap"
                          title={`Typical 5-Day Swing: Over any normal 5-trading-day week, ${it.symbol} spans ${it.med_5d_swing_pct.toFixed(2)}% (~₹${w5Rs}) from weekly low to high — useful for sizing 1-week profit targets.`}
                        >
                          {it.med_5d_swing_pct.toFixed(2)}%{" "}
                          <span className="text-[11px] font-normal text-muted-foreground">(₹{w5Rs})</span>
                        </TableCell>
                        <TableCell
                          className="text-right font-mono cursor-help whitespace-nowrap"
                          title={`Big Move Frequency (≥2%): On ${it.pct_days_2pct.toFixed(1)}% of days (~${days2Count} out of ${daysAnalyzed} sessions), ${it.symbol} closed up or down by at least 2% (≥₹${mv2Rs}).`}
                        >
                          {it.pct_days_2pct.toFixed(1)}%{" "}
                          <span className="text-[11px] text-muted-foreground">(≥₹{mv2Rs})</span>
                        </TableCell>
                        <TableCell
                          className="text-right font-mono cursor-help whitespace-nowrap"
                          title={`Huge Move Frequency (≥3%): On ${it.pct_days_3pct.toFixed(1)}% of days (~${days3Count} out of ${daysAnalyzed} sessions), ${it.symbol} closed up or down by at least 3% (≥₹${mv3Rs}).`}
                        >
                          {it.pct_days_3pct.toFixed(1)}%{" "}
                          <span className="text-[11px] text-muted-foreground">(≥₹{mv3Rs})</span>
                        </TableCell>
                        <TableCell
                          className={`text-right font-mono cursor-help ${
                            it.flip_rate_pct >= 55 ? "text-rose-500 font-semibold" : ""
                          }`}
                          title={`Reversal / Flip Rate (${it.flip_rate_pct.toFixed(1)}%): When ${it.symbol} moves ≥1% in a day, the next ≥1% day reverses direction ${it.flip_rate_pct.toFixed(1)}% of the time.\n• <46% = smooth multi-day trends\n• 46%–51% = balanced\n• ≥52% = choppy whipsaw (better for buying dips / selling spikes)`}
                        >
                          {it.flip_rate_pct.toFixed(1)}%
                        </TableCell>
                        <TableCell
                          className="text-right font-mono text-muted-foreground cursor-help"
                          title={`20-Day Average Daily Turnover: ₹${it.turnover_cr.toFixed(1)} Crore traded per day.\n${
                            it.turnover_cr >= 50
                              ? "High liquidity (≥₹50 Cr/day): large orders fill smoothly with minimal slippage."
                              : it.turnover_cr >= 10
                                ? "Moderate liquidity (₹10–50 Cr/day): stick to moderate position sizes."
                                : "Low liquidity (<₹10 Cr/day): wider bid-ask spreads and higher slippage risk."
                          }`}
                        >
                          ₹{it.turnover_cr.toFixed(1)}
                        </TableCell>
                        <TableCell
                          className="text-right font-mono font-bold text-primary cursor-help"
                          title={`Overall Swing Score (${it.swing_score.toFixed(1)}): Weighted combination of Daily ATR (${it.atr14_pct.toFixed(2)}%), Typical Day Range (${it.med_range_pct.toFixed(2)}%), Weekly 5D Swing (${it.med_5d_swing_pct.toFixed(2)}%), and Days ≥3% (${it.pct_days_3pct.toFixed(1)}%). Scores ≥22 earn the SWING badge.`}
                        >
                          {it.swing_score.toFixed(1)}
                        </TableCell>
                        <TableCell>
                          <div className="flex flex-wrap gap-1">
                            {it.tags.includes("HIGH_SWING") && (
                              <Badge
                                variant="outline"
                                className="text-[10px] border-amber-500/40 text-amber-500 px-1 py-0 cursor-help"
                                title="SWING: High volatility mover (Score ≥ 22 or 5-day swing ≥ 9.5%)."
                              >
                                SWING
                              </Badge>
                            )}
                            {it.tags.includes("WHIPSAW") && (
                              <Badge
                                variant="outline"
                                className="text-[10px] border-rose-500/40 text-rose-500 px-1 py-0 cursor-help"
                                title="CHOP: Frequent reversals (Reversal ≥ 52% and ≥35% days move ≥2%) — avoid chasing breakouts; trade bounces."
                              >
                                CHOP
                              </Badge>
                            )}
                            {it.tags.includes("LIQUID_SWINGER") && (
                              <Badge
                                variant="outline"
                                className="text-[10px] border-emerald-500/40 text-emerald-500 px-1 py-0 cursor-help"
                                title="LIQ: High liquidity (₹50+ Cr/day traded) paired with active ≥2% daily swings."
                              >
                                LIQ
                              </Badge>
                            )}
                          </div>
                        </TableCell>
                        <TableCell className="text-right font-mono cursor-help whitespace-nowrap">
                          {(() => {
                            const rep = it.hist_repeat_pct ?? 0;
                            const med5y = it.hist_5y_med_5d_pct ?? it.med_5d_swing_pct;
                            const yrs = it.hist_years ?? 1;
                            const wks = it.hist_weeks ?? Math.round((it.bars || 250) / 5);
                            const pace = it.hist_pace_target_pct ?? Math.max(5, Number((it.med_5d_swing_pct * 0.75).toFixed(1)));
                            const colorCls =
                              rep >= 60
                                ? "text-emerald-500 font-semibold"
                                : rep >= 45
                                  ? "text-amber-500 font-medium"
                                  : "text-muted-foreground";
                            return (
                              <Link
                                href={`/universes/swing-history?symbol=${encodeURIComponent(it.symbol)}`}
                                className="hover:underline"
                                title={`${yrs}Y Weekly Consistency (${wks} calendar weeks):\n• ${rep.toFixed(1)}% of weeks over ${yrs} years swung ≥${pace}% (~₹${fmtMove(pace)}).\n• ${yrs}Y Median Week Swing: ${med5y.toFixed(2)}% (~₹${fmtMove(med5y)}) vs 1Y ${it.med_5d_swing_pct.toFixed(2)}%.\n• Weeks hitting ≥5%: ${(it.hist_hit_5pct ?? 0).toFixed(1)}%.\nClick to open full ${yrs}Y ZigZag & Proof →`}
                              >
                                <span className={colorCls}>{rep.toFixed(1)}%</span>{" "}
                                <span className="text-[11px] text-muted-foreground">({med5y.toFixed(1)}%)</span>
                              </Link>
                            );
                          })()}
                        </TableCell>
                        <TableCell className="text-right font-mono cursor-help whitespace-nowrap">
                          {(() => {
                            const acc = it.hist_pred_acc_pct ?? 0;
                            const tests = it.hist_pred_tests ?? 0;
                            const yrs = it.hist_years ?? 1;
                            const accCls =
                              acc >= 70
                                ? "text-emerald-500 font-semibold"
                                : acc >= 58
                                  ? "text-amber-500 font-medium"
                                  : "text-rose-400";
                            return (
                              <Link
                                href={`/universes/swing-history?symbol=${encodeURIComponent(it.symbol)}`}
                                className="hover:underline"
                                title={`Historical 20D Swing Prediction Accuracy (${acc.toFixed(1)}% across ${tests} zero-lookahead tests over ${yrs}Y):\nEvaluated strictly using causal trailing RSI/SMA/ATR & S/R zones at every checkpoint without looking forward.\nClick to inspect exact test dates & LightGBM v2 proof →`}
                              >
                                <span className={accCls}>{acc.toFixed(1)}%</span>{" "}
                                <span className="text-[11px] text-muted-foreground">({tests}t)</span>
                              </Link>
                            );
                          })()}
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </div>
            {filteredItems.length > pageLimit && (
              <div className="py-3 flex justify-center">
                <Button type="button" variant="outline" size="sm" onClick={() => setPageLimit((v) => v + 80)}>
                  Show More ({filteredItems.length - pageLimit} remaining)
                </Button>
              </div>
            )}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
