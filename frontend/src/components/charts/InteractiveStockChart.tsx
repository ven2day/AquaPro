"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import {
  SlidersHorizontal,
  X,
  Maximize2,
  Minimize2,
  Plus,
  Minus,
  RotateCcw,
  Settings2,
  Trash2,
  RefreshCw,
} from "lucide-react";
import { useTheme } from "next-themes";
import { getChartData } from "@/lib/api";
import { useVisibleInterval } from "@/hooks/useVisibleInterval";
import { IndicatorPicker } from "./IndicatorPicker";
import { IndicatorSettings } from "./IndicatorSettings";
import { INDICATOR_BY_ID, mergeParams, type ParamValues } from "@/lib/indicator-registry";
import { fetchChartIndicators, type Candle } from "@/lib/indicators";
import type { OrderBlockZone } from "@/lib/store";

interface RawChartPoint {
  time: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume?: number;
}

interface ChartApiResponse {
  ticker?: string;
  period?: string;
  interval?: string;
  bar_status?: "FORMING" | "CLOSED" | string;
  source?: string;
  fetched_at?: string;
  fetched_at_ist?: string;
  latest_bar?: string;
  cache_hit?: boolean;
  data?: RawChartPoint[];
  order_blocks?: OrderBlockZone[];
  primary_order_block?: OrderBlockZone | null;
}

interface HLine {
  id: string;
  pane: string;
  price: number;
  color: string;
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

const STORAGE_KEY = "aquapro-chart-indicators";
const INTERVALS = ["1m", "5m", "15m", "1h", "2h", "4h", "1d"] as const;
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

function readSavedSetup(): { activeIds: string[]; params: Record<string, ParamValues> } {
  if (typeof window === "undefined") return { activeIds: [], params: {} };
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return { activeIds: [], params: {} };
    const parsed = JSON.parse(raw) as { activeIds?: unknown; params?: unknown };
    const activeIds = Array.isArray(parsed.activeIds)
      ? parsed.activeIds.filter((id): id is string => typeof id === "string" && Boolean(INDICATOR_BY_ID[id]))
      : [];
    const params =
      parsed.params && typeof parsed.params === "object"
        ? (parsed.params as Record<string, ParamValues>)
        : {};
    return { activeIds, params };
  } catch {
    return { activeIds: [], params: {} };
  }
}

export function InteractiveStockChart({
  symbol,
  height = 460,
  defaultInterval = "1d",
  defaultPeriod = "6mo",
  supportResistance,
  tradePlanLines,
  embedded = false,
}: InteractiveStockChartProps) {
  const { resolvedTheme } = useTheme();
  const priceRef = useRef<HTMLDivElement>(null);
  const containerRef = useRef<HTMLDivElement>(null);

  const [initialSetup] = useState(readSavedSetup);
  const [activeIds, setActiveIds] = useState<string[]>(initialSetup.activeIds);
  const [indicatorParams, setIndicatorParams] = useState<Record<string, ParamValues>>(initialSetup.params);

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

  const [isFullscreen, setIsFullscreen] = useState(false);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [settingsId, setSettingsId] = useState<string | null>(null);
  const [linesOpen, setLinesOpen] = useState(false);
  const [hLines, setHLines] = useState<HLine[]>([]);
  const [obZones, setObZones] = useState<OrderBlockZone[]>([]);
  const [primaryOb, setPrimaryOb] = useState<OrderBlockZone | null>(null);
  const [showObZones, setShowObZones] = useState(true);
  const [legend, setLegend] = useState<
    { top: number; rows: { name: string; values: { text: string; color: string }[] }[] }[]
  >([]);

  const chartRef = useRef<import("lightweight-charts").IChartApi | null>(null);
  const paneSeriesRef = useRef<Record<string, import("lightweight-charts").ISeriesApi<"Candlestick" | "Line">>>({});
  const createdLinesRef = useRef<
    {
      series: import("lightweight-charts").ISeriesApi<"Candlestick" | "Line">;
      line: import("lightweight-charts").IPriceLine;
    }[]
  >([]);
  const [drawNonce, setDrawNonce] = useState(0);

  // Persist user's active indicator selection & custom parameters.
  useEffect(() => {
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify({ activeIds, params: indicatorParams }));
    } catch {
      /* ignore storage errors */
    }
  }, [activeIds, indicatorParams]);

  const reqSeqRef = useRef(0);
  const latestIndicatorValueRef = useRef<Record<string, number>>({});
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

  // Fetch OHLCV bars whenever symbol, interval, or period changes, plus live background polling.
  useEffect(() => {
    if (!cleanSymbol) return;
    void loadBars(false, fetchNonce > 0);
  }, [cleanSymbol, loadBars, fetchNonce]);

  const pollMs = tf === "1m" || tf === "5m" || tf === "15m" ? 15_000 : 60_000;
  useVisibleInterval(() => {
    // Only poll live force-refresh bars when market is open in IST (09:00-15:40 Mon-Fri)
    const now = new Date();
    const istMin = ((now.getUTCHours() * 60 + now.getUTCMinutes() + 330) % 1440);
    const istDate = new Date(now.getTime() + 330 * 60 * 1000);
    const day = istDate.getUTCDay();
    const inNseSession = day >= 1 && day <= 5 && istMin >= 9 * 60 && istMin <= 15 * 60 + 40;
    if (inNseSession || chartMeta?.barStatus === "FORMING") {
      void loadBars(true, true);
    }
  }, cleanSymbol ? pollMs : null);

  // Build Lightweight Charts v5 instance with overlays + separate sub-panes.
  useEffect(() => {
    if (!candles || candles.length === 0) return;

    let chart: import("lightweight-charts").IChartApi | null = null;
    let disposed = false;
    let cleanupResize: (() => void) | null = null;

    (async () => {
      try {
        const LWC = await import("lightweight-charts");
        const { createChart, CandlestickSeries, HistogramSeries, LineSeries, ColorType } = LWC;
        if (disposed || !priceRef.current) return;

        const styles = getComputedStyle(document.documentElement);
        const emerald = styles.getPropertyValue("--color-emerald-500").trim() || "#10b981";
        const rose = styles.getPropertyValue("--color-rose-500").trim() || "#f43f5e";
        const isDark = resolvedTheme === "dark" || document.documentElement.classList.contains("dark");
        const textColor = isDark ? "#cbd5e1" : "#334155";
        const gridColor = isDark ? "rgba(148,163,184,0.12)" : "rgba(15,23,42,0.08)";

        const separateActive = activeIds
          .map((id) => INDICATOR_BY_ID[id])
          .filter((d) => d && d.pane === "separate");

        const baseHeight = document.fullscreenElement
          ? Math.max(400, window.innerHeight - 140)
          : height + separateActive.length * 125;

        const isIntraday = tf !== "1d";

        chart = createChart(priceRef.current, {
          height: baseHeight,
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
                const hh = String(d.getUTCHours()).padStart(2, "0");
                const mm = String(d.getUTCMinutes()).padStart(2, "0");
                return `${hh}:${mm}`;
              }
              const d = new Date(time * 1000);
              return d.toLocaleDateString("en-IN", { day: "numeric", month: "short", timeZone: "UTC" });
            },
          },
          localization: {
            timeFormatter: (time: number) => {
              if (isIntraday) {
                const d = new Date((time + 5.5 * 3600) * 1000);
                const day = d.getUTCDate();
                const month = d.toLocaleString("en-US", { month: "short", timeZone: "UTC" });
                const hh = String(d.getUTCHours()).padStart(2, "0");
                const mm = String(d.getUTCMinutes()).padStart(2, "0");
                return `${day} ${month}, ${hh}:${mm}`;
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
          handleScroll: {
            mouseWheel: true,
            pressedMouseMove: true,
            horzTouchDrag: true,
            vertTouchDrag: false,
          },
          handleScale: {
            mouseWheel: true,
            pinch: true,
            axisPressedMouseMove: true,
            axisDoubleClickReset: true,
          },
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

        chartRef.current = chart;

        const legendByPane: Record<number, { name: string; values: { text: string; color: string }[] }[]> = {};
        const codeOf = (nm: string) => {
          const m = nm.match(/\(([^)]+)\)\s*$/);
          return m ? m[1] : nm;
        };
        const settingsStr = (def: (typeof INDICATOR_BY_ID)[string], pv: ParamValues) =>
          (def.params || [])
            .filter((s) => s.control === "number")
            .filter((s) => !(s.key === "smoothingLength" && pv["smoothingType"] === "none"))
            .map((s) => pv[s.key])
            .join(" ");
        const fmt = (n: number) =>
          Math.abs(n) >= 1000 ? n.toLocaleString("en-IN", { maximumFractionDigits: 0 }) : n.toFixed(2);

        let nextPane = 1;
        const paneSeries: Record<string, import("lightweight-charts").ISeriesApi<"Candlestick" | "Line">> = {
          price: candleSeries,
        };

        const activeSpecs = activeIds
          .map((id) => {
            const def = INDICATOR_BY_ID[id];
            return def ? { id, params: mergeParams(def, indicatorParams[id]) } : null;
          })
          .filter((x): x is { id: string; params: ParamValues } => x !== null);
        const computedSeries = await fetchChartIndicators(candles, activeSpecs);
        if (disposed || !chart) return;
        const latestVals: Record<string, number> = {};

        for (const id of activeIds) {
          const def = INDICATOR_BY_ID[id];
          if (!def) continue;
          const pv = mergeParams(def, indicatorParams[id]);
          const lines = computedSeries[id] ?? [];
          const firstData = lines[0]?.data;
          if (firstData && firstData.length) {
            latestVals[id] = firstData[firstData.length - 1].value;
          }
          const paneIndex = def.pane === "price" ? 0 : nextPane++;

          let firstSeries: import("lightweight-charts").ISeriesApi<"Line"> | null = null;
          for (const ln of lines) {
            const s = chart.addSeries(
              LineSeries,
              {
                color: ln.color,
                lineWidth: 2,
                priceLineVisible: false,
                lastValueVisible: def.pane !== "price",
              },
              paneIndex,
            );
            s.setData(ln.data as never);
            if (!firstSeries) firstSeries = s;
          }
          if (def.pane === "separate" && firstSeries) paneSeries[id] = firstSeries;

          const code = codeOf(def.name);
          const setStr = settingsStr(def, pv);
          const values = lines.map((ln) => {
            const last = ln.data.length ? ln.data[ln.data.length - 1].value : null;
            return { text: last != null ? fmt(last) : "—", color: ln.color };
          });
          (legendByPane[paneIndex] ||= []).push({
            name: setStr ? `${code} ${setStr}` : code,
            values,
          });
        }

        chart.timeScale().fitContent();
        paneSeriesRef.current = paneSeries;
        latestIndicatorValueRef.current = latestVals;
        createdLinesRef.current = [];
        setDrawNonce((n) => n + 1);

        const paneKeys = Object.keys(legendByPane).map(Number);
        requestAnimationFrame(() => {
          if (disposed || !chart) return;
          try {
            const panes = chart.panes();
            const tops: number[] = [];
            let cum = 0;
            for (let i = 0; i < panes.length; i++) {
              tops[i] = cum;
              cum += panes[i].getHeight();
            }
            setLegend(
              paneKeys.map((idx) => ({
                top: tops[idx] ?? 0,
                rows: legendByPane[idx],
              })),
            );
          } catch {
            const rows = Object.values(legendByPane).flat();
            setLegend(rows.length ? [{ top: 0, rows }] : []);
          }
        });

        const onResize = () => {
          if (chart && priceRef.current) {
            chart.applyOptions({ width: priceRef.current.clientWidth });
          }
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
      if (chart) {
        try {
          chart.remove();
        } catch {}
        chart = null;
      }
    };
  }, [candles, activeIds, height, isFullscreen, indicatorParams, resolvedTheme, tf]);

  // Apply custom horizontal support/resistance lines & optional trade plan lines on top of rebuilt panes.
  useEffect(() => {
    for (const { series, line } of createdLinesRef.current) {
      try {
        series.removePriceLine(line);
      } catch {
        /* ignore */
      }
    }
    createdLinesRef.current = [];
    const priceSeries = paneSeriesRef.current.price;
    if (priceSeries && tradePlanLines) {
      const planSpecs: { price?: number | null; color: string; title: string }[] = [
        { price: tradePlanLines.entry, color: "#3b82f6", title: "Entry" },
        { price: tradePlanLines.stopLoss, color: "#f43f5e", title: "SL" },
        { price: tradePlanLines.target1, color: "#10b981", title: "T1" },
        { price: tradePlanLines.target2, color: "#059669", title: "T2" },
      ];
      for (const spec of planSpecs) {
        if (spec.price == null || !Number.isFinite(spec.price) || spec.price <= 0) continue;
        try {
          const line = priceSeries.createPriceLine({
            price: spec.price,
            color: spec.color,
            lineWidth: 1,
            lineStyle: 2,
            axisLabelVisible: true,
            title: spec.title,
          } as never);
          createdLinesRef.current.push({ series: priceSeries, line });
        } catch {
          /* ignore */
        }
      }
    }
    if (priceSeries && supportResistance) {
      const srSpecs: { price?: number; color: string; title: string; lineStyle?: number }[] = [];
      if (supportResistance.resistances && supportResistance.resistances.length > 0) {
        supportResistance.resistances.forEach((r, idx) => {
          srSpecs.push({ price: r.level, color: "#ef4444", title: r.label || `R${idx + 1}`, lineStyle: 2 });
        });
      } else if (supportResistance.resistance) {
        srSpecs.push({ price: supportResistance.resistance, color: "#ef4444", title: "Resist", lineStyle: 2 });
      }
      if (supportResistance.supports && supportResistance.supports.length > 0) {
        supportResistance.supports.forEach((s, idx) => {
          srSpecs.push({ price: s.level, color: "#10b981", title: s.label || `S${idx + 1}`, lineStyle: 2 });
        });
      } else if (supportResistance.support) {
        srSpecs.push({ price: supportResistance.support, color: "#10b981", title: "Support", lineStyle: 2 });
      }
      if (supportResistance.pivot && Number.isFinite(supportResistance.pivot)) {
        srSpecs.push({ price: supportResistance.pivot, color: "#f59e0b", title: "PP", lineStyle: 3 });
      }
      for (const spec of srSpecs) {
        if (!spec.price || !Number.isFinite(spec.price) || spec.price <= 0) continue;
        try {
          const line = priceSeries.createPriceLine({
            price: spec.price,
            color: spec.color,
            lineWidth: 1,
            lineStyle: spec.lineStyle ?? 2,
            axisLabelVisible: true,
            title: spec.title,
          } as never);
          createdLinesRef.current.push({ series: priceSeries, line });
        } catch {
          /* ignore */
        }
      }
    }
    if (priceSeries && showObZones && obZones.length > 0) {
      for (const ob of obZones.slice(0, 2)) {
        const obColor = ob.bull ? "#10b981" : "#f43f5e";
        const tag = `${ob.bull ? "Bull" : "Bear"} OB ${ob.status === "IN_ZONE" ? "★" : ""}Q${ob.quality}`;
        for (const spec of [
          { price: ob.top, title: `${tag} Top` },
          { price: ob.bot, title: `${tag} Bot` },
        ]) {
          if (!Number.isFinite(spec.price) || spec.price <= 0) continue;
          try {
            const line = priceSeries.createPriceLine({
              price: spec.price,
              color: obColor,
              lineWidth: 1,
              lineStyle: 2,
              axisLabelVisible: true,
              title: spec.title,
            } as never);
            createdLinesRef.current.push({ series: priceSeries, line });
          } catch {
            /* ignore */
          }
        }
      }
      if (primaryOb?.ob_sl && Number.isFinite(primaryOb.ob_sl) && primaryOb.ob_sl > 0) {
        try {
          const slLine = priceSeries.createPriceLine({
            price: primaryOb.ob_sl,
            color: "#f59e0b",
            lineWidth: 1,
            lineStyle: 3,
            axisLabelVisible: true,
            title: "OB SL",
          } as never);
          createdLinesRef.current.push({ series: priceSeries, line: slLine });
        } catch {
          /* ignore */
        }
      }
    }
    for (const hl of hLines) {
      const series = paneSeriesRef.current[hl.pane];
      if (!series) continue;
      try {
        const line = series.createPriceLine({
          price: hl.price,
          color: hl.color,
          lineWidth: 1,
          lineStyle: 2,
          axisLabelVisible: true,
          title: "",
        } as never);
        createdLinesRef.current.push({ series, line });
      } catch {
        /* ignore */
      }
    }
  }, [hLines, tradePlanLines, supportResistance, drawNonce, showObZones, obZones, primaryOb]);

  // Track native fullscreen changes cleanly.
  useEffect(() => {
    const onFsChange = () => {
      setIsFullscreen(Boolean(document.fullscreenElement));
      setTimeout(() => window.dispatchEvent(new Event("resize")), 60);
    };
    document.addEventListener("fullscreenchange", onFsChange);
    return () => document.removeEventListener("fullscreenchange", onFsChange);
  }, []);

  const round2 = (n: number) => Math.round(n * 100) / 100;
  const addHLine = (pane: string, presetPrice?: number, color = "#eab308") => {
    let price = presetPrice ?? 0;
    if (!presetPrice) {
      if (pane === "price") {
        price = candles?.length ? candles[candles.length - 1].close : 0;
      } else {
        price = latestIndicatorValueRef.current[pane] ?? 0;
      }
    }
    setHLines((prev) => [
      ...prev,
      { id: `${Date.now()}-${Math.random().toString(36).slice(2, 6)}`, pane, price: round2(price), color },
    ]);
  };

  const toggle = (id: string) =>
    setActiveIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));

  const applyPreset = (ids: string[]) => {
    setActiveIds((prev) => Array.from(new Set([...prev, ...ids])));
    setPickerOpen(false);
  };

  const updateParams = (id: string, params: ParamValues) =>
    setIndicatorParams((prev) => ({ ...prev, [id]: params }));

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

  const linePaneOptions = [
    { key: "price", label: "Price" },
    ...activeIds
      .map((id) => INDICATOR_BY_ID[id])
      .filter((d) => d && d.pane === "separate")
      .map((d) => ({ key: d.id, label: d.name.replace(/ \(.*\)/, "") })),
  ];

  const latestCandle = candles && candles.length ? candles[candles.length - 1] : null;
  const prevCandle = candles && candles.length > 1 ? candles[candles.length - 2] : latestCandle;
  const delta = latestCandle && prevCandle ? latestCandle.close - prevCandle.close : 0;
  const deltaPct = prevCandle && prevCandle.close ? (delta / prevCandle.close) * 100 : 0;

  return (
    <div
      ref={containerRef}
      className={isFullscreen ? "bg-background p-3 overflow-auto h-screen w-screen relative" : ""}
    >
      <Card
        className={
          isFullscreen
            ? "h-full border-0 shadow-none"
            : embedded
              ? "border-0 shadow-none bg-transparent py-0 gap-1 rounded-none"
              : ""
        }
      >
        <CardHeader
          className={
            embedded && !isFullscreen
              ? "px-2.5 py-1.5 flex flex-row flex-wrap items-center justify-between gap-1.5 space-y-0"
              : "pb-2 flex flex-col items-stretch gap-2 space-y-0 lg:flex-row lg:items-center lg:justify-between"
          }
        >
          <div className="flex flex-wrap items-center gap-2 min-w-0">
            {!(embedded && !isFullscreen) && (
              <CardTitle className="text-base font-semibold">{symbol.toUpperCase()} Chart</CardTitle>
            )}
            {latestCandle && (
              <div className="flex flex-wrap items-center gap-1.5 text-xs tabular-nums">
                {!(embedded && !isFullscreen) && (
                  <>
                    <span className="font-mono font-semibold text-sm">
                      ₹{latestCandle.close.toLocaleString("en-IN", { maximumFractionDigits: 2 })}
                    </span>
                    <span
                      className={
                        delta >= 0
                          ? "text-emerald-600 dark:text-emerald-400 font-medium"
                          : "text-rose-600 dark:text-rose-400 font-medium"
                      }
                    >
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
                    LIVE · {chartMeta.source.replace("_incremental", "")}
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
            {/* Timeframe switcher */}
            <div className="flex shrink-0 items-center gap-0.5 rounded-lg bg-secondary p-0.5" role="group" aria-label="Timeframe">
              {INTERVALS.map((t) => (
                <button
                  key={t}
                  type="button"
                  onClick={() => setTf(t)}
                  className={`rounded-md px-2 py-1 text-xs font-medium uppercase transition-smooth ${
                    tf === t
                      ? "bg-background shadow-sm text-foreground"
                      : "text-muted-foreground hover:text-foreground"
                  }`}
                >
                  {t}
                </button>
              ))}
            </div>

            {/* Period switcher for 2H / 4H / 1D */}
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
                        activeP === p
                          ? "bg-background shadow-sm text-foreground"
                          : "text-muted-foreground hover:text-foreground"
                      }`}
                    >
                      {p}
                    </button>
                  );
                })}
              </div>
            )}

            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => setPickerOpen(true)}
              className="gap-1.5 shrink-0"
            >
              <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
              Indicators
              {activeIds.length > 0 && (
                <Badge variant="secondary" className="ml-1 px-1.5 py-0 text-[10px]">
                  {activeIds.length}
                </Badge>
              )}
            </Button>

            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => setLinesOpen(true)}
              className="gap-1.5 shrink-0"
            >
              <span className="text-base leading-none" aria-hidden="true">—</span>
              Lines
              {hLines.length > 0 && (
                <Badge variant="secondary" className="ml-1 px-1.5 py-0 text-[10px]">
                  {hLines.length}
                </Badge>
              )}
            </Button>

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

            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => {
                const el = containerRef.current;
                if (!el) return;
                if (!document.fullscreenElement) el.requestFullscreen?.().catch(() => {});
                else document.exitFullscreen?.().catch(() => {});
              }}
              className="gap-1.5 shrink-0"
              aria-label={isFullscreen ? "Exit fullscreen" : "Fullscreen"}
              title={isFullscreen ? "Exit fullscreen" : "Fullscreen"}
            >
              {isFullscreen ? (
                <Minimize2 className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <Maximize2 className="h-3.5 w-3.5" aria-hidden="true" />
              )}
            </Button>
          </div>
        </CardHeader>

        <CardContent className={embedded && !isFullscreen ? "px-1.5 pb-1 pt-0" : undefined}>
          {/* Active indicator chips */}
          {activeIds.length > 0 && (
            <div className={`flex flex-wrap gap-1.5 ${embedded && !isFullscreen ? "mb-1.5" : "mb-3"}`}>
              {activeIds.map((id) => {
                const def = INDICATOR_BY_ID[id];
                if (!def) return null;
                const hasSettings = !!def.params && def.params.length > 0;
                return (
                  <span
                    key={id}
                    className="inline-flex items-center gap-1 rounded-full bg-secondary px-2.5 py-0.5 text-xs"
                  >
                    {def.name.replace(/ \(.*\)/, "")}
                    {hasSettings && (
                      <button
                        type="button"
                        onClick={() => setSettingsId(id)}
                        title={`Configure ${def.name}`}
                        aria-label={`Configure ${def.name}`}
                        className="text-muted-foreground hover:text-foreground transition-smooth"
                      >
                        <Settings2 className="h-3 w-3" aria-hidden="true" />
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => toggle(id)}
                      title={`Remove ${def.name}`}
                      aria-label={`Remove ${def.name}`}
                      className="text-muted-foreground hover:text-foreground transition-smooth"
                    >
                      <X className="h-3 w-3" aria-hidden="true" />
                    </button>
                  </span>
                );
              })}
            </div>
          )}

          <div className="relative">
            <div
              ref={priceRef}
              className={`w-full ${status === "ready" ? "block" : "hidden"}`}
            />

            {/* Top-left pane legend overlays */}
            {status === "ready" && legend.length > 0 && (
              <div className="pointer-events-none absolute inset-0 z-[5]">
                {legend.map((pane, i) => (
                  <div
                    key={i}
                    className="absolute left-2 flex flex-col gap-0.5 bg-background/55 backdrop-blur-[2px] rounded px-1.5 py-0.5"
                    style={{ top: pane.top + 4 }}
                  >
                    {pane.rows.map((row, j) => (
                      <div key={j} className="flex items-center gap-1.5 text-[11px] leading-tight tabular-nums">
                        <span className="text-muted-foreground font-medium">{row.name}</span>
                        {row.values.map((v, k) => (
                          <span key={k} style={{ color: v.color }} className="font-semibold">
                            {v.text}
                          </span>
                        ))}
                      </div>
                    ))}
                  </div>
                ))}
              </div>
            )}

            {/* Floating zoom controls */}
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
                style={{ height: embedded && !isFullscreen ? height : 360 }}
                className="flex items-center justify-center rounded-lg border border-border/50 bg-muted/20 text-sm text-muted-foreground"
              >
                Loading {symbol.toUpperCase()} candles…
              </div>
            )}
            {status === "empty" && (
              <div
                style={{ height: embedded && !isFullscreen ? height : 360 }}
                className="flex items-center justify-center rounded-lg border border-dashed border-border/60 text-sm text-muted-foreground"
              >
                No candle data available for {symbol.toUpperCase()} ({tf}).
              </div>
            )}
            {status === "error" && (
              <div
                style={{ height: embedded && !isFullscreen ? height : 360 }}
                className="flex flex-col items-center justify-center gap-3 rounded-lg border border-dashed border-rose-500/40 text-sm text-rose-600 dark:text-rose-400"
              >
                <span>Could not load chart data for {symbol.toUpperCase()}.</span>
                <Button type="button" variant="outline" size="sm" onClick={() => setFetchNonce((n) => n + 1)}>
                  Retry
                </Button>
              </div>
            )}
          </div>

          {embedded && !isFullscreen ? (
            <div className="mt-0.5 flex items-center justify-between px-1 text-[10px] text-muted-foreground/70 font-mono">
              <span>DhanHQ v2 / cached OHLCV</span>
              <a
                href="https://www.tradingview.com/lightweight-charts/"
                target="_blank"
                rel="noopener noreferrer"
                className="hover:text-foreground underline-offset-2 hover:underline"
              >
                TradingView Lightweight Charts™
              </a>
            </div>
          ) : (
            <p className="text-[11px] text-muted-foreground/80 mt-2">
              Add overlays &amp; oscillators via <strong>Indicators</strong> (40+ AquaPro indicators + strategy presets). Powered by DhanHQ v2 / cached OHLCV and{" "}
              <a
                href="https://www.tradingview.com/lightweight-charts/"
                target="_blank"
                rel="noopener noreferrer"
                className="underline hover:text-foreground"
              >
                TradingView Lightweight Charts™
              </a>
              .
            </p>
          )}
        </CardContent>

        <IndicatorPicker
          open={pickerOpen}
          onOpenChange={setPickerOpen}
          activeIds={activeIds}
          onToggle={toggle}
          onApplyPreset={applyPreset}
          portalContainer={isFullscreen ? containerRef.current : undefined}
        />

        <IndicatorSettings
          key={settingsId || "none"}
          def={settingsId ? INDICATOR_BY_ID[settingsId] : null}
          open={settingsId !== null}
          onOpenChange={(o) => {
            if (!o) setSettingsId(null);
          }}
          values={settingsId ? mergeParams(INDICATOR_BY_ID[settingsId], indicatorParams[settingsId]) : {}}
          onChange={(params) => {
            if (settingsId) updateParams(settingsId, params);
          }}
          portalContainer={isFullscreen ? containerRef.current : undefined}
        />

        <Dialog open={linesOpen} onOpenChange={setLinesOpen}>
          <DialogContent className="max-w-sm" portalContainer={isFullscreen ? containerRef.current : undefined}>
            <DialogHeader>
              <DialogTitle className="text-base">Horizontal Lines</DialogTitle>
            </DialogHeader>

            <div className="space-y-3">
              <p className="text-xs text-muted-foreground">
                Add support/resistance levels on the price chart or an oscillator pane.
              </p>

              <div className="flex flex-wrap gap-1.5">
                {linePaneOptions.map((opt) => (
                  <Button
                    key={opt.key}
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => addHLine(opt.key)}
                    className="gap-1"
                  >
                    <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                    {opt.label}
                  </Button>
                ))}
                {supportResistance?.support ? (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => addHLine("price", supportResistance.support, "#10b981")}
                    className="gap-1"
                  >
                    <Plus className="h-3.5 w-3.5 text-emerald-600" aria-hidden="true" />
                    Support ₹{supportResistance.support}
                  </Button>
                ) : null}
                {supportResistance?.resistance ? (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => addHLine("price", supportResistance.resistance, "#f43f5e")}
                    className="gap-1"
                  >
                    <Plus className="h-3.5 w-3.5 text-rose-600" aria-hidden="true" />
                    Resistance ₹{supportResistance.resistance}
                  </Button>
                ) : null}
              </div>

              {hLines.length === 0 ? (
                <p className="text-sm text-muted-foreground py-2">No lines yet.</p>
              ) : (
                <div className="space-y-2">
                  {hLines.map((l) => {
                    const paneLabel =
                      linePaneOptions.find((o) => o.key === l.pane)?.label ??
                      (l.pane === "price" ? "Price" : l.pane);
                    return (
                      <div key={l.id} className="flex items-center gap-2">
                        <input
                          type="color"
                          aria-label="Line color"
                          value={l.color}
                          onChange={(e) =>
                            setHLines((prev) =>
                              prev.map((x) => (x.id === l.id ? { ...x, color: e.target.value } : x)),
                            )
                          }
                          className="h-8 w-9 cursor-pointer rounded-md border border-input bg-background p-1"
                        />
                        <span className="text-xs text-muted-foreground w-16 truncate">{paneLabel}</span>
                        <Input
                          type="number"
                          step="0.01"
                          aria-label="Line price level"
                          value={String(l.price)}
                          onChange={(e) => {
                            const val = Number(e.target.value);
                            setHLines((prev) =>
                              prev.map((x) => (x.id === l.id ? { ...x, price: val } : x)),
                            );
                          }}
                          className="h-8 flex-1"
                        />
                        <button
                          type="button"
                          onClick={() => setHLines((prev) => prev.filter((x) => x.id !== l.id))}
                          title="Remove line"
                          aria-label="Remove line"
                          className="text-muted-foreground hover:text-rose-500 transition-smooth"
                        >
                          <Trash2 className="h-4 w-4" aria-hidden="true" />
                        </button>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          </DialogContent>
        </Dialog>
      </Card>
    </div>
  );
}
