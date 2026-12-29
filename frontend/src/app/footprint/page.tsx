"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTheme } from "next-themes";
import { toast } from "sonner";
import {
  Activity,
  CircleDot,
  Info,
  Loader2,
  Radio,
  RefreshCw,
  Square,
  X,
} from "lucide-react";
import { createChart, darkTheme, lightTheme, type Chart } from "openalgo-charts";
import {
  FOOTPRINT_THEMES,
  Footprint,
  VolumeProfile,
  computeVolumeProfileSessions,
  type FootprintCellStyle,
  type FootprintDisplayMode,
  type FootprintThemeName,
} from "openalgo-charts/profile";

import { TickerSearch } from "@/components/TickerSearch";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { useVisibleInterval } from "@/hooks/useVisibleInterval";
import {
  getFootprintBars,
  subscribeFootprint,
  unsubscribeFootprint,
  type FootprintBarsResponse,
} from "@/lib/api";
import { errorMessage } from "@/lib/utils";

const QUICK_SYMBOLS = ["RELIANCE", "HDFCBANK", "TCS", "INFY", "ICICIBANK", "SBIN"] as const;
const TIMEFRAMES = ["1m", "5m", "15m"] as const;
const RANGES: { value: "2d" | "5d" | "1mo"; label: string }[] = [
  { value: "2d", label: "2D" },
  { value: "5d", label: "5D" },
  { value: "1mo", label: "1M" },
];

function limitFor(tf: "1m" | "5m" | "15m", range: "2d" | "5d" | "1mo"): number {
  if (tf === "1m") return range === "2d" ? 750 : 1500;
  if (tf === "5m") return range === "2d" ? 150 : range === "5d" ? 375 : 1600;
  return range === "2d" ? 60 : range === "5d" ? 130 : 550;
}

const DISPLAY_MODES: { value: FootprintDisplayMode; label: string }[] = [
  { value: "bidask", label: "Bid × Ask" },
  { value: "imbalance", label: "Imbalance" },
  { value: "delta", label: "Delta" },
  { value: "deltaPct", label: "Delta %" },
  { value: "volume", label: "Volume" },
  { value: "deltaShadedVolume", label: "Vol (Δ Color)" },
];

const CELL_STYLES: { value: FootprintCellStyle; label: string }[] = [
  { value: "profile", label: "Profile" },
  { value: "heatmap", label: "Heatmap" },
  { value: "ladder", label: "Ladder" },
];

const FP_THEME_OPTIONS: { value: FootprintThemeName; label: string }[] = [
  { value: "ocean", label: "Ocean" },
  { value: "forest", label: "Forest" },
  { value: "ember", label: "Ember" },
  { value: "neon", label: "Neon" },
  { value: "monochrome", label: "Mono" },
];

function fmtTimeIST(epochSec: number): string {
  try {
    return new Intl.DateTimeFormat("en-IN", {
      timeZone: "Asia/Kolkata",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: false,
    }).format(new Date(epochSec * 1000));
  } catch {
    return String(epochSec);
  }
}

function fmtNum(v: number): string {
  const abs = Math.abs(v);
  if (abs >= 1_000_000) return `${(v / 1_000_000).toFixed(2)}M`;
  if (abs >= 1_000) return `${(v / 1_000).toFixed(1)}K`;
  return Math.round(v).toLocaleString("en-IN");
}

export default function FootprintPage() {
  const { resolvedTheme } = useTheme();
  const isDark = resolvedTheme !== "light";

  const [symbol, setSymbol] = useState("RELIANCE");
  const [searchInput, setSearchInput] = useState("RELIANCE");
  const [timeframe, setTimeframe] = useState<"1m" | "5m" | "15m">("5m");
  const [range, setRange] = useState<"2d" | "5d" | "1mo">("5d");
  const [displayMode, setDisplayMode] = useState<FootprintDisplayMode>("bidask");
  const [cellStyle, setCellStyle] = useState<FootprintCellStyle>("profile");
  const [fpTheme, setFpTheme] = useState<FootprintThemeName>("ocean");

  const [showPoc, setShowPoc] = useState(true);
  const [showValueArea, setShowValueArea] = useState(true);
  const [showZones, setShowZones] = useState(true);
  const [showAuctions, setShowAuctions] = useState(true);
  const [showVisibleProfile, setShowVisibleProfile] = useState(false);
  const [viewMode, setViewMode] = useState<"clusters" | "profile">("clusters");

  const [data, setData] = useState<FootprintBarsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [chartError, setChartError] = useState<string | null>(null);
  const [busySub, setBusySub] = useState(false);

  const chartHostRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<Chart | null>(null);
  const candleSeriesRef = useRef<ReturnType<Chart["addSeries"]> | null>(null);
  const fpRef = useRef<Footprint | null>(null);
  const vpRef = useRef<VolumeProfile | null>(null);
  const chartKeyRef = useRef<string | null>(null);
  const reqSeqRef = useRef(0);

  const activeFootprintBars = useMemo(() => {
    const live = data?.footprint ?? [];
    if (live.length >= 2) return live;
    const est = data?.estimated_footprint ?? [];
    if (live.length === 1 && est.length > 0) {
      const merged = new Map<number, (typeof est)[number]>();
      for (const b of est) merged.set(b.time, b);
      for (const b of live) merged.set(b.time, b);
      return Array.from(merged.values()).sort((a, b) => a.time - b.time);
    }
    return live.length > 0 ? live : est;
  }, [data]);

  const isLiveFootprint = (data?.footprint?.length ?? 0) >= 2;
  const hasRenderableFootprint = useMemo(() => {
    if (activeFootprintBars.length >= 2) return true;
    if (activeFootprintBars.length === 1 && activeFootprintBars[0].high > activeFootprintBars[0].low && activeFootprintBars[0].volume > 0) return true;
    return false;
  }, [activeFootprintBars]);
  const hasFootprint = isLiveFootprint;
  const activeStep = isLiveFootprint ? (data?.row_size ?? 0.5) : (data?.estimated_row_size ?? data?.row_size ?? 0.5);
  const activeThemeName: FootprintThemeName = isDark ? fpTheme : "daylight";
  const analysis = data?.analysis;

  const loadData = useCallback(
    async (silent = false) => {
      const seq = ++reqSeqRef.current;
      if (!silent) {
        setLoading(true);
        setChartError(null);
      }
      try {
        const res = await getFootprintBars(symbol, timeframe, limitFor(timeframe, range), undefined, range);
        if (seq !== reqSeqRef.current) return; // ignore stale response from previous symbol
        setData(res);
      } catch (e) {
        if (seq !== reqSeqRef.current) return;
        const msg = errorMessage(e, "Failed to load footprint data");
        setChartError(msg);
        if (!silent) toast.error(msg);
      } finally {
        if (seq === reqSeqRef.current && !silent) setLoading(false);
      }
    },
    [symbol, timeframe, range],
  );

  useEffect(() => {
    void loadData(false);
  }, [loadData]);

  // Poll cleanly while visible (ultra-responsive 2s during NSE hours when recording)
  const pollMs = data?.market_open && data?.recording ? 2000 : 15000;
  useVisibleInterval(() => {
    void loadData(true);
  }, pollMs);

  const handleQuickZoom = (barsToShow: number | "fit") => {
    const chart = chartRef.current;
    if (!chart) return;
    const total = viewMode === "clusters" && hasRenderableFootprint
      ? activeFootprintBars.length
      : (data?.ohlcv?.length ?? 0);
    if (total === 0) return;
    if (barsToShow === "fit" || typeof chart.setVisibleLogicalRange !== "function") {
      chart.fitContent();
      return;
    }
    chart.setVisibleLogicalRange({ from: Math.max(0, total - barsToShow), to: total + 0.5 });
  };

  const handleApplySymbol = (raw: string) => {
    const clean = raw.trim().toUpperCase().replace(/\.(NS|BO)$/i, "");
    if (!clean) return;
    setSymbol(clean);
    setSearchInput(clean);
  };

  const handleToggleRecord = async () => {
    setBusySub(true);
    try {
      if (data?.recording) {
        const res = await unsubscribeFootprint([symbol]);
        toast.info(`Stopped recording ${symbol}`, {
          description: `${res.subscribed_symbols.length} symbols active`,
        });
      } else {
        const res = await subscribeFootprint([symbol]);
        toast.success(`Live DhanHQ Full-packet recording armed for ${symbol}`, {
          description: data?.market_open
            ? "Capturing real Bid×Ask ticks now."
            : "Market closed — will capture Bid×Ask automatically at 09:15 IST.",
        });
        setData((prev) => (prev ? { ...prev, recording: true, status: res.status } : prev));
      }
      await loadData(true);
    } catch (e) {
      toast.error(errorMessage(e, "Failed to update live recording"));
    } finally {
      setBusySub(false);
    }
  };

  const handleRemoveSub = async (symToRemove: string) => {
    try {
      await unsubscribeFootprint([symToRemove]);
      toast.info(`Removed ${symToRemove} from recorder`);
      await loadData(true);
    } catch (e) {
      toast.error(errorMessage(e, "Unsubscribe failed"));
    }
  };

  // Mount & update openalgo-charts engine
  useEffect(() => {
    const el = chartHostRef.current;
    if (!el || !data) return;

    const wantMode: "footprint" | "ohlcv" = viewMode === "clusters" && hasRenderableFootprint ? "footprint" : "ohlcv";
    const seriesBars = wantMode === "footprint"
      ? activeFootprintBars.map((b) => ({
          time: b.time,
          open: b.open,
          high: b.high === b.low ? b.high + activeStep : b.high,
          low: b.high === b.low ? b.low - activeStep : b.low,
          close: b.close,
          volume: b.volume,
        }))
      : data.ohlcv;

    if (seriesBars.length === 0) {
      if (chartRef.current) {
        chartRef.current.destroy();
        chartRef.current = null;
        candleSeriesRef.current = null;
        fpRef.current = null;
        vpRef.current = null;
        chartKeyRef.current = null;
      }
      return;
    }

    // Rebuild chart cleanly whenever symbol, timeframe, or mode changes so Y-axis/timeScale never stick to a prior stock
    const nextChartKey = `${data.symbol}:${data.timeframe}:${range}:${wantMode}`;
    const prevChartKey = chartKeyRef.current;
    try {
      setChartError(null);
      if (!chartRef.current || chartKeyRef.current !== nextChartKey) {
        if (chartRef.current) {
          chartRef.current.destroy();
          chartRef.current = null;
          candleSeriesRef.current = null;
          fpRef.current = null;
          vpRef.current = null;
        }

        const chart = createChart(el, {
          theme: isDark ? darkTheme : lightTheme,
          timeScale: {
            barSpacing: wantMode === "footprint" ? 92 : 10,
            minBarSpacing: wantMode === "footprint" ? 36 : 2,
            maxBarSpacing: wantMode === "footprint" ? 220 : 80,
            rightOffset: 2,
          },
          crosshairMode: "normal",
        });
        chartRef.current = chart;
        chartKeyRef.current = nextChartKey;
        candleSeriesRef.current = chart.addSeries("candlestick");
      } else {
        chartRef.current.setTheme(isDark ? darkTheme : lightTheme);
      }

      const chart = chartRef.current;
      const isNewChart = prevChartKey !== nextChartKey;
      // Always keep the primary candlestick series populated so the Y-axis stays anchored to real ₹ prices
      if (candleSeriesRef.current) {
        candleSeriesRef.current.setData(seriesBars);
      }

      if (wantMode === "footprint") {
        if (vpRef.current) {
          chart.removePrimitive(vpRef.current);
          vpRef.current = null;
        }
        if (!fpRef.current) {
          const fp = new Footprint({
            ...FOOTPRINT_THEMES[activeThemeName],
            displayMode,
            cellStyle,
            tickSize: activeStep,
            showCandle: true,
            showPoc,
            pocStyle: "outline",
            showValueArea,
            showZones,
            showUnfinishedAuctions: showAuctions,
            showVisibleProfile,
            showDeltaLabels: true,
            markDivergence: true,
            statsRows: [],
            formingLastBar: true,
            timezone: "Asia/Kolkata",
          });
          fpRef.current = fp;
          chart.addPrimitive(fp, 0);
        } else {
          fpRef.current.setOptions({
            ...FOOTPRINT_THEMES[activeThemeName],
            displayMode,
            cellStyle,
            tickSize: activeStep,
            showPoc,
            showValueArea,
            showZones,
            showUnfinishedAuctions: showAuctions,
            showVisibleProfile,
            statsRows: [],
          });
        }
        fpRef.current.setBars(activeFootprintBars);
        // Only reset zoom on symbol/timeframe/mode switch — never jump user's zoom during live ticks!
        if (isNewChart) {
          const n = activeFootprintBars.length;
          if (n > 14 && typeof chart.setVisibleLogicalRange === "function") {
            chart.setVisibleLogicalRange({ from: n - 12, to: n + 0.5 });
          } else {
            chart.fitContent();
          }
        }
      } else {
        if (fpRef.current) {
          chart.removePrimitive(fpRef.current);
          fpRef.current = null;
        }
        if (data.ohlcv.length > 0 && showVisibleProfile) {
          const vpResult = computeVolumeProfileSessions(data.ohlcv, {
            tickSize: data.row_size || 0.5,
            session: "day",
            valueAreaPercent: 0.7,
            deltaFromBarDirection: true,
            timezone: "Asia/Kolkata",
          });
          if (!vpRef.current) {
            const vp = new VolumeProfile(vpResult, {
              displayMode: "buySell",
              side: "left",
              width: 90,
              showPoc,
              showValueArea,
              showPocLabel: true,
              showValueAreaLabels: true,
            });
            vpRef.current = vp;
            chart.addPrimitive(vp, 0);
          } else {
            vpRef.current.setData(vpResult);
            vpRef.current.setOptions({ showPoc, showValueArea });
          }
        } else if (vpRef.current) {
          chart.removePrimitive(vpRef.current);
          vpRef.current = null;
        }
        if (isNewChart) {
          chart.fitContent();
        }
      }
      if (wantMode === "ohlcv" && isNewChart) {
        requestAnimationFrame(() => {
          try {
            chart.fitContent();
          } catch {
            // chart may have been destroyed during unmount
          }
        });
      }
    } catch (err) {
      setChartError(err instanceof Error ? err.message : "Chart render failed");
    }
  }, [
    data,
    range,
    viewMode,
    activeFootprintBars,
    activeStep,
    hasRenderableFootprint,
    isDark,
    displayMode,
    cellStyle,
    activeThemeName,
    showPoc,
    showValueArea,
    showZones,
    showAuctions,
    showVisibleProfile,
  ]);

  // Cleanup chart on unmount
  useEffect(() => {
    return () => {
      if (chartRef.current) {
        chartRef.current.destroy();
        chartRef.current = null;
        candleSeriesRef.current = null;
        fpRef.current = null;
        vpRef.current = null;
        chartKeyRef.current = null;
      }
    };
  }, []);

  const summary = data?.summary;
  const status = data?.status;
  const subscribedList = useMemo(() => status?.subscribed_symbols ?? [], [status]);

  return (
    <div className="space-y-4">
      {/* Header & Controls */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <Activity className="h-5 w-5 text-primary" />
          <div>
            <h1 className="text-lg font-semibold tracking-tight leading-tight">
              Footprint &amp; Order Flow
            </h1>
            <p className="text-xs text-muted-foreground">
              Powered by <span className="font-mono">openalgo-charts</span> + DhanHQ v2 Full Packet (5-level Bid/Ask depth)
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2 flex-wrap">
          <Badge
            variant="outline"
            className={
              status?.dhan_ws_connected
                ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 font-mono text-[11px]"
                : "border-amber-500/40 bg-amber-500/10 text-amber-600 dark:text-amber-400 font-mono text-[11px]"
            }
          >
            <CircleDot className="h-3 w-3 mr-1" />
            {status?.dhan_ws_connected ? "DHAN WS FULL LIVE" : `WS: ${(status?.dhan_ws_mode || "idle").toUpperCase()}`}
          </Badge>

          <Button
            size="sm"
            variant={data?.recording ? "destructive" : "default"}
            onClick={handleToggleRecord}
            disabled={busySub}
            className="h-8 text-xs gap-1.5"
          >
            {busySub ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : data?.recording ? (
              <Square className="h-3 w-3 fill-current" />
            ) : (
              <Radio className="h-3.5 w-3.5" />
            )}
            {data?.recording ? `Recording ${symbol}` : `Record Live ${symbol}`}
          </Button>

          <Button
            size="sm"
            variant="outline"
            onClick={() => void loadData(false)}
            disabled={loading}
            className="h-8 text-xs gap-1"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            Refresh
          </Button>
        </div>
      </div>

      {/* Symbol & Orderflow Toolbar */}
      <Card className="py-0">
        <CardContent className="p-3 space-y-2.5">
          <div className="flex flex-wrap items-center gap-2">
            <form
              className="flex items-center gap-1.5"
              onSubmit={(e) => {
                e.preventDefault();
                handleApplySymbol(searchInput);
              }}
            >
              <div className="w-48">
                <TickerSearch
                  value={searchInput}
                  onChange={(v) => setSearchInput(v.toUpperCase())}
                  onSelect={(t) => handleApplySymbol(t)}
                  placeholder="RELIANCE, TCS..."
                  className="h-8 text-xs"
                />
              </div>
              <Button type="submit" size="sm" variant="secondary" className="h-8 text-xs">
                Load
              </Button>
            </form>

            <div className="flex items-center gap-1 flex-wrap">
              {QUICK_SYMBOLS.map((s) => (
                <button
                  key={s}
                  type="button"
                  onClick={() => handleApplySymbol(s)}
                  className={`px-2 py-1 rounded text-[11px] font-mono border transition-colors ${
                    symbol === s
                      ? "bg-primary text-primary-foreground border-primary font-semibold"
                      : "border-border text-muted-foreground hover:text-foreground hover:bg-muted/50"
                  }`}
                >
                  {s}
                </button>
              ))}
            </div>

            <div className="flex items-center gap-1.5 ml-auto flex-wrap">
              <div className="inline-flex rounded-md border border-border bg-muted/40 p-0.5">
                <button
                  type="button"
                  onClick={() => setViewMode("clusters")}
                  className={`px-2 py-1 rounded text-[11px] font-mono transition-colors ${
                    viewMode === "clusters"
                      ? "bg-primary text-primary-foreground font-semibold shadow-xs"
                      : "text-muted-foreground hover:text-foreground"
                  }`}
                >
                  Clusters
                </button>
                <button
                  type="button"
                  onClick={() => setViewMode("profile")}
                  className={`px-2 py-1 rounded text-[11px] font-mono transition-colors ${
                    viewMode === "profile"
                      ? "bg-background text-foreground font-semibold shadow-xs"
                      : "text-muted-foreground hover:text-foreground"
                  }`}
                >
                  Profile
                </button>
              </div>
              <div className="inline-flex rounded-md border border-border bg-muted/40 p-0.5">
                {RANGES.map((rg) => (
                  <button
                    key={rg.value}
                    type="button"
                    onClick={() => setRange(rg.value)}
                    className={`px-2 py-1 rounded text-[11px] font-mono transition-colors ${
                      range === rg.value
                        ? "bg-background text-foreground font-semibold shadow-xs"
                        : "text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {rg.label}
                  </button>
                ))}
              </div>
              <div className="inline-flex rounded-md border border-border bg-muted/40 p-0.5">
                {TIMEFRAMES.map((tf) => (
                  <button
                    key={tf}
                    type="button"
                    onClick={() => setTimeframe(tf)}
                    className={`px-2.5 py-1 rounded text-[11px] font-mono transition-colors ${
                      timeframe === tf
                        ? "bg-background text-foreground font-semibold shadow-xs"
                        : "text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {tf}
                  </button>
                ))}
              </div>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2 pt-1 border-t border-border/60 text-[11px]">
            <div className="flex items-center gap-1">
              <span className="text-muted-foreground font-mono mr-1">MODE</span>
              {DISPLAY_MODES.map((m) => (
                <button
                  key={m.value}
                  type="button"
                  onClick={() => setDisplayMode(m.value)}
                  className={`px-2 py-0.5 rounded border font-mono transition-colors ${
                    displayMode === m.value
                      ? "bg-foreground text-background border-foreground"
                      : "border-border text-muted-foreground hover:text-foreground"
                  }`}
                >
                  {m.label}
                </button>
              ))}
            </div>

            <div className="flex items-center gap-1">
              <span className="text-muted-foreground font-mono mr-1">STYLE</span>
              {CELL_STYLES.map((cs) => (
                <button
                  key={cs.value}
                  type="button"
                  onClick={() => setCellStyle(cs.value)}
                  className={`px-2 py-0.5 rounded border font-mono transition-colors ${
                    cellStyle === cs.value
                      ? "bg-foreground text-background border-foreground"
                      : "border-border text-muted-foreground hover:text-foreground"
                  }`}
                >
                  {cs.label}
                </button>
              ))}
            </div>

            {isDark && (
              <div className="flex items-center gap-1">
                <span className="text-muted-foreground font-mono mr-1">PALETTE</span>
                {FP_THEME_OPTIONS.map((t) => (
                  <button
                    key={t.value}
                    type="button"
                    onClick={() => setFpTheme(t.value)}
                    className={`px-2 py-0.5 rounded border font-mono transition-colors ${
                      fpTheme === t.value
                        ? "bg-foreground text-background border-foreground"
                        : "border-border text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {t.label}
                  </button>
                ))}
              </div>
            )}

            <div className="flex items-center gap-1 ml-auto flex-wrap">
              {[
                { label: "POC", on: showPoc, toggle: () => setShowPoc((v) => !v) },
                { label: "VA", on: showValueArea, toggle: () => setShowValueArea((v) => !v) },
                { label: "Zones", on: showZones, toggle: () => setShowZones((v) => !v) },
                { label: "Auctions", on: showAuctions, toggle: () => setShowAuctions((v) => !v) },
                { label: "VP", on: showVisibleProfile, toggle: () => setShowVisibleProfile((v) => !v) },
              ].map((ov) => (
                <button
                  key={ov.label}
                  type="button"
                  onClick={ov.toggle}
                  className={`px-2 py-0.5 rounded border font-mono transition-colors ${
                    ov.on
                      ? "border-emerald-500/50 bg-emerald-500/15 text-emerald-600 dark:text-emerald-300"
                      : "border-border text-muted-foreground"
                  }`}
                >
                  {ov.label}
                </button>
              ))}
            </div>
          </div>
        </CardContent>
      </Card>

      {/* Honest Data-Mode Banner */}
      {!hasFootprint && !loading && (
        <div className="flex items-start gap-2.5 rounded-lg border border-amber-500/35 bg-amber-500/10 px-3.5 py-2.5 text-xs text-amber-800 dark:text-amber-200">
          <Info className="h-4 w-4 shrink-0 mt-0.5" />
          <div>
            {viewMode === "clusters" && hasRenderableFootprint ? (
              <>
                <span className="font-semibold">Showing Estimated Per-Candle Bid×Ask Clusters (from 1m OHLCV sub-bars).</span>{" "}
                Left (red) = estimated sell volume at bid; Right (green) = estimated buy volume at ask. This is display-only (adds <strong>0.00</strong> to main signal score). Live DhanHQ Full-packet recording replaces these with <strong>real tick-classified Bid×Ask</strong> automatically during NSE hours (09:15–15:30 IST).
              </>
            ) : (
              <>
                <span className="font-semibold">No live Bid×Ask ticks recorded for {symbol} yet.</span>{" "}
                Showing real OHLCV candles with session <strong>Volume Profile (POC / VAH / VAL)</strong> from{" "}
                <span className="font-mono">openalgo-charts</span>. Switch to <strong>Clusters</strong> to see per-candle Bid×Ask estimates now, or click <strong>Record Live {symbol}</strong> for real live ticks during 09:15–15:30 IST.
              </>
            )}
          </div>
        </div>
      )}

      {/* Main Chart + Side Panel */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-3.5">
        <Card className="xl:col-span-9 py-0 overflow-hidden">
          <CardHeader className="px-4 py-2.5 border-b border-border/70 flex flex-row items-center justify-between">
            <div className="flex items-center gap-2 flex-wrap">
              <CardTitle className="text-sm font-mono">
                {symbol} · {timeframe.toUpperCase()}
              </CardTitle>
              <Badge
                variant="outline"
                className={`text-[10px] font-mono ${
                  isLiveFootprint
                    ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-600 dark:text-emerald-400"
                    : viewMode === "clusters" && hasRenderableFootprint
                      ? "border-amber-500/40 bg-amber-500/10 text-amber-600 dark:text-amber-400"
                      : ""
                }`}
              >
                {isLiveFootprint
                  ? "LIVE FOOTPRINT (BID×ASK)"
                  : viewMode === "clusters" && hasRenderableFootprint
                    ? "ESTIMATED CLUSTERS (1M)"
                    : "OHLCV + VOLUME PROFILE"}
              </Badge>
              <span className="text-[11px] font-mono text-muted-foreground">
                Step ₹{activeStep}
              </span>
            </div>
            {summary && (
              <div className="flex items-center gap-2 text-[11px] font-mono tabular-nums flex-wrap">
                <div className="inline-flex rounded border border-border/70 bg-muted/30 p-0.5 mr-1">
                  {([8, 14, 24, "fit"] as const).map((z) => (
                    <button
                      key={String(z)}
                      type="button"
                      onClick={() => handleQuickZoom(z)}
                      className="px-1.5 py-0.5 rounded text-[10px] text-muted-foreground hover:text-foreground hover:bg-background/80 transition-colors"
                      title={z === "fit" ? "Fit all loaded bars" : `Zoom to last ${z} candles`}
                    >
                      {z === "fit" ? "Fit" : `${z}`}
                    </button>
                  ))}
                </div>
                <span className="text-emerald-600 dark:text-emerald-400">
                  Buy {fmtNum(summary.total_ask_vol)}
                </span>
                <span className="text-rose-600 dark:text-rose-400">
                  Sell {fmtNum(summary.total_bid_vol)}
                </span>
                <span
                  className={
                    summary.total_delta >= 0
                      ? "text-emerald-600 dark:text-emerald-400 font-semibold"
                      : "text-rose-600 dark:text-rose-400 font-semibold"
                  }
                >
                  Δ {summary.total_delta >= 0 ? "+" : ""}
                  {fmtNum(summary.total_delta)}
                </span>
              </div>
            )}
          </CardHeader>
          <CardContent className="p-0 relative">
            <div ref={chartHostRef} className="relative w-full h-[520px] overflow-hidden" />
            {loading && (
              <div className="absolute inset-0 flex items-center justify-center bg-background/60 z-10 pointer-events-none">
                <div className="flex items-center gap-2 rounded-md border border-border bg-card px-3 py-1.5 text-xs font-mono shadow-sm">
                  <Loader2 className="h-4 w-4 animate-spin text-primary" />
                  Loading {symbol}…
                </div>
              </div>
            )}
            {chartError && (
              <div className="absolute inset-0 flex items-center justify-center bg-background/85 z-20 px-4 text-center">
                <div className="rounded-md border border-rose-500/40 bg-rose-500/10 px-4 py-2.5 text-xs font-mono text-rose-500">
                  {chartError}
                </div>
              </div>
            )}
            {!loading && !chartError && data && data.ohlcv.length === 0 && !hasRenderableFootprint && (
              <div className="absolute inset-0 flex items-center justify-center bg-background/80 text-xs font-mono text-muted-foreground px-4 text-center">
                No intraday bars cached for {symbol} ({timeframe}) yet. Check DhanHQ connection or switch symbol/timeframe.
              </div>
            )}
            {/* Smooth Per-Bar Delta Histogram + Cumulative Volume Delta (CVD) Sub-Pane */}
            {(data?.cvd_series?.length ?? 0) >= 2 && (() => {
              const pts = data!.cvd_series!;
              const w = 900;
              const h = 84;
              const maxAbsD = Math.max(1, ...pts.map((p) => Math.abs(p.delta)));
              const cvds = pts.map((p) => p.cvd);
              const minC = Math.min(...cvds);
              const maxC = Math.max(...cvds);
              const cSpan = Math.max(1, maxC - minC);
              const stepX = w / pts.length;
              const linePts = pts
                .map((p, i) => {
                  const x = i * stepX + stepX / 2;
                  const y = h - 8 - ((p.cvd - minC) / cSpan) * (h - 18);
                  return `${x.toFixed(1)},${y.toFixed(1)}`;
                })
                .join(" ");
              const lastCvd = pts[pts.length - 1]?.cvd ?? 0;
              return (
                <div className="border-t border-border/70 bg-muted/15 px-3 py-2">
                  <div className="flex items-center justify-between text-[10px] font-mono text-muted-foreground mb-1">
                    <span>
                      DELTA HISTOGRAM &amp; CVD ({isLiveFootprint ? "LIVE" : "EST. 1M"}) ·{" "}
                      <span className="text-sky-400">Blue line = CVD</span> ·{" "}
                      <span className="text-amber-400">Dot = Divergence</span>
                    </span>
                    <span className={lastCvd >= 0 ? "text-emerald-500 font-semibold" : "text-rose-500 font-semibold"}>
                      CVD {lastCvd >= 0 ? "+" : ""}
                      {fmtNum(lastCvd)}
                    </span>
                  </div>
                  <svg viewBox={`0 0 ${w} ${h}`} className="w-full h-[84px] block">
                    <line x1="0" y1={h / 2} x2={w} y2={h / 2} stroke="currentColor" strokeOpacity="0.15" strokeDasharray="3 3" />
                    {pts.map((p, i) => {
                      const barH = Math.max(2, (Math.abs(p.delta) / maxAbsD) * (h / 2 - 6));
                      const x = i * stepX + 1;
                      const bw = Math.max(1.5, stepX - 2);
                      const y = p.delta >= 0 ? h / 2 - barH : h / 2;
                      return (
                        <g key={`${p.time}-${i}`}>
                          <rect
                            x={x}
                            y={y}
                            width={bw}
                            height={barH}
                            rx={1}
                            fill={p.delta >= 0 ? "#10b981" : "#f43f5e"}
                            fillOpacity={0.55}
                          />
                          {p.divergence && (
                            <circle
                              cx={x + bw / 2}
                              cy={p.delta >= 0 ? Math.max(5, y - 3) : Math.min(h - 5, y + barH + 3)}
                              r={2.5}
                              fill="#f59e0b"
                            />
                          )}
                        </g>
                      );
                    })}
                    <polyline
                      fill="none"
                      stroke="#38bdf8"
                      strokeWidth="1.8"
                      strokeLinejoin="round"
                      strokeLinecap="round"
                      points={linePts}
                    />
                  </svg>
                </div>
              );
            })()}
          </CardContent>
        </Card>

        {/* Right Rail: Time & Sales + Recorder Status */}
        <div className="xl:col-span-3 space-y-3.5">
          <Card className="py-0">
            <CardHeader className="px-3.5 py-2.5 border-b border-border/70">
              <CardTitle className="text-xs font-mono uppercase tracking-wider">
                Recorder Status
              </CardTitle>
            </CardHeader>
            <CardContent className="p-3 space-y-2 text-[11px] font-mono">
              <div className="flex justify-between">
                <span className="text-muted-foreground">Market</span>
                <span>{status?.market_open ? "OPEN (IST)" : "CLOSED"}</span>
              </div>
              <div className="flex justify-between">
                <span className="text-muted-foreground">Ticks Seen</span>
                <span>{(status?.ticks_processed ?? 0).toLocaleString("en-IN")}</span>
              </div>
              <div className="flex justify-between">
                <span className="text-muted-foreground">Classified</span>
                <span>{(status?.trades_classified ?? 0).toLocaleString("en-IN")}</span>
              </div>
              <div className="flex justify-between">
                <span className="text-muted-foreground">Saved Bars</span>
                <span>{(status?.persisted_bars ?? 0).toLocaleString("en-IN")}</span>
              </div>
              {subscribedList.length > 0 && (
                <div className="pt-2 border-t border-border/60">
                  <div className="text-[10px] text-muted-foreground mb-1.5">
                    RECORDING ({subscribedList.length})
                  </div>
                  <div className="flex flex-wrap gap-1">
                    {subscribedList.map((s) => (
                      <span
                        key={s}
                        className="inline-flex items-center gap-1 rounded border border-border bg-muted/40 px-1.5 py-0.5 text-[10px]"
                      >
                        {s}
                        <button
                          type="button"
                          onClick={() => void handleRemoveSub(s)}
                          className="text-muted-foreground hover:text-rose-500"
                          aria-label={`Stop recording ${s}`}
                        >
                          <X className="h-2.5 w-2.5" />
                        </button>
                      </span>
                    ))}
                  </div>
                </div>
              )}
              {status?.last_error && (
                <div className="pt-1 text-[10px] text-rose-500 break-words">
                  {status.last_error}
                </div>
              )}
            </CardContent>
          </Card>

          {/* Live 5-Level Market Depth (DOM) Ladder */}
          <Card className="py-0 overflow-hidden">
            <CardHeader className="px-3.5 py-2.5 border-b border-border/70 flex flex-row items-center justify-between">
              <CardTitle className="text-xs font-mono uppercase tracking-wider">
                DOM Depth (5-Lvl)
              </CardTitle>
              <Badge
                variant="outline"
                className={`text-[9px] font-mono ${
                  data?.dom?.liquidity_bias === "BUY WALL"
                    ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-500"
                    : data?.dom?.liquidity_bias === "SELL WALL"
                      ? "border-rose-500/40 bg-rose-500/15 text-rose-500"
                      : "text-muted-foreground"
                }`}
              >
                {data?.dom?.liquidity_bias || "WAITING"}
              </Badge>
            </CardHeader>
            <CardContent className="p-2.5 text-[11px] font-mono tabular-nums">
              {!data?.dom || (data.dom.asks.length === 0 && data.dom.bids.length === 0) ? (
                <div className="py-3 text-center text-[10px] text-muted-foreground">
                  Live 5-level Bid/Ask book streams during NSE hours (09:15–15:30 IST).
                </div>
              ) : (
                <div className="space-y-1">
                  {[...data.dom.asks].reverse().map((lvl, i) => (
                    <div key={`a-${i}`} className="relative flex justify-between px-1.5 py-0.5 rounded overflow-hidden">
                      <div
                        className="absolute inset-y-0 right-0 bg-rose-500/20"
                        style={{ width: `${Math.max(4, lvl.pct)}%` }}
                      />
                      <span className="relative text-rose-400">₹{lvl.price.toFixed(2)}</span>
                      <span className="relative text-foreground">{lvl.qty.toLocaleString("en-IN")}</span>
                      <span className="relative text-[10px] text-muted-foreground">({lvl.orders})</span>
                    </div>
                  ))}
                  <div className="flex items-center justify-between border-y border-border/60 py-1 px-1 text-[10px] text-muted-foreground">
                    <span>Spread ₹{data.dom.spread.toFixed(2)}</span>
                    <span>Ratio {data.dom.imbalance_ratio.toFixed(2)}×</span>
                  </div>
                  {data.dom.bids.map((lvl, i) => (
                    <div key={`b-${i}`} className="relative flex justify-between px-1.5 py-0.5 rounded overflow-hidden">
                      <div
                        className="absolute inset-y-0 left-0 bg-emerald-500/20"
                        style={{ width: `${Math.max(4, lvl.pct)}%` }}
                      />
                      <span className="relative text-emerald-400">₹{lvl.price.toFixed(2)}</span>
                      <span className="relative text-foreground">{lvl.qty.toLocaleString("en-IN")}</span>
                      <span className="relative text-[10px] text-muted-foreground">({lvl.orders})</span>
                    </div>
                  ))}
                  <div className="pt-1.5">
                    <div className="h-1.5 w-full rounded-full overflow-hidden flex bg-muted">
                      <div
                        className="bg-emerald-500 h-full"
                        style={{
                          width: `${
                            data.dom.total_bid_qty + data.dom.total_ask_qty > 0
                              ? (data.dom.total_bid_qty / (data.dom.total_bid_qty + data.dom.total_ask_qty)) * 100
                              : 50
                          }%`,
                        }}
                      />
                      <div className="bg-rose-500 h-full flex-1" />
                    </div>
                    <div className="flex justify-between text-[10px] mt-0.5 text-muted-foreground">
                      <span className="text-emerald-400">Bid {fmtNum(data.dom.total_bid_qty)}</span>
                      <span className="text-rose-400">Ask {fmtNum(data.dom.total_ask_qty)}</span>
                    </div>
                  </div>
                </div>
              )}
            </CardContent>
          </Card>

          <Card className="py-0 overflow-hidden">
            <CardHeader className="px-3.5 py-2.5 border-b border-border/70">
              <CardTitle className="text-xs font-mono uppercase tracking-wider">
                Time &amp; Sales ({symbol})
              </CardTitle>
            </CardHeader>
            <CardContent className="p-0 max-h-[360px] overflow-y-auto">
              {(data?.tape?.length ?? 0) === 0 ? (
                <div className="p-4 text-center text-[11px] text-muted-foreground font-mono">
                  Waiting for live DhanHQ prints…
                </div>
              ) : (
                <table className="w-full text-[11px] font-mono tabular-nums">
                  <thead className="sticky top-0 bg-card border-b border-border/60 text-muted-foreground">
                    <tr>
                      <th className="px-2.5 py-1.5 text-left font-normal">Time</th>
                      <th className="px-2 py-1.5 text-right font-normal">Price</th>
                      <th className="px-2 py-1.5 text-right font-normal">Qty</th>
                      <th className="px-2.5 py-1.5 text-right font-normal">Side</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data!.tape.map((t, i) => (
                      <tr key={`${t.time}-${i}`} className="border-b border-border/30">
                        <td className="px-2.5 py-1 text-muted-foreground">{fmtTimeIST(t.time)}</td>
                        <td className="px-2 py-1 text-right">₹{t.price.toFixed(2)}</td>
                        <td className="px-2 py-1 text-right">{t.qty.toLocaleString("en-IN")}</td>
                        <td
                          className={`px-2.5 py-1 text-right font-semibold ${
                            t.side === "ask"
                              ? "text-emerald-600 dark:text-emerald-400"
                              : "text-rose-600 dark:text-rose-400"
                          }`}
                        >
                          {t.side === "ask" ? "BUY" : "SELL"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </CardContent>
          </Card>
        </div>
      </div>

      {/* Live What-This-Means Readout + Cheat-Sheet */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-3.5">
        <Card className="xl:col-span-7 py-0">
          <CardHeader className="px-4 py-2.5 border-b border-border/70 flex flex-row items-center justify-between gap-2 flex-wrap">
            <CardTitle className="text-xs font-mono uppercase tracking-wider">
              What This Chart Means ({symbol})
            </CardTitle>
            <div className="flex items-center gap-2">
              <Badge
                variant="outline"
                className={`text-[10px] font-mono ${
                  analysis?.signal?.includes("BUY")
                    ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-600 dark:text-emerald-300"
                    : analysis?.signal?.includes("SELL")
                      ? "border-rose-500/40 bg-rose-500/15 text-rose-600 dark:text-rose-300"
                      : "text-muted-foreground"
                }`}
              >
                {analysis?.signal || "NEUTRAL"}
              </Badge>
              <span className="text-[11px] font-mono text-muted-foreground">
                Main Signal Impact:{" "}
                <strong
                  className={
                    (analysis?.score_adjustment ?? 0) > 0
                      ? "text-emerald-600 dark:text-emerald-400"
                      : (analysis?.score_adjustment ?? 0) < 0
                        ? "text-rose-600 dark:text-rose-400"
                        : "text-foreground"
                  }
                >
                  {(analysis?.score_adjustment ?? 0) > 0 ? "+" : ""}
                  {(analysis?.score_adjustment ?? 0).toFixed(2)}
                </strong>
              </span>
            </div>
          </CardHeader>
          <CardContent className="p-3.5 space-y-3 text-xs">
            <div className="grid grid-cols-2 sm:grid-cols-5 gap-2 font-mono text-[11px]">
              <div className="rounded border border-border/70 bg-muted/30 px-2.5 py-1.5">
                <div className="text-[10px] text-muted-foreground">POC</div>
                <div className="font-semibold">
                  {analysis?.poc != null ? `₹${analysis.poc.toFixed(2)}` : "—"}
                </div>
              </div>
              <div className="rounded border border-border/70 bg-muted/30 px-2.5 py-1.5">
                <div className="text-[10px] text-muted-foreground">VAH</div>
                <div className="font-semibold">
                  {analysis?.vah != null ? `₹${analysis.vah.toFixed(2)}` : "—"}
                </div>
              </div>
              <div className="rounded border border-border/70 bg-muted/30 px-2.5 py-1.5">
                <div className="text-[10px] text-muted-foreground">VAL</div>
                <div className="font-semibold">
                  {analysis?.val != null ? `₹${analysis.val.toFixed(2)}` : "—"}
                </div>
              </div>
              <div className="rounded border border-border/70 bg-muted/30 px-2.5 py-1.5">
                <div className="text-[10px] text-muted-foreground">Net Δ %</div>
                <div
                  className={`font-semibold ${
                    (analysis?.delta_pct ?? 0) > 0
                      ? "text-emerald-600 dark:text-emerald-400"
                      : (analysis?.delta_pct ?? 0) < 0
                        ? "text-rose-600 dark:text-rose-400"
                        : ""
                  }`}
                >
                  {(analysis?.delta_pct ?? 0) > 0 ? "+" : ""}
                  {(analysis?.delta_pct ?? 0).toFixed(1)}%
                </div>
              </div>
              <div className="rounded border border-border/70 bg-muted/30 px-2.5 py-1.5">
                <div className="text-[10px] text-muted-foreground">Imbalances</div>
                <div className="font-semibold">
                  <span className="text-emerald-500">{analysis?.buy_imbalances ?? 0}B</span>
                  {" / "}
                  <span className="text-rose-500">{analysis?.sell_imbalances ?? 0}S</span>
                </div>
              </div>
            </div>
            <ul className="space-y-1 text-muted-foreground list-disc pl-4">
              {(analysis?.bullets ?? ["Load a symbol to compute orderflow interpretation."]).map((line, i) => (
                <li key={i}>{line}</li>
              ))}
            </ul>
          </CardContent>
        </Card>

        <Card className="xl:col-span-5 py-0">
          <CardHeader className="px-4 py-2.5 border-b border-border/70">
            <CardTitle className="text-xs font-mono uppercase tracking-wider">
              Quick Guide (How to Read This)
            </CardTitle>
          </CardHeader>
          <CardContent className="p-3.5 text-[11px] space-y-1.5 text-muted-foreground">
            <div><strong className="text-foreground">Bid × Ask:</strong> Left = aggressive sellers hitting bid (red). Right = aggressive buyers lifting ask (green).</div>
            <div><strong className="text-foreground">Delta (Δ):</strong> Buy volume minus Sell volume. Positive = buyers in control; negative = sellers in control.</div>
            <div><strong className="text-foreground">POC:</strong> Point of Control — heaviest-traded price (acts like a magnet / pivot).</div>
            <div><strong className="text-foreground">VA (VAH / VAL):</strong> Price band holding 70% of volume. Above VAH = bullish acceptance; below VAL = bearish.</div>
            <div><strong className="text-foreground">Imbalance / Zones:</strong> One side dominates by 3×+ diagonally across stacked prices — marks real institutional urgency.</div>
            <div><strong className="text-foreground">Absorption:</strong> Huge volume traded near high/low without price moving — hidden limit wall soaking orders.</div>
            <div><strong className="text-foreground">Main Signal Link:</strong> When ≥3 live bars &amp; ≥500 shares are recorded, this feeds directly into <span className="font-mono">/recommendations</span> (±0.75 weight).</div>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
