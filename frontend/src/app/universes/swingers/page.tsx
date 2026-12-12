"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { getSwingMovers } from "@/lib/api";
import { useUniverseStore } from "@/lib/store";
import { UniversePicker } from "@/components/UniversePicker";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { errorMessage } from "@/lib/utils";
import { toast } from "sonner";
import {
  Activity,
  BookmarkPlus,
  CandlestickChart,
  Copy,
  Download,
  Flame,
  Layers,
  Loader2,
  Radar,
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
  | "swing_score"
  | "atr14_pct"
  | "med_range_pct"
  | "med_5d_swing_pct"
  | "pct_days_2pct"
  | "pct_days_3pct"
  | "flip_rate_pct"
  | "turnover_cr";

export default function SwingMoversPage() {
  const { saveCsvUniverse } = useUniverseStore();

  const [universe, setUniverse] = useState<string>("all_csv_sectors");
  const [preset, setPreset] = useState<"all" | "liquid" | "whipsaw">("all");
  const [sortBy, setSortBy] = useState<SortCol>("swing_score");
  const [minTurnoverCr, setMinTurnoverCr] = useState<string>("0");
  const [minDays2Pct, setMinDays2Pct] = useState<string>("0");
  const [minAtrPct, setMinAtrPct] = useState<string>("0");
  const [minFlipRate, setMinFlipRate] = useState<string>("0");
  const [query, setQuery] = useState<string>("");
  const [customListName, setCustomListName] = useState<string>("High Swingers");

  const [data, setData] = useState<SwingMoversResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [savingList, setSavingList] = useState<boolean>(false);

  const loadData = useCallback(
    async (forceRefresh = false) => {
      setLoading(true);
      try {
        const res = (await getSwingMovers({
          universe,
          preset,
          sort_by: sortBy,
          min_turnover_cr: Number(minTurnoverCr) || 0,
          min_days_2pct: Number(minDays2Pct) || 0,
          min_atr_pct: Number(minAtrPct) || 0,
          min_flip_rate: Number(minFlipRate) || 0,
          limit: 150,
          force_refresh: forceRefresh,
        })) as SwingMoversResponse;
        setData(res);
      } catch (e) {
        toast.error(errorMessage(e, "Failed to analyze high-swinging symbols"));
      } finally {
        setLoading(false);
      }
    },
    [universe, preset, sortBy, minTurnoverCr, minDays2Pct, minAtrPct, minFlipRate],
  );

  useEffect(() => {
    void loadData(false);
  }, [loadData]);

  const filteredItems = useMemo(() => {
    const items = data?.items || [];
    const q = query.trim().toUpperCase();
    if (!q) return items;
    return items.filter(
      (it) => it.symbol.includes(q) || (it.sector || "").toUpperCase().includes(q),
    );
  }, [data, query]);

  const activeCsvText = useMemo(() => {
    if (filteredItems.length > 0) {
      return filteredItems.map((it) => it.symbol).join(",");
    }
    return data?.csv_presets?.filtered_csv || "";
  }, [filteredItems, data]);

  const handlePresetClick = (nextPreset: "all" | "liquid" | "whipsaw") => {
    setPreset(nextPreset);
    if (nextPreset === "liquid") {
      setSortBy("swing_score");
      setCustomListName("Liquid High Swingers");
    } else if (nextPreset === "whipsaw") {
      setSortBy("flip_rate_pct");
      setCustomListName("Choppy Whipsaw List");
    } else {
      setSortBy("swing_score");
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
      "Symbol,Sector,Price,ATR14_Pct,Med_Day_Range_Pct,Med_5D_Swing_Pct,Days_GE_2Pct,Days_GE_3Pct,Flip_Rate_Pct,Avg_Turnover_Cr,Swing_Score";
    const rows = filteredItems.map(
      (it) =>
        `${it.symbol},"${it.sector || ""}",${it.price},${it.atr14_pct},${it.med_range_pct},${it.med_5d_swing_pct},${it.pct_days_2pct},${it.pct_days_3pct},${it.flip_rate_pct},${it.turnover_cr},${it.swing_score}`,
    );
    const blob = new Blob([[header, ...rows].join("\n")], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `swing_movers_${universe}_${preset}.csv`;
    a.click();
    URL.revokeObjectURL(url);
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
    <div className="p-4 sm:p-6 space-y-5 max-w-[1440px] mx-auto">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-xl sm:text-2xl font-bold tracking-tight flex items-center gap-2">
              <Flame className="h-6 w-6 text-amber-500" />
              High-Frequency Swing &amp; Volatility Screener
            </h1>
            <Badge variant="outline" className="font-mono text-[11px]">
              1Y Daily Behavior · {data?.total_universe_analyzed ?? 619} Stocks Analyzed
            </Badge>
          </div>
          <p className="text-xs sm:text-sm text-muted-foreground mt-0.5">
            Find stocks that swing big or flip direction too often across your 619-symbol CSV list (ATR14%, 5D swing width, ≥2%/≥3% move days &amp; whipsaw rate).
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Link
            href="/universes"
            className={buttonVariants({ variant: "outline", size: "sm", className: "h-8 text-xs gap-1.5" })}
          >
            <Layers className="h-3.5 w-3.5" />
            15 Sector CSVs
          </Link>
          <Link
            href="/predictor?tab=setups"
            className={buttonVariants({ variant: "outline", size: "sm", className: "h-8 text-xs gap-1.5" })}
          >
            <Radar className="h-3.5 w-3.5" />
            Move Predictor
          </Link>
        </div>
      </div>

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
            <div className="text-[11px] uppercase tracking-wider text-muted-foreground">High-Swing Stocks</div>
            <div className="text-2xl font-bold font-mono text-amber-500 mt-0.5">
              {data?.summary?.high_swing_count ?? "—"}
            </div>
            <div className="text-[11px] text-muted-foreground mt-0.5">Swing Score ≥ 22 or 5D ≥ 9.5%</div>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="p-3.5">
            <div className="text-[11px] uppercase tracking-wider text-muted-foreground">Liquid Swingers</div>
            <div className="text-2xl font-bold font-mono text-emerald-500 mt-0.5">
              {data?.summary?.liquid_swinger_count ?? "—"}
            </div>
            <div className="text-[11px] text-muted-foreground mt-0.5">Avg Turnover ≥ ₹50 Cr/day</div>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="p-3.5">
            <div className="text-[11px] uppercase tracking-wider text-muted-foreground">Choppy / Whipsaw</div>
            <div className="text-2xl font-bold font-mono text-rose-500 mt-0.5">
              {data?.summary?.whipsaw_count ?? "—"}
            </div>
            <div className="text-[11px] text-muted-foreground mt-0.5">Flip ≥ 52% &amp; ≥2% days ≥ 35%</div>
          </CardContent>
        </Card>
      </div>

      {/* Controls & Filters */}
      <Card>
        <CardHeader className="pb-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-xs font-medium text-muted-foreground">Universe:</span>
              <UniversePicker
                variant="select"
                value={universe}
                onChange={(slug) => setUniverse(slug)}
                showUploadButton={false}
              />
              <Button
                type="button"
                size="sm"
                variant={universe === "all_csv_sectors" ? "default" : "outline"}
                className="h-7 text-xs"
                onClick={() => setUniverse("all_csv_sectors")}
              >
                All 619 CSV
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
                className="h-7 w-44 text-xs"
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
            <span>Ranked Swing Symbols ({filteredItems.length})</span>
            <div className="flex items-center gap-1.5 text-xs font-normal text-muted-foreground">
              <span>Sort by:</span>
              <select
                aria-label="Sort swing movers by"
                value={sortBy}
                onChange={(e) => setSortBy(e.target.value as SortCol)}
                className="h-7 rounded border border-input bg-background px-2 text-xs text-foreground"
              >
                <option value="swing_score">Swing Score (Overall)</option>
                <option value="med_5d_swing_pct">Median 5D Swing %</option>
                <option value="med_range_pct">Median Daily Range %</option>
                <option value="atr14_pct">ATR14 %</option>
                <option value="pct_days_2pct">% Days ≥ 2%</option>
                <option value="pct_days_3pct">% Days ≥ 3%</option>
                <option value="flip_rate_pct">Flip / Whipsaw Rate %</option>
                <option value="turnover_cr">Turnover (₹ Cr/day)</option>
              </select>
            </div>
          </CardTitle>
        </CardHeader>

        <CardContent className="p-0">
          {loading && !data ? (
            <div className="py-12 text-center text-sm text-muted-foreground flex items-center justify-center gap-2">
              <Loader2 className="h-4 w-4 animate-spin" />
              Analyzing 1Y daily swing behavior across universe...
            </div>
          ) : filteredItems.length === 0 ? (
            <div className="py-10 text-center text-sm text-muted-foreground">
              No symbols match your current thresholds. Lower the filters or switch preset.
            </div>
          ) : (
            <div className="overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow className="text-[11px]">
                    <TableHead className="w-10">#</TableHead>
                    <TableHead>Symbol</TableHead>
                    <TableHead>Sector</TableHead>
                    <TableHead className="text-right">Price</TableHead>
                    <TableHead className="text-right">ATR14 %</TableHead>
                    <TableHead className="text-right">Med Day Rng</TableHead>
                    <TableHead className="text-right">Med 5D Swing</TableHead>
                    <TableHead className="text-right">Days ≥ 2%</TableHead>
                    <TableHead className="text-right">Days ≥ 3%</TableHead>
                    <TableHead className="text-right">Flip Rate</TableHead>
                    <TableHead className="text-right">Vol (Cr)</TableHead>
                    <TableHead className="text-right">Score</TableHead>
                    <TableHead>Profile</TableHead>
                    <TableHead className="text-right">Inspect</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {filteredItems.map((it, idx) => (
                    <TableRow key={it.symbol} className="text-xs">
                      <TableCell className="font-mono text-muted-foreground">{idx + 1}</TableCell>
                      <TableCell className="font-mono font-semibold">
                        <Link
                          href={`/predictor?symbol=${encodeURIComponent(it.symbol)}`}
                          className="hover:text-primary hover:underline"
                        >
                          {it.symbol}
                        </Link>
                      </TableCell>
                      <TableCell className="text-muted-foreground max-w-[140px] truncate">
                        {it.sector || "—"}
                      </TableCell>
                      <TableCell className="text-right font-mono">₹{it.price.toFixed(2)}</TableCell>
                      <TableCell className="text-right font-mono font-medium text-amber-500">
                        {it.atr14_pct.toFixed(2)}%
                      </TableCell>
                      <TableCell className="text-right font-mono">{it.med_range_pct.toFixed(2)}%</TableCell>
                      <TableCell className="text-right font-mono font-semibold">
                        {it.med_5d_swing_pct.toFixed(2)}%
                      </TableCell>
                      <TableCell className="text-right font-mono">{it.pct_days_2pct.toFixed(1)}%</TableCell>
                      <TableCell className="text-right font-mono">{it.pct_days_3pct.toFixed(1)}%</TableCell>
                      <TableCell
                        className={`text-right font-mono ${
                          it.flip_rate_pct >= 55 ? "text-rose-500 font-semibold" : ""
                        }`}
                      >
                        {it.flip_rate_pct.toFixed(1)}%
                      </TableCell>
                      <TableCell className="text-right font-mono text-muted-foreground">
                        ₹{it.turnover_cr.toFixed(1)}
                      </TableCell>
                      <TableCell className="text-right font-mono font-bold text-primary">
                        {it.swing_score.toFixed(1)}
                      </TableCell>
                      <TableCell>
                        <div className="flex flex-wrap gap-1">
                          {it.tags.includes("HIGH_SWING") && (
                            <Badge variant="outline" className="text-[10px] border-amber-500/40 text-amber-500 px-1 py-0">
                              SWING
                            </Badge>
                          )}
                          {it.tags.includes("WHIPSAW") && (
                            <Badge variant="outline" className="text-[10px] border-rose-500/40 text-rose-500 px-1 py-0">
                              CHOP
                            </Badge>
                          )}
                          {it.tags.includes("LIQUID_SWINGER") && (
                            <Badge variant="outline" className="text-[10px] border-emerald-500/40 text-emerald-500 px-1 py-0">
                              LIQ
                            </Badge>
                          )}
                        </div>
                      </TableCell>
                      <TableCell className="text-right">
                        <div className="inline-flex items-center gap-1">
                          <Link
                            href={`/predictor?symbol=${encodeURIComponent(it.symbol)}`}
                            className="rounded border px-1.5 py-0.5 text-[11px] hover:bg-muted inline-flex items-center gap-1"
                            title="Open 5D/10D/20D Predictor"
                          >
                            <Radar className="h-3 w-3" />
                          </Link>
                          <Link
                            href={`/charts?ticker=${encodeURIComponent(it.symbol)}`}
                            className="rounded border px-1.5 py-0.5 text-[11px] hover:bg-muted inline-flex items-center gap-1"
                            title="Open Chart"
                          >
                            <CandlestickChart className="h-3 w-3" />
                          </Link>
                        </div>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
