"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { ExternalLink, Minus, Plus, RefreshCw, RotateCcw } from "lucide-react";
import { useTheme } from "next-themes";
import { getChartData } from "@/lib/api";
import { cviewUrl } from "@/lib/cview";
import { useVisibleInterval } from "@/hooks/useVisibleInterval";
import type { OrderBlockZone } from "@/lib/store";

interface Candle {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume?: number;
}

interface RawChartPoint {
  time: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume?: number;
}

interface ChartApiResponse {
  bar_status?: "FORMING" | "CLOSED" | string;
  source?: string;
  fetched_at_ist?: string;
  latest_bar?: string;
  data?: RawChartPoint[];
  order_blocks?: OrderBlockZone[];
  primary_order_block?: OrderBlockZone | null;
}

export interface TradePlanLines {
  entry?: number | null;
  stopLoss?: number | null;
  target1?: number | null;
  target2?: number | null;
}

export interface InteractiveStockChartProps {
  symbol: string;
  height?: number;
  defaultInterval?: string;
  defaultPeriod?: string;
  supportResistance?: {
    support?: number;
    resistance?: number;
    supports?: { level: number; label?: string }[];
    resistances?: { level: number; label?: string }[];
    pivot?: number;
  };
  tradePlanLines?: TradePlanLines;
  embedded?: boolean;
}

const INTERVALS = ["15m", "1h", "2h", "4h", "1d"] as const;
const DAILY_PERIODS = ["1mo", "3mo", "6mo", "1y", "2y"] as const;
const INTRADAY_SWING_PERIODS = ["1mo", "3mo", "6mo", "1y"] as const;

function defaultPeriodForInterval(interval: string, dailyPeriod: string): string {
  if (interval === "1m" || interval === "5m") return "5d";
  if (interval === "15m" || interval === "1h") return "1mo";
  if (interval === "2h" || interval === "4h") {
    return dailyPeriod === "2y" ? "1y" : dailyPeriod || "3mo";
  }
  return dailyPeriod;
}

function normalizeCandles(raw: RawChartPoint[]): Candle[] {
  const seen = new Map<number, Candle>();
  for (const pt of raw) {
    if (!pt || typeof pt.time !== "string") continue;
    const ms = pt.time.includes("T") ? Date.parse(pt.time) : Date.parse(`${pt.time}T00:00:00Z`);
    if (!Number.isFinite(ms)) continue;
    const unix = Math.floor(ms / 1000);
    if (
      !Number.isFinite(pt.open) ||
      !Number.isFinite(pt.high) ||
      !Number.isFinite(pt.low) ||
      !Number.isFinite(pt.close) ||
      pt.close <= 0
    ) {
      continue;
    }
    seen.set(unix, {
      time: unix,
      open: pt.open,
      high: pt.high,
      low: pt.low,
      close: pt.close,
      volume: typeof pt.volume === "number" && Number.isFinite(pt.volume) ? pt.volume : 0,
    });
  }
  return Array.from(seen.values()).sort((a, b) => a.time - b.time);
}

/** Lightweight quant-overlay candle preview (OB zones, 2Y S/R floors, Trade Plan lines).
 *  Full indicators, drawings, multi-chart layouts & live WS live in ChartDesk (/cview/). */
export function InteractiveStockChart({
  symbol,
  height = 420,
  defaultInterval = "1d",
  defaultPeriod = "6mo",
  supportResistance,
  tradePlanLines,
  embedded = false,
}: InteractiveStockChartProps) {
  const { resolvedTheme } = useTheme();
  const priceRef = useRef<HTMLDivElement>(null);

  const [tf, setTf] = useState<string>(defaultInterval);
  const [trackedDefaultTf, setTrackedDefaultTf] = useState<string>(defaultInterval);
  if (defaultInterval !== trackedDefaultTf) {
    setTrackedDefaultTf(defaultInterval);
    setTf(defaultInterval);
  }
  const [dailyPeriod, setDailyPeriod] = useState<string>(defaultPeriod);
  const [candles, setCandles] = useState<Candle[] | null>(null);
  const [status, setStatus] = useState<"loading" | "ready" | "empty" | "error">("loading");
  const [chartMeta, setChartMeta] = useState<{
    source?: string;
    latestBar?: string;
    fetchedAtIst?: string;
    barStatus?: string;
  } | null>(null);
  const [fetchNonce, setFetchNonce] = useState(0);
  const [obZones, setObZones] = useState<OrderBlockZone[]>([]);
  const [primaryOb, setPrimaryOb] = useState<OrderBlockZone | null>(null);
  const [showObZones, setShowObZones] = useState(true);

  const chartRef = useRef<import("lightweight-charts").IChartApi | null>(null);
  const priceSeriesRef = useRef<import("lightweight-charts").ISeriesApi<"Candlestick"> | null>(null);
  const createdLinesRef = useRef<import("lightweight-charts").IPriceLine[]>([]);
  const [drawNonce, setDrawNonce] = useState(0);

  const reqSeqRef = useRef(0);
  const cleanSymbol = symbol.trim();
  const effectivePeriod = defaultPeriodForInterval(tf, dailyPeriod);

  const loadBars = useCallback(
    async (silent: boolean, forceRefresh: boolean) => {
      if (!cleanSymbol) return;
      const reqId = ++reqSeqRef.current;
      if (!silent) setStatus("loading");
      try {
        const resp = (await getChartData(cleanSymbol, effectivePeriod, tf, forceRefresh)) as ChartApiResponse;
        if (reqId !== reqSeqRef.current) return;
        setChartMeta({
          source: resp?.source,
          latestBar: resp?.latest_bar,
          fetchedAtIst: resp?.fetched_at_ist,
          barStatus: resp?.bar_status,
        });
        setObZones(Array.isArray(resp?.order_blocks) ? resp.order_blocks : []);
        setPrimaryOb(resp?.primary_order_block ?? null);
        const parsed = normalizeCandles(Array.isArray(resp?.data) ? resp.data : []);
        if (parsed.length === 0) {
          if (!silent) {
            setCandles([]);
            setStatus("empty");
          }
          return;
        }
        setCandles(parsed);
        setStatus("ready");
      } catch {
        if (reqId === reqSeqRef.current && !silent) {
          setCandles([]);
          setStatus("error");
        }
      }
    },
    [cleanSymbol, effectivePeriod, tf],
  );

  useEffect(() => {
    if (!cleanSymbol) return;
    void loadBars(false, fetchNonce > 0);
  }, [cleanSymbol, loadBars, fetchNonce]);

  const pollMs = tf === "1m" || tf === "5m" || tf === "15m" ? 15_000 : 60_000;
  useVisibleInterval(() => {
    const now = new Date();
    const istMin = (now.getUTCHours() * 60 + now.getUTCMinutes() + 330) % 1440;
    const istDate = new Date(now.getTime() + 330 * 60 * 1000);
    const day = istDate.getUTCDay();
    const inNseSession = day >= 1 && day <= 5 && istMin >= 9 * 60 && istMin <= 15 * 60 + 40;
    if (inNseSession || chartMeta?.barStatus === "FORMING") {
      void loadBars(true, true);
    }
  }, cleanSymbol ? pollMs : null);

  useEffect(() => {
    if (!candles || candles.length === 0) return;

    let chart: import("lightweight-charts").IChartApi | null = null;
    let disposed = false;
    let cleanupResize: (() => void) | null = null;

    (async () => {
      try {
        const { createChart, CandlestickSeries, HistogramSeries, ColorType } = await import("lightweight-charts");
        if (disposed || !priceRef.current) return;

        const styles = getComputedStyle(document.documentElement);
        const emerald = styles.getPropertyValue("--color-emerald-500").trim() || "#10b981";
        const rose = styles.getPropertyValue("--color-rose-500").trim() || "#f43f5e";
        const isDark = resolvedTheme === "dark" || document.documentElement.classList.contains("dark");
        const textColor = isDark ? "#cbd5e1" : "#334155";
        const gridColor = isDark ? "rgba(148,163,184,0.12)" : "rgba(15,23,42,0.08)";
        const isIntraday = tf !== "1d";

        chart = createChart(priceRef.current, {
          height,
          width: priceRef.current.clientWidth || 720,
          layout: {
            textColor,
            background: { type: ColorType.Solid, color: "transparent" },
            attributionLogo: true,
          },
          grid: {
            vertLines: { color: gridColor },
            horzLines: { color: gridColor },
          },
          rightPriceScale: { borderColor: gridColor },
          timeScale: {
            borderColor: gridColor,
            timeVisible: isIntraday,
            secondsVisible: false,
            tickMarkFormatter: (time: number) => {
              if (isIntraday) {
                const d = new Date((time + 5.5 * 3600) * 1000);
                return `${String(d.getUTCHours()).padStart(2, "0")}:${String(d.getUTCMinutes()).padStart(2, "0")}`;
              }
              return new Date(time * 1000).toLocaleDateString("en-IN", { day: "numeric", month: "short", timeZone: "UTC" });
            },
          },
          localization: {
            timeFormatter: (time: number) => {
              if (isIntraday) {
                const d = new Date((time + 5.5 * 3600) * 1000);
                const month = d.toLocaleString("en-US", { month: "short", timeZone: "UTC" });
                return `${d.getUTCDate()} ${month}, ${String(d.getUTCHours()).padStart(2, "0")}:${String(d.getUTCMinutes()).padStart(2, "0")}`;
              }
              return new Date(time * 1000).toLocaleDateString("en-IN", {
                day: "numeric",
                month: "short",
                year: "numeric",
                timeZone: "UTC",
              });
            },
          },
          crosshair: { mode: 0 },
          handleScroll: { mouseWheel: true, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false },
          handleScale: { mouseWheel: true, pinch: true, axisPressedMouseMove: true, axisDoubleClickReset: true },
        });

        const candleSeries = chart.addSeries(CandlestickSeries, {
          upColor: emerald,
          downColor: rose,
          borderVisible: false,
          wickUpColor: emerald,
          wickDownColor: rose,
        });
        candleSeries.setData(candles as never);

        const volumeSeries = chart.addSeries(HistogramSeries, {
          priceFormat: { type: "volume" },
          priceScaleId: "volume",
          lastValueVisible: false,
          priceLineVisible: false,
        });
        chart.priceScale("volume").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
        volumeSeries.setData(
          candles.map((c) => ({
            time: c.time,
            value: c.volume ?? 0,
            color: c.close >= c.open ? `${emerald}40` : `${rose}40`,
          })) as never,
        );

        chart.timeScale().fitContent();
        chartRef.current = chart;
        priceSeriesRef.current = candleSeries;
        createdLinesRef.current = [];
        setDrawNonce((n) => n + 1);

        const onResize = () => {
          if (chart && priceRef.current) chart.applyOptions({ width: priceRef.current.clientWidth });
        };
        window.addEventListener("resize", onResize);
        cleanupResize = () => window.removeEventListener("resize", onResize);
      } catch (err) {
        console.error("Chart build error:", err);
        if (!disposed) setStatus("error");
      }
    })();

    return () => {
      disposed = true;
      if (cleanupResize) cleanupResize();
      chartRef.current = null;
      priceSeriesRef.current = null;
      if (chart) {
        try {
          chart.remove();
        } catch {}
        chart = null;
      }
    };
  }, [candles, height, resolvedTheme, tf]);

  // Apply unique AquaPro quant overlays: Trade Plan, 2Y Support/Resistance, and Order Block zones.
  useEffect(() => {
    const priceSeries = priceSeriesRef.current;
    if (!priceSeries) return;
    for (const line of createdLinesRef.current) {
      try {
        priceSeries.removePriceLine(line);
      } catch {}
    }
    createdLinesRef.current = [];

    const addLine = (price: number | null | undefined, color: string, title: string, lineStyle = 2) => {
      if (price == null || !Number.isFinite(price) || price <= 0) return;
      try {
        createdLinesRef.current.push(
          priceSeries.createPriceLine({ price, color, lineWidth: 1, lineStyle, axisLabelVisible: true, title } as never),
        );
      } catch {}
    };

    if (tradePlanLines) {
      addLine(tradePlanLines.entry, "#3b82f6", "Entry");
      addLine(tradePlanLines.stopLoss, "#f43f5e", "SL");
      addLine(tradePlanLines.target1, "#10b981", "T1");
      addLine(tradePlanLines.target2, "#059669", "T2");
    }

    if (supportResistance) {
      if (supportResistance.resistances?.length) {
        supportResistance.resistances.forEach((r, idx) => addLine(r.level, "#ef4444", r.label || `R${idx + 1}`));
      } else {
        addLine(supportResistance.resistance, "#ef4444", "Resist");
      }
      if (supportResistance.supports?.length) {
        supportResistance.supports.forEach((s, idx) => addLine(s.level, "#10b981", s.label || `S${idx + 1}`));
      } else {
        addLine(supportResistance.support, "#10b981", "Support");
      }
      addLine(supportResistance.pivot, "#f59e0b", "PP", 3);
    }

    if (showObZones && obZones.length > 0) {
      for (const ob of obZones.slice(0, 2)) {
        const obColor = ob.bull ? "#10b981" : "#f43f5e";
        const tag = `${ob.bull ? "Bull" : "Bear"} OB ${ob.status === "IN_ZONE" ? "★" : ""}Q${ob.quality}`;
        addLine(ob.top, obColor, `${tag} Top`);
        addLine(ob.bot, obColor, `${tag} Bot`);
      }
      addLine(primaryOb?.ob_sl, "#f59e0b", "OB SL", 3);
    }
  }, [tradePlanLines, supportResistance, drawNonce, showObZones, obZones, primaryOb]);

  const zoom = (factor: number) => {
    const chart = chartRef.current;
    if (!chart) return;
    const ts = chart.timeScale();
    const range = ts.getVisibleLogicalRange();
    if (!range) return;
    const span = range.to - range.from;
    const center = (range.from + range.to) / 2;
    const newSpan = Math.max(8, span * factor);
    ts.setVisibleLogicalRange({ from: center - newSpan / 2, to: center + newSpan / 2 });
  };

  const latestCandle = candles?.length ? candles[candles.length - 1] : null;
  const prevCandle = candles && candles.length > 1 ? candles[candles.length - 2] : latestCandle;
  const delta = latestCandle && prevCandle ? latestCandle.close - prevCandle.close : 0;
  const deltaPct = prevCandle && prevCandle.close ? (delta / prevCandle.close) * 100 : 0;

  return (
    <Card className={embedded ? "border-0 shadow-none bg-transparent py-0 gap-1 rounded-none" : ""}>
      <CardHeader
        className={
          embedded
            ? "px-2.5 py-1.5 flex flex-row flex-wrap items-center justify-between gap-1.5 space-y-0"
            : "pb-2 flex flex-col items-stretch gap-2 space-y-0 lg:flex-row lg:items-center lg:justify-between"
        }
      >
        <div className="flex flex-wrap items-center gap-2 min-w-0">
          {!embedded && <CardTitle className="text-base font-semibold">{symbol.toUpperCase()} Levels</CardTitle>}
          {latestCandle && (
            <div className="flex flex-wrap items-center gap-1.5 text-xs tabular-nums">
              {!embedded && (
                <>
                  <span className="font-mono font-semibold text-sm">
                    ₹{latestCandle.close.toLocaleString("en-IN", { maximumFractionDigits: 2 })}
                  </span>
                  <span className={delta >= 0 ? "text-emerald-600 dark:text-emerald-400 font-medium" : "text-rose-600 dark:text-rose-400 font-medium"}>
                    {delta >= 0 ? "+" : ""}
                    {delta.toFixed(2)} ({delta >= 0 ? "+" : ""}
                    {deltaPct.toFixed(2)}%)
                  </span>
                </>
              )}
              {chartMeta?.source && (
                <Badge
                  variant="outline"
                  className="gap-1 px-1.5 py-0 text-[10px] font-normal text-muted-foreground"
                  title={chartMeta.fetchedAtIst ? `Synced ${chartMeta.fetchedAtIst}` : undefined}
                >
                  <span className="h-1.5 w-1.5 rounded-full bg-emerald-500 animate-pulse" />
                  {chartMeta.source.replace("_incremental", "")}
                  {chartMeta.latestBar ? ` · ${chartMeta.latestBar}` : ""}
                </Badge>
              )}
              {(tf === "2h" || tf === "4h") && chartMeta?.barStatus && (
                <Badge
                  variant="outline"
                  className={`px-1.5 py-0 text-[10px] font-mono ${
                    chartMeta.barStatus === "FORMING"
                      ? "border-amber-500/60 bg-amber-500/10 text-amber-600 dark:text-amber-400"
                      : "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-400"
                  }`}
                >
                  {chartMeta.barStatus}
                </Badge>
              )}
              {primaryOb && (
                <Badge
                  variant="outline"
                  className={`px-1.5 py-0 text-[10px] font-mono ${
                    primaryOb.bull
                      ? "border-emerald-500/50 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                      : "border-rose-500/50 bg-rose-500/10 text-rose-700 dark:text-rose-300"
                  }`}
                  title={`OB SL ₹${primaryOb.ob_sl ?? "-"} · Strength ${primaryOb.str ?? "-"}x`}
                >
                  {primaryOb.bull ? "Bull" : "Bear"} OB ₹{primaryOb.bot}–{primaryOb.top} · {primaryOb.status} · Q{primaryOb.quality}
                </Badge>
              )}
            </div>
          )}
        </div>

        <div className="flex items-center gap-2 overflow-x-auto pb-1 lg:overflow-visible lg:pb-0">
          <div className="flex shrink-0 items-center gap-0.5 rounded-lg bg-secondary p-0.5" role="group" aria-label="Timeframe">
            {INTERVALS.map((t) => (
              <button
                key={t}
                type="button"
                onClick={() => setTf(t)}
                className={`rounded-md px-2 py-1 text-xs font-medium uppercase transition-smooth ${
                  tf === t ? "bg-background shadow-sm text-foreground" : "text-muted-foreground hover:text-foreground"
                }`}
              >
                {t}
              </button>
            ))}
          </div>

          {(tf === "1d" || tf === "4h" || tf === "2h") && (
            <div className="flex shrink-0 items-center gap-0.5 rounded-lg bg-secondary p-0.5" role="group" aria-label="History window">
              {(tf === "1d" ? DAILY_PERIODS : INTRADAY_SWING_PERIODS).map((p) => {
                const activeP = defaultPeriodForInterval(tf, dailyPeriod);
                return (
                  <button
                    key={p}
                    type="button"
                    onClick={() => setDailyPeriod(p)}
                    className={`rounded-md px-2 py-1 text-xs font-medium transition-smooth ${
                      activeP === p ? "bg-background shadow-sm text-foreground" : "text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {p}
                  </button>
                );
              })}
            </div>
          )}

          {obZones.length > 0 && (
            <Button
              type="button"
              variant={showObZones ? "secondary" : "outline"}
              size="sm"
              onClick={() => setShowObZones((v) => !v)}
              className="gap-1.5 shrink-0"
              title="Toggle closed-candle Bull/Bear Order Block zones & OB SL"
            >
              OB Zones
              <Badge variant="outline" className="ml-0.5 px-1.5 py-0 text-[10px]">
                {obZones.length}
              </Badge>
            </Button>
          )}

          <a
            href={cviewUrl(cleanSymbol, tf)}
            className="inline-flex h-8 items-center gap-1 rounded-md border border-primary/40 bg-primary/10 px-2.5 text-xs font-medium text-primary hover:bg-primary/20 transition-colors shrink-0"
            title={`Open ${cleanSymbol} in ChartDesk (indicators, drawings, multi-layout & live DhanHQ v2)`}
          >
            <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
            Charts
          </a>

          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => setFetchNonce((n) => n + 1)}
            className="gap-1.5 shrink-0"
            aria-label="Refresh live bars"
            title="Pull latest bars"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${status === "loading" ? "animate-spin" : ""}`} aria-hidden="true" />
          </Button>
        </div>
      </CardHeader>

      <CardContent className={embedded ? "px-1.5 pb-1 pt-0" : undefined}>
        <div className="relative">
          <div ref={priceRef} className={`w-full ${status === "ready" ? "block" : "hidden"}`} />

          {status === "ready" && (
            <div className="absolute bottom-3 left-3 z-10 flex gap-1">
              <button
                type="button"
                onClick={() => zoom(0.6)}
                title="Zoom in"
                aria-label="Zoom in"
                className="flex h-7 w-7 items-center justify-center rounded-md border border-border/60 bg-background/80 backdrop-blur text-foreground shadow-sm hover:bg-secondary transition-smooth"
              >
                <Plus className="h-4 w-4" aria-hidden="true" />
              </button>
              <button
                type="button"
                onClick={() => zoom(1.6)}
                title="Zoom out"
                aria-label="Zoom out"
                className="flex h-7 w-7 items-center justify-center rounded-md border border-border/60 bg-background/80 backdrop-blur text-foreground shadow-sm hover:bg-secondary transition-smooth"
              >
                <Minus className="h-4 w-4" aria-hidden="true" />
              </button>
              <button
                type="button"
                onClick={() => chartRef.current?.timeScale().fitContent()}
                title="Reset zoom"
                aria-label="Reset zoom"
                className="flex h-7 w-7 items-center justify-center rounded-md border border-border/60 bg-background/80 backdrop-blur text-foreground shadow-sm hover:bg-secondary transition-smooth"
              >
                <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </div>
          )}

          {status === "loading" && (
            <div
              role="status"
              aria-busy="true"
              style={{ height: embedded ? height : 360 }}
              className="flex items-center justify-center rounded-lg border border-border/50 bg-muted/20 text-sm text-muted-foreground"
            >
              Loading {symbol.toUpperCase()} candles…
            </div>
          )}
          {status === "empty" && (
            <div
              style={{ height: embedded ? height : 360 }}
              className="flex items-center justify-center rounded-lg border border-dashed border-border/60 text-sm text-muted-foreground"
            >
              No candle data available for {symbol.toUpperCase()} ({tf}).
            </div>
          )}
          {status === "error" && (
            <div
              style={{ height: embedded ? height : 360 }}
              className="flex flex-col items-center justify-center gap-3 rounded-lg border border-dashed border-rose-500/40 text-sm text-rose-600 dark:text-rose-400"
            >
              <span>Could not load chart data for {symbol.toUpperCase()}.</span>
              <Button type="button" variant="outline" size="sm" onClick={() => setFetchNonce((n) => n + 1)}>
                Retry
              </Button>
            </div>
          )}
        </div>

        <div className="mt-1 flex items-center justify-between px-1 text-[10px] text-muted-foreground/75 font-mono">
          <span>
            Quant levels overlay · Full indicators &amp; drawings in{" "}
            <a href={cviewUrl(cleanSymbol, tf)} className="text-primary hover:underline">
              Charts ↗
            </a>
          </span>
          <a
            href="https://www.tradingview.com/lightweight-charts/"
            target="_blank"
            rel="noopener noreferrer"
            className="hover:text-foreground underline-offset-2 hover:underline"
          >
            TradingView Lightweight Charts™
          </a>
        </div>
      </CardContent>
    </Card>
  );
}
