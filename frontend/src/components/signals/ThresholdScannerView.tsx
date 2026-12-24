"use client";

import { useState } from "react";
import { startScan, openPaperTrade } from "@/lib/api";
import { useRecommendationWorkflowStore } from "@/lib/store";
import { CanonicalSignalBadge } from "@/components/signals/UnifiedSignalView";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button, buttonVariants } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { AlertTriangle, Loader2, Radar, TrendingUp, TrendingDown, Volume2, ArrowUpRight, FlaskConical, Radio, Flame } from "lucide-react";
import { HelpSection } from "@/components/HelpSection";
import { scannerHelp } from "@/lib/help-content";
import { NextStep } from "@/components/NextStep";
import { Sparkles } from "lucide-react";
import Link from "next/link";
import { toast } from "sonner";
import { errorMessage } from "@/lib/utils";
import { iconBadge, infoSubtle } from "@/lib/status-colors";

// One gap hit (backend/scanner.py scan_gaps).
type GapResult = {
  ticker: string;
  symbol: string;
  price: number;
  gap_pct: number;
  direction: "UP" | "DOWN";
  prev_close: number;
  open: number;
  filled: boolean;
};

// One volume spike (backend/scanner.py scan_volume_spikes).
type VolumeSpikeResult = {
  ticker: string;
  symbol: string;
  price: number;
  change_pct: number;
  volume: number;
  avg_volume: number;
  volume_ratio: number;
  direction: "BULLISH" | "BEARISH";
};

// One N-day-high breakout (backend/scanner.py scan_breakouts).
type BreakoutResult = {
  ticker: string;
  symbol: string;
  price: number;
  breakout_level: number;
  breakout_pct: number;
  lookback_days: number;
  volume_ratio: number;
  volume_confirmed: boolean;
};

// POST /api/scanner/run (backend/scanner.py run_scan). A strategy's key is
// present only when that strategy was requested.
type ScanResponse = {
  universe: string;
  total_stocks: number;
  scanned: number;
  results: {
    gap?: GapResult[];
    volume?: VolumeSpikeResult[];
    breakout?: BreakoutResult[];
  };
};

export function ThresholdScannerView() {
  const workflow = useRecommendationWorkflowStore();
  const universe = workflow.universe || "nifty100_plus_csv";
  const [gapThreshold, setGapThreshold] = useState(2);
  const [volumeMultiplier, setVolumeMultiplier] = useState(2);
  const [breakoutLookback, setBreakoutLookback] = useState(20);
  const [status, setStatus] = useState<"idle" | "running" | "done">("idle");
  const [logs, setLogs] = useState<string[]>([]);
  const [scanError, setScanError] = useState<string | null>(null);
  const [paperBusyTicker, setPaperBusyTicker] = useState<string | null>(null);
  const [results, setResults] = useState<ScanResponse | null>(null);
  const [scanTab, setScanTab] = useState<"gap" | "volume" | "breakout">("gap");
  const [gapFilter, setGapFilter] = useState<"all" | "up" | "down">("all");

  const handleOpenPaper = async (payload: Parameters<typeof openPaperTrade>[0]) => {
    if (paperBusyTicker) return;
    setPaperBusyTicker(payload.ticker);
    try {
      await openPaperTrade(payload);
      toast.success(`Opened paper trade for ${payload.ticker}`);
    } catch (e) {
      toast.error(errorMessage(e, "Failed to open paper trade"));
    } finally {
      setPaperBusyTicker(null);
    }
  };

  const handleScan = async () => {
    if (!Number.isFinite(gapThreshold) || gapThreshold <= 0) {
      setScanError("Gap % threshold must be greater than 0.");
      return;
    }
    if (!Number.isFinite(volumeMultiplier) || volumeMultiplier <= 0) {
      setScanError("Volume multiplier must be greater than 0.");
      return;
    }
    if (!Number.isFinite(breakoutLookback) || breakoutLookback < 1) {
      setScanError("Breakout lookback days must be at least 1.");
      return;
    }
    setScanError(null);
    setGapFilter("all");
    setStatus("running");
    setLogs(["Scanning... this takes 3-10 seconds depending on the universe size."]);
    setResults(null);

    try {
      const res = (await startScan({
        universe,
        strategies: ["gap", "volume", "breakout"],
        gap_threshold: gapThreshold,
        volume_multiplier: volumeMultiplier,
        breakout_lookback: breakoutLookback,
      })) as ScanResponse;

      if (res && res.results) {
        setResults(res);
        const g = res.results.gap?.length || 0;
        const v = res.results.volume?.length || 0;
        const b = res.results.breakout?.length || 0;
        setScanTab(g > 0 ? "gap" : v > 0 ? "volume" : b > 0 ? "breakout" : "gap");
        setLogs([`Scan complete! Found: ${g} gaps, ${v} volume spikes, ${b} breakouts out of ${res.scanned} stocks.`]);
        setStatus("done");
      } else {
        setScanError("Scan returned no results. Check that the backend scanner is running.");
        setLogs([]);
        setStatus("done");
      }
    } catch (e) {
      const msg = errorMessage(e, "Threshold scan failed");
      setScanError(msg);
      setLogs([]);
      setStatus("done");
    }
  };

  const allGaps = results?.results?.gap || [];
  const gapUpCount = allGaps.filter((g) => g.direction === "UP").length;
  const gapDownCount = allGaps.filter((g) => g.direction === "DOWN").length;
  const volumeResults = results?.results?.volume || [];
  const breakoutResults = results?.results?.breakout || [];

  const gapResults = allGaps.filter((g) =>
    gapFilter === "all" ? true : gapFilter === "up" ? g.direction === "UP" : g.direction === "DOWN"
  );

  return (
    <div className="p-6 space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
        <div>
          <h1 className="text-2xl font-bold">Custom Threshold Scanner</h1>
          <p className="text-sm text-muted-foreground">
            Fine-tune raw Gap %, Volume multiplier, or Breakout lookback days across NIFTY 100 + your CSV list
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Link
            href="/universes/swingers"
            className={buttonVariants({ variant: "outline", size: "sm", className: "gap-1.5 text-xs border-amber-500/40 text-amber-500 hover:bg-amber-500/10" })}
          >
            <Flame className="h-3.5 w-3.5" />
            High-Swing Screener
          </Link>
          <Link
            href="/recommendations"
            className={buttonVariants({ variant: "outline", size: "sm", className: "gap-1.5 text-xs" })}
          >
            <Radio className="h-3.5 w-3.5 text-emerald-500" />
            Unified Live Signals
          </Link>
        </div>
      </div>

      {/* Config */}
      <Card>
        <CardContent className="p-4">
          <div className="flex gap-3 items-end flex-wrap">
            <div className="pb-1">
              <label className="text-xs text-muted-foreground mb-1 block">Active Scope</label>
              <Badge variant="outline" className="h-8 px-2.5 text-xs font-mono">
                {universe}
              </Badge>
            </div>
            <div className="w-28">
              <label htmlFor="scanner-gap-pct" className="text-xs text-muted-foreground mb-1 block">Gap %</label>
              <Input
                id="scanner-gap-pct"
                aria-label="Minimum gap percentage"
                type="number"
                value={gapThreshold}
                onChange={(e) => setGapThreshold(Number(e.target.value))}
                disabled={status === "running"}
              />
            </div>
            <div className="w-28">
              <label htmlFor="scanner-vol-mult" className="text-xs text-muted-foreground mb-1 block">Vol Multiplier</label>
              <Input
                id="scanner-vol-mult"
                aria-label="Volume multiplier threshold"
                type="number"
                value={volumeMultiplier}
                onChange={(e) => setVolumeMultiplier(Number(e.target.value))}
                disabled={status === "running"}
              />
            </div>
            <div className="w-28">
              <label htmlFor="scanner-breakout-days" className="text-xs text-muted-foreground mb-1 block">Breakout Days</label>
              <Input
                id="scanner-breakout-days"
                aria-label="Breakout lookback days"
                type="number"
                value={breakoutLookback}
                onChange={(e) => setBreakoutLookback(Number(e.target.value))}
                disabled={status === "running"}
              />
            </div>
            <Button onClick={handleScan} disabled={status === "running"}>
              {status === "running" ? (
                <><Loader2 className="h-4 w-4 animate-spin mr-2" />Scanning...</>
              ) : (
                <><Radar className="h-4 w-4 mr-2" />Run Scan</>
              )}
            </Button>
          </div>
        </CardContent>
      </Card>

      {status === "idle" && !results && (
        <Card>
          <CardContent className="p-8 text-center space-y-2">
            <Radar className="h-8 w-8 mx-auto text-primary/70" aria-hidden="true" />
            <p className="text-sm font-medium">Ready to scan {universe.toUpperCase()} for live setups</p>
            <p className="text-xs text-muted-foreground max-w-md mx-auto">
              Choose your universe and thresholds above, then click <strong>Run Scan</strong> to detect price gaps (&gt;{gapThreshold}%), unusual volume spikes ({volumeMultiplier}x+ avg), and {breakoutLookback}-day range breakouts.
            </p>
          </CardContent>
        </Card>
      )}

      {/* Error Banner */}
      {scanError && (
        <Card className="border-rose-500/40 bg-rose-500/[0.06]">
          <CardContent className="p-3 flex flex-wrap items-center justify-between gap-2 text-xs text-rose-700 dark:text-rose-300">
            <span className="flex items-center gap-1.5">
              <AlertTriangle className="h-4 w-4 shrink-0" />
              {scanError}
            </span>
            <Button size="sm" variant="outline" className="h-7 text-xs" onClick={() => void handleScan()} disabled={status === "running"}>
              Retry Scan
            </Button>
          </CardContent>
        </Card>
      )}

      {/* Progress / Status */}
      {logs.length > 0 && (
        <Card className={status === "running" ? infoSubtle() : ""}>
          <CardContent className="p-3">
            <div className="flex items-center gap-2 text-sm">
              {status === "running" && <Loader2 className="h-3 w-3 animate-spin text-blue-500" />}
              <span className={status === "running" ? "text-blue-600 dark:text-blue-400" : "text-muted-foreground"}>
                {logs[logs.length - 1]}
              </span>
            </div>
          </CardContent>
        </Card>
      )}

      {/* Results */}
      {results && (
        <>
          {/* Summary */}
          <div className="flex flex-wrap gap-2">
            <Badge variant="outline" className="px-3 py-1">
              Scanned: {results.scanned}/{results.total_stocks} stocks
            </Badge>
            <Badge variant="outline" className={`px-3 py-1 ${iconBadge("orange")} border border-orange-200 dark:border-orange-800`}>
              Gaps: {allGaps.length}
            </Badge>
            <Badge variant="outline" className={`px-3 py-1 ${iconBadge("info")} border border-blue-200 dark:border-blue-800`}>
              Volume Spikes: {volumeResults.length}
            </Badge>
            <Badge variant="outline" className={`px-3 py-1 ${iconBadge("purple")} border border-purple-200 dark:border-purple-800`}>
              Breakouts: {breakoutResults.length}
            </Badge>
          </div>

          <Tabs value={scanTab} onValueChange={(v) => setScanTab(v as "gap" | "volume" | "breakout")}>
            <TabsList className="flex-wrap h-auto">
              <TabsTrigger value="gap" className="gap-1">
                <ArrowUpRight className="h-3 w-3" /> Gap ({allGaps.length})
              </TabsTrigger>
              <TabsTrigger value="volume" className="gap-1">
                <Volume2 className="h-3 w-3" /> Volume ({volumeResults.length})
              </TabsTrigger>
              <TabsTrigger value="breakout" className="gap-1">
                <TrendingUp className="h-3 w-3" /> Breakout ({breakoutResults.length})
              </TabsTrigger>
            </TabsList>

            {/* Gap Scanner Results */}
            <TabsContent value="gap">
              <Card>
                <CardHeader className="pb-2">
                  <CardTitle className="text-sm flex items-center justify-between flex-wrap gap-2">
                    <span>Stocks with &gt;{gapThreshold}% gap from previous close</span>
                    <div className="flex gap-1">
                      <Button
                        size="sm"
                        variant={gapFilter === "all" ? "default" : "outline"}
                        className="h-7 text-xs"
                        onClick={() => setGapFilter("all")}
                      >
                        All ({allGaps.length})
                      </Button>
                      <Button
                        size="sm"
                        variant={gapFilter === "up" ? "default" : "outline"}
                        className={`h-7 text-xs ${gapFilter === "up" ? "" : "text-emerald-700 dark:text-emerald-400"}`}
                        onClick={() => setGapFilter("up")}
                      >
                        <TrendingUp className="h-3 w-3 mr-1" /> Gap Up ({gapUpCount})
                      </Button>
                      <Button
                        size="sm"
                        variant={gapFilter === "down" ? "default" : "outline"}
                        className={`h-7 text-xs ${gapFilter === "down" ? "" : "text-rose-700 dark:text-rose-400"}`}
                        onClick={() => setGapFilter("down")}
                      >
                        <TrendingDown className="h-3 w-3 mr-1" /> Gap Down ({gapDownCount})
                      </Button>
                    </div>
                  </CardTitle>
                </CardHeader>
                <CardContent className="p-0">
                  <div className="max-h-[420px] overflow-auto">
                    <Table className="min-w-[680px]">
                      <TableHeader className="sticky top-0 z-10 bg-card">
                        <TableRow>
                          <TableHead>Ticker</TableHead>
                          <TableHead>Direction</TableHead>
                          <TableHead className="text-right">Prev Close</TableHead>
                          <TableHead className="text-right">Open</TableHead>
                          <TableHead className="text-right">Gap %</TableHead>
                          <TableHead className="text-right">CMP</TableHead>
                          <TableHead>Gap Filled?</TableHead>
                          <TableHead></TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {gapResults.length === 0 ? (
                          <TableRow><TableCell colSpan={8} className="text-center py-8 text-muted-foreground">No gaps found</TableCell></TableRow>
                        ) : gapResults.map((r) => (
                          <TableRow key={r.ticker}>
                            <TableCell className="font-mono font-medium">{r.ticker}</TableCell>
                            <TableCell>
                              <CanonicalSignalBadge
                                direction={r.direction === "UP" ? "BUY" : "SELL"}
                                size="xs"
                              />
                            </TableCell>
                            <TableCell className="text-right font-mono tabular-nums">₹{r.prev_close}</TableCell>
                            <TableCell className="text-right font-mono tabular-nums">₹{r.open}</TableCell>
                            <TableCell className={`text-right font-mono tabular-nums font-semibold ${r.gap_pct > 0 ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600 dark:text-rose-400"}`}>
                              {r.gap_pct > 0 ? "+" : ""}{r.gap_pct}%
                            </TableCell>
                            <TableCell className="text-right font-mono tabular-nums">₹{r.price}</TableCell>
                            <TableCell>
                              <Badge variant="outline" className={r.filled ? iconBadge("caution") : iconBadge("bullish")}>
                                {r.filled ? "Filled" : "Open"}
                              </Badge>
                            </TableCell>
                            <TableCell className="text-right space-x-2 whitespace-nowrap">
                              <Button
                                type="button"
                                variant="ghost"
                                size="sm"
                                className="h-6 px-2 text-xs"
                                disabled={paperBusyTicker === r.ticker}
                                onClick={() => void handleOpenPaper({
                                  ticker: r.ticker,
                                  source: "scanner",
                                  strategy: "Gap Scanner",
                                  signal: r.direction === "UP" ? "BUY" : "SELL",
                                })}
                              >
                                <FlaskConical className="h-3 w-3 mr-1" /> Paper
                              </Button>
                              <Link href={`/analysis?ticker=${encodeURIComponent(r.ticker)}`} className="text-xs text-primary hover:underline">
                                Analyze
                              </Link>
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </div>
                </CardContent>
              </Card>
            </TabsContent>

            {/* Volume Spike Results */}
            <TabsContent value="volume">
              <Card>
                <CardHeader className="pb-2">
                  <CardTitle className="text-sm">
                    Stocks with volume &gt;{volumeMultiplier}x average
                  </CardTitle>
                </CardHeader>
                <CardContent className="p-0">
                  <div className="max-h-[420px] overflow-auto">
                    <Table className="min-w-[680px]">
                      <TableHeader className="sticky top-0 z-10 bg-card">
                        <TableRow>
                          <TableHead>Ticker</TableHead>
                          <TableHead>Direction</TableHead>
                          <TableHead className="text-right">Price</TableHead>
                          <TableHead className="text-right">Change %</TableHead>
                          <TableHead className="text-right">Volume</TableHead>
                          <TableHead className="text-right">Avg Volume</TableHead>
                          <TableHead className="text-right">Ratio</TableHead>
                          <TableHead></TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {volumeResults.length === 0 ? (
                          <TableRow><TableCell colSpan={8} className="text-center py-8 text-muted-foreground">No volume spikes found</TableCell></TableRow>
                        ) : volumeResults.map((r) => (
                          <TableRow key={r.ticker}>
                            <TableCell className="font-mono font-medium">{r.ticker}</TableCell>
                            <TableCell>
                              <CanonicalSignalBadge
                                direction={r.direction === "BULLISH" ? "BUY" : "SELL"}
                                size="xs"
                              />
                            </TableCell>
                            <TableCell className="text-right font-mono tabular-nums">₹{r.price}</TableCell>
                            <TableCell className={`text-right font-mono tabular-nums ${r.change_pct >= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600 dark:text-rose-400"}`}>
                              {r.change_pct >= 0 ? "+" : ""}{r.change_pct}%
                            </TableCell>
                            <TableCell className="text-right font-mono tabular-nums">
                              {r.volume > 0 ? `${(r.volume / 100000).toFixed(1)}L` : "—"}
                            </TableCell>
                            <TableCell className="text-right font-mono tabular-nums text-muted-foreground">
                              {r.avg_volume > 0 ? `${(r.avg_volume / 100000).toFixed(1)}L` : "—"}
                            </TableCell>
                            <TableCell className="text-right font-mono tabular-nums font-semibold text-blue-600 dark:text-blue-400">{r.volume_ratio}x</TableCell>
                            <TableCell className="text-right space-x-2 whitespace-nowrap">
                              <Button
                                type="button"
                                variant="ghost"
                                size="sm"
                                className="h-6 px-2 text-xs"
                                disabled={paperBusyTicker === r.ticker}
                                onClick={() => void handleOpenPaper({
                                  ticker: r.ticker,
                                  source: "scanner",
                                  strategy: "Volume Surge Scanner",
                                  signal: r.direction === "BULLISH" ? "BUY" : "SELL",
                                })}
                              >
                                <FlaskConical className="h-3 w-3 mr-1" /> Paper
                              </Button>
                              <Link href={`/analysis?ticker=${encodeURIComponent(r.ticker)}`} className="text-xs text-primary hover:underline">
                                Analyze
                              </Link>
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </div>
                </CardContent>
              </Card>
            </TabsContent>

            {/* Breakout Results */}
            <TabsContent value="breakout">
              <Card>
                <CardHeader className="pb-2">
                  <CardTitle className="text-sm">
                    Stocks breaking {breakoutLookback}-day high
                  </CardTitle>
                </CardHeader>
                <CardContent className="p-0">
                  <div className="max-h-[420px] overflow-auto">
                    <Table className="min-w-[640px]">
                      <TableHeader className="sticky top-0 z-10 bg-card">
                        <TableRow>
                          <TableHead>Ticker</TableHead>
                          <TableHead className="text-right">Price</TableHead>
                          <TableHead className="text-right">Breakout Level</TableHead>
                          <TableHead className="text-right">Above %</TableHead>
                          <TableHead className="text-right">Vol Ratio</TableHead>
                          <TableHead>Vol Confirmed</TableHead>
                          <TableHead></TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {breakoutResults.length === 0 ? (
                          <TableRow><TableCell colSpan={7} className="text-center py-8 text-muted-foreground">No breakouts found</TableCell></TableRow>
                        ) : breakoutResults.map((r) => (
                          <TableRow key={r.ticker}>
                            <TableCell className="font-mono font-medium">{r.ticker}</TableCell>
                            <TableCell className="text-right font-mono tabular-nums">₹{r.price}</TableCell>
                            <TableCell className="text-right font-mono tabular-nums text-muted-foreground">₹{r.breakout_level}</TableCell>
                            <TableCell className={`text-right font-mono tabular-nums ${r.breakout_pct >= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600 dark:text-rose-400"}`}>
                              {r.breakout_pct >= 0 ? "+" : ""}{r.breakout_pct}%
                            </TableCell>
                            <TableCell className="text-right font-mono tabular-nums">{r.volume_ratio}x</TableCell>
                            <TableCell>
                              <Badge variant="outline" className={r.volume_confirmed ? iconBadge("bullish") : iconBadge("caution")}>
                                {r.volume_confirmed ? "Yes" : "Weak"}
                              </Badge>
                            </TableCell>
                            <TableCell className="text-right space-x-2 whitespace-nowrap">
                              <Button
                                type="button"
                                variant="ghost"
                                size="sm"
                                className="h-6 px-2 text-xs"
                                disabled={paperBusyTicker === r.ticker}
                                onClick={() => void handleOpenPaper({
                                  ticker: r.ticker,
                                  source: "scanner",
                                  strategy: "Breakout Scanner",
                                  signal: r.volume_confirmed ? "STRONG BUY" : "BUY",
                                })}
                              >
                                <FlaskConical className="h-3 w-3 mr-1" /> Paper
                              </Button>
                              <Link href={`/analysis?ticker=${encodeURIComponent(r.ticker)}`} className="text-xs text-primary hover:underline">
                                Analyze
                              </Link>
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </div>
                </CardContent>
              </Card>
            </TabsContent>
          </Tabs>
        </>
      )}

      {/* Help */}
      {/* Next Step */}
      {results && (
        <NextStep
          title="Get ranked trade ideas"
          description="Recommendations combine Gap + Volume + Breakout + S/R + RSI + Cyclical into one ranked list"
          href="/recommendations"
          buttonText="See Top Picks"
          icon={Sparkles}
        />
      )}

      <HelpSection title="How to Use Scanner" items={scannerHelp} />
    </div>
  );
}
