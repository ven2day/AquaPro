"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { getSymbolSwingHistory } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { errorMessage } from "@/lib/utils";
import { Activity, ArrowDownRight, ArrowUpRight, Calendar, Loader2, RefreshCw, Target } from "lucide-react";

type HitRateEntry = {
  label: string;
  threshold_pct: number;
  threshold_inr?: number;
  hits: number;
  total: number;
  rate_pct: number;
};

type YearlyRow = {
  year: number;
  trading_days: number;
  weeks_count: number;
  year_low: number;
  low_date: string;
  year_high: number;
  high_date: string;
  year_return_pct: number;
  med_week_swing_pct: number;
  med_week_swing_inr: number;
  hit_7pct_rate: number;
  hit_10pct_rate: number;
  hit_bench_rate: number;
};

type WeekRow = {
  year: number;
  week_start: string;
  week_end: string;
  week_low: number;
  low_date: string;
  week_high: number;
  high_date: string;
  swing_pct: number;
  swing_inr: number;
  close_return_pct: number;
};

type PricePoint = {
  d: string;
  c: number;
  x: number;
};

type ZigZagPivot = {
  date: string;
  x: number;
  type: "LOW" | "HIGH";
  price: number;
  leg_pct: number | null;
  leg_inr: number | null;
  days: number | null;
  forming?: boolean;
};

type ZigZagThresholdData = {
  threshold_pct: number;
  pivots: ZigZagPivot[];
  summary: {
    swings_count?: number;
    up_swings?: number;
    avg_up_pct?: number;
    avg_up_days?: number;
    down_swings?: number;
    avg_down_pct?: number;
    avg_down_days?: number;
  };
};

export type HorizonStats = {
  start_date: string;
  end_date: string;
  bars: number;
  weeks_count: number;
  period_extremes: {
    low_price: number;
    low_date: string;
    pct_above_low: number;
    inr_above_low: number;
    high_price: number;
    high_date: string;
    pct_below_high: number;
    inr_below_high: number;
    position_in_range_pct: number;
  };
  weekly_accuracy: {
    min_pct: number;
    p25_pct: number;
    p25_inr: number;
    median_pct: number;
    median_inr: number;
    avg_pct: number;
    avg_inr: number;
    p75_pct: number;
    p75_inr: number;
    max_pct: number;
    hit_rates: HitRateEntry[];
  };
  price_series?: PricePoint[];
  zigzag?: Record<string, ZigZagThresholdData>;
  predicted_zigzag?: Array<{
    x: number;
    date: string;
    origin_date: string;
    price_then: number;
    price: number;
    type: "PRED_TOP" | "PRED_BOTTOM";
    bias: string;
    actual_val: number;
    err_pct: number;
    hit: boolean;
  }>;
  next_swing_projection?: {
    bias: string;
    conviction_tier?: string;
    upside_prob_pct?: number;
    downside_prob_pct?: number;
    tb_bull_prob_pct?: number | null;
    ml_used?: boolean;
    oos_fold_verified?: boolean;
    regime?: string;
    active_zigzag_pct?: string;
    confluence_signals?: string[];
    headline: string;
    current_leg: {
      state: string;
      anchor_type: string;
      anchor_price: number;
      anchor_date: string;
      move_from_anchor_pct: number;
      days_elapsed: number;
    };
    projected_top: {
      target_price: number;
      zone_low: number;
      zone_high: number;
      upside_pct: number;
      upside_inr: number;
      eta_trading_days: number;
      zigzag_avg_target: number;
      sr_resistance_r1: number | null;
      sr_resistance_r2: number | null;
      atr_target_1: number;
      lgbm_quantile_mid?: number | null;
    };
    projected_bottom: {
      target_price: number;
      zone_low: number;
      zone_high: number;
      downside_pct: number;
      downside_inr: number;
      eta_trading_days: number;
      zigzag_avg_pullback: number;
      sr_support_s1: number | null;
      sr_support_s2: number | null;
      atr_stop_2x: number;
      lgbm_quantile_mid?: number | null;
    };
    drivers: {
      score: number;
      rsi: number;
      supertrend: string;
      macd: string;
      adx: number;
      reversal_prob: number;
    };
  };
  walkforward_backtest?: {
    total_checkpoints: number;
    horizon_days: number;
    top_zone_hit_rate: number;
    top_mid_hit_rate: number;
    bottom_zone_hit_rate: number;
    support_held_rate: number;
    bias_accuracy_pct: number;
    directional_called_count?: number;
    directional_called_accuracy_pct?: number;
    high_conviction_count?: number;
    high_conviction_accuracy_pct?: number;
    oos_ml_checkpoints?: number;
    top_first_count: number;
    bottom_first_count: number;
    neither_count: number;
    mae_top_pct: number;
    mae_bottom_pct: number;
    baseline_comparison?: {
      legacy_bias_accuracy_pct: number;
      legacy_directional_accuracy_pct: number;
      legacy_top_zone_hit_rate: number;
      legacy_support_held_rate: number;
      legacy_mae_top_pct: number;
      legacy_mae_bottom_pct: number;
      bias_gain_pct: number;
      directional_gain_pct: number;
      mae_top_improvement_pct: number;
      mae_bottom_improvement_pct: number;
    } | null;
    rows: Array<{
      date: string;
      price: number;
      bias: string;
      pred_top: number;
      pred_top_zone: [number, number];
      pred_bottom: number;
      pred_bottom_zone: [number, number];
      actual_high_20d: number;
      actual_low_20d: number;
      actual_close_20d: number;
      actual_ret_20d_pct: number;
      top_err_pct: number;
      bottom_err_pct: number;
      top_zone_hit: boolean;
      top_mid_hit: boolean;
      bottom_zone_hit: boolean;
      support_held: boolean;
      first_hit: "TOP_FIRST" | "BOTTOM_FIRST" | "NEITHER";
      first_hit_days: number | null;
      bias_matched: boolean;
    }>;
  };
  yearly_breakdown: YearlyRow[];
  recent_weeks: WeekRow[];
};

type SwingHistoryPayload = {
  symbol: string;
  sector?: string;
  current_price: number;
  latest_date: string;
  years_available: number;
  benchmark_1y_5d_pct: number;
  benchmark_1y_5d_inr: number;
  consistency: "CONSISTENT" | "ELEVATED_RECENTLY" | "MODERATE";
  verdict: string;
  technical_snapshot?: {
    score: number;
    recommendation: string;
    trend_bias: string;
    reversal_prob: number;
    rsi?: number | null;
    macd_signal?: string;
    supertrend_signal?: string;
    adx_value?: number | null;
    fib_golden?: number | null;
    atr_pct?: number | null;
    pivots?: Record<string, number>;
  };
  horizons: Record<string, HorizonStats>;
};

const HORIZON_LABELS: { key: string; label: string }[] = [
  { key: "1y", label: "1 Year" },
  { key: "2y", label: "2 Years" },
  { key: "3y", label: "3 Years" },
  { key: "5y", label: "5 Years" },
];

const ZIGZAG_THRESHOLDS = ["5", "7", "10", "15"] as const;

export function ZigZagSwingChart({
  priceSeries,
  zigzagData,
  predictedZigZag,
  projection,
  lowPrice,
  highPrice,
  currentPrice,
  threshold,
  onThresholdChange,
  fullPage = false,
}: {
  priceSeries: PricePoint[];
  zigzagData?: ZigZagThresholdData;
  predictedZigZag?: HorizonStats["predicted_zigzag"];
  projection?: HorizonStats["next_swing_projection"];
  lowPrice: number;
  highPrice: number;
  currentPrice: number;
  threshold: string;
  onThresholdChange: (t: string) => void;
  fullPage?: boolean;
}) {
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null);
  const [hoveredPredIdx, setHoveredPredIdx] = useState<number | null>(null);
  const [showPredOverlay, setShowPredOverlay] = useState<boolean>(true);
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const pivots = useMemo(() => zigzagData?.pivots || [], [zigzagData]);
  const predPoints = useMemo(() => predictedZigZag || [], [predictedZigZag]);

  useEffect(() => {
    setHoveredIdx(null);
    setHoveredPredIdx(null);
  }, [threshold, pivots.length, predPoints.length]);

  const W = fullPage
    ? Math.max(920, Math.min(2200, pivots.length * 56 + (projection ? 148 : 40)))
    : 880;
  const H = fullPage ? 310 : 265;
  const PAD_L = 56;
  const PAD_R = projection ? 168 : 20;
  const PAD_T = 22;
  const PAD_B = 28;
  const innerW = W - PAD_L - PAD_R;
  const innerH = H - PAD_T - PAD_B;

  useEffect(() => {
    if (!fullPage || !scrollRef.current) return;
    scrollRef.current.scrollLeft = scrollRef.current.scrollWidth;
  }, [fullPage, W, threshold, priceSeries.length]);

  if (!priceSeries.length) return null;

  const allVals = [
    ...priceSeries.map((p) => p.c),
    ...pivots.map((p) => p.price),
    ...(showPredOverlay ? predPoints.map((p) => p.price) : []),
    lowPrice,
    highPrice,
    ...(projection ? [projection.projected_top.target_price, projection.projected_bottom.target_price] : []),
  ].filter((v) => v > 0);
  const rawMin = Math.min(...allVals);
  const rawMax = Math.max(...allVals);
  const padY = Math.max(1, (rawMax - rawMin) * 0.08);
  const yMin = rawMin - padY;
  const yMax = rawMax + padY;

  const toX = (normX: number) => PAD_L + Math.max(0, Math.min(1, normX)) * innerW;
  const toY = (price: number) => {
    if (yMax <= yMin) return PAD_T + innerH / 2;
    return PAD_T + ((yMax - price) / (yMax - yMin)) * innerH;
  };

  const pricePath = priceSeries
    .map((pt, i) => `${i === 0 ? "M" : "L"}${toX(pt.x).toFixed(1)},${toY(pt.c).toFixed(1)}`)
    .join(" ");

  const firstX = toX(priceSeries[0].x).toFixed(1);
  const lastX = toX(priceSeries[priceSeries.length - 1].x).toFixed(1);
  const bottomY = (H - PAD_B).toFixed(1);
  const areaPath = `${pricePath} L${lastX},${bottomY} L${firstX},${bottomY} Z`;

  // Pick evenly spaced key pivot labels so text never collides horizontally
  const labeledIndices = new Set<number>();
  let lastLabelX = -999;
  pivots.forEach((pv, i) => {
    const px = toX(pv.x);
    if (i === 0 || i === pivots.length - 1 || px - lastLabelX >= 68) {
      labeledIndices.add(i);
      lastLabelX = px;
    }
  });

  const activePredPoint =
    hoveredPredIdx !== null && predPoints[hoveredPredIdx] ? predPoints[hoveredPredIdx] : null;
  const activePivot =
    !activePredPoint && hoveredIdx !== null && pivots[hoveredIdx]
      ? pivots[hoveredIdx]
      : !activePredPoint && pivots.length > 0
        ? pivots[pivots.length - 1]
        : null;

  const sum = zigzagData?.summary || {};
  const yTicks = [yMin + padY, (rawMin + rawMax) / 2, yMax - padY];

  return (
    <div className="rounded-lg border p-3.5 space-y-2.5 bg-card">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-3">
          <span className="text-xs font-semibold inline-flex items-center gap-1.5">
            <Activity className="h-3.5 w-3.5 text-primary" />
            Actual vs. Predicted ZigZag Swings
          </span>
          <div className="flex flex-wrap items-center gap-3 text-[11px] text-muted-foreground">
            <span className="inline-flex items-center gap-1.5">
              <span className="inline-block w-4 h-0.5 bg-emerald-500 rounded" />
              <span className="inline-block w-2 h-2 rounded-full bg-rose-500" />
              <span>Actual ZigZag (Solid)</span>
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="inline-block w-4 border-t-2 border-dashed border-cyan-400" />
              <span className="inline-block w-2 h-2 rotate-45 bg-amber-400" />
              <span>Predicted ZigZag &amp; Both Next Scenarios (◆)</span>
            </span>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-1">
          {predPoints.length > 0 && (
            <Button
              type="button"
              size="sm"
              variant={showPredOverlay ? "secondary" : "outline"}
              className="h-6 px-2 text-[11px] border-cyan-500/40"
              onClick={() => setShowPredOverlay((v) => !v)}
              title="Toggle zero-lookahead Predicted ZigZag overlay line"
            >
              {showPredOverlay ? "◆ Predicted ON" : "◆ Predicted OFF"}
            </Button>
          )}
          {ZIGZAG_THRESHOLDS.map((t) => (
            <Button
              key={t}
              type="button"
              size="sm"
              variant={threshold === t ? "default" : "outline"}
              className="h-6 px-2 text-[11px]"
              onClick={() => onThresholdChange(t)}
              title={`Show actual swings of at least ${t}% reversal`}
            >
              {t}% Swings
            </Button>
          ))}
        </div>
      </div>

      {/* Summary Metrics + Hover Readout */}
      <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] bg-muted/35 rounded-md px-2.5 py-1.5">
        <div className="flex flex-wrap items-center gap-3 font-mono">
          <span>
            Completed Swings: <strong>{sum.swings_count ?? 0}</strong>
          </span>
          <span className="text-emerald-600 dark:text-emerald-400">
            Up ({sum.up_swings ?? 0}): avg <strong>+{sum.avg_up_pct ?? 0}%</strong> ({sum.avg_up_days ?? 0}d)
          </span>
          <span className="text-rose-600 dark:text-rose-400">
            Pullbacks ({sum.down_swings ?? 0}): avg <strong>{sum.avg_down_pct ?? 0}%</strong> ({sum.avg_down_days ?? 0}d)
          </span>
        </div>

        {activePredPoint ? (
          <div className="font-mono text-[11px]">
            <span className={activePredPoint.type === "PRED_TOP" ? "text-cyan-400 font-semibold" : "text-amber-400 font-semibold"}>
              ◆ {activePredPoint.type === "PRED_TOP" ? "PRED TOP" : "PRED BOT"}
            </span>{" "}
            from {activePredPoint.origin_date} · Pred <strong>₹{activePredPoint.price}</strong> vs Act{" "}
            <strong>₹{activePredPoint.actual_val}</strong>{" "}
            <span className={activePredPoint.hit ? "text-emerald-400" : "text-rose-400"}>
              ({activePredPoint.err_pct >= 0 ? "+" : ""}
              {activePredPoint.err_pct}% · {activePredPoint.hit ? "✓ Hit" : "Miss"})
            </span>
          </div>
        ) : activePivot ? (
          <div className="font-mono text-[11px]">
            <span className={activePivot.type === "HIGH" ? "text-rose-500 font-semibold" : "text-emerald-500 font-semibold"}>
              ● ACTUAL {activePivot.type}
            </span>{" "}
            {activePivot.date} · <strong>₹{activePivot.price}</strong>
            {activePivot.leg_pct != null && (
              <span className="text-muted-foreground">
                {" "}
                ({activePivot.leg_pct >= 0 ? "+" : ""}
                {activePivot.leg_pct}% / {activePivot.leg_inr && activePivot.leg_inr >= 0 ? "+" : ""}₹
                {activePivot.leg_inr} in {activePivot.days}d)
              </span>
            )}
          </div>
        ) : null}
      </div>

      {/* Responsive Crisp SVG Chart (horizontally scrollable on full page when multi-year history is dense) */}
      <div
        ref={scrollRef}
        className={fullPage ? "w-full overflow-x-auto pb-1" : "w-full overflow-hidden"}
      >
        <svg
          viewBox={`0 0 ${W} ${H}`}
          style={fullPage ? { width: `${W}px`, minWidth: "100%" } : undefined}
          className={`select-none ${fullPage ? "h-[300px] sm:h-[340px]" : "w-full h-[220px] sm:h-[265px]"}`}
        >
          <defs>
            <linearGradient id="zzPriceFill" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="currentColor" stopOpacity="0.14" />
              <stop offset="100%" stopColor="currentColor" stopOpacity="0.0" />
            </linearGradient>
          </defs>

          {/* Horizontal Y gridlines & Rupee labels */}
          {yTicks.map((val, idx) => {
            const yy = toY(val);
            return (
              <g key={idx}>
                <line
                  x1={PAD_L}
                  y1={yy}
                  x2={W - PAD_R}
                  y2={yy}
                  stroke="currentColor"
                  strokeOpacity="0.09"
                  strokeDasharray="3 3"
                />
                <text
                  x={PAD_L - 6}
                  y={yy + 3}
                  textAnchor="end"
                  fontSize="10"
                  className="fill-muted-foreground font-mono"
                >
                  ₹{val >= 100 ? Math.round(val) : val.toFixed(1)}
                </text>
              </g>
            );
          })}

          {/* Period Bottom & Top Reference Lines */}
          <line
            x1={PAD_L}
            y1={toY(lowPrice)}
            x2={W - PAD_R}
            y2={toY(lowPrice)}
            stroke="#10b981"
            strokeOpacity="0.35"
            strokeDasharray="4 4"
          />
          <line
            x1={PAD_L}
            y1={toY(highPrice)}
            x2={W - PAD_R}
            y2={toY(highPrice)}
            stroke="#f43f5e"
            strokeOpacity="0.35"
            strokeDasharray="4 4"
          />

          {/* Underlying Daily Price Line + Subtle Fill */}
          <path d={areaPath} fill="url(#zzPriceFill)" className="text-sky-500" />
          <path
            d={pricePath}
            fill="none"
            stroke="currentColor"
            strokeOpacity="0.38"
            strokeWidth="1.35"
            className="text-sky-400"
          />

          {/* Current Price Line */}
          <line
            x1={PAD_L}
            y1={toY(currentPrice)}
            x2={W - PAD_R}
            y2={toY(currentPrice)}
            stroke="#eab308"
            strokeOpacity="0.5"
            strokeDasharray="2 3"
          />

          {/* ZigZag Up/Down Legs */}
          {pivots.map((pv, i) => {
            if (i === 0) return null;
            const prev = pivots[i - 1];
            const isUp = pv.price >= prev.price;
            return (
              <line
                key={`leg-${i}`}
                x1={toX(prev.x)}
                y1={toY(prev.price)}
                x2={toX(pv.x)}
                y2={toY(pv.price)}
                stroke={isUp ? "#10b981" : "#f43f5e"}
                strokeWidth="2.4"
                strokeDasharray={pv.forming ? "5 3" : undefined}
                strokeLinecap="round"
              />
            );
          })}

          {/* Predicted Zero-Lookahead ZigZag Overlay (Dashed Cyan/Amber + Diamonds) */}
          {showPredOverlay && predPoints.length > 0 && (
            <g>
              {predPoints.map((pt, i) => {
                if (i === 0) return null;
                const prev = predPoints[i - 1];
                const isUpLeg = pt.price >= prev.price;
                return (
                  <line
                    key={`pred-leg-${i}`}
                    x1={toX(prev.x)}
                    y1={toY(prev.price)}
                    x2={toX(pt.x)}
                    y2={toY(pt.price)}
                    stroke={isUpLeg ? "#22d3ee" : "#f59e0b"}
                    strokeWidth="2"
                    strokeDasharray="6 4"
                    strokeOpacity="0.88"
                  />
                );
              })}

              {/* Connect last historical predicted point to Today's price seamlessly */}
              <line
                x1={toX(predPoints[predPoints.length - 1].x)}
                y1={toY(predPoints[predPoints.length - 1].price)}
                x2={PAD_L + innerW}
                y2={toY(currentPrice)}
                stroke="#22d3ee"
                strokeWidth="1.6"
                strokeDasharray="4 4"
                strokeOpacity="0.65"
              />

              {predPoints.map((pt, i) => {
                const cx = toX(pt.x);
                const cy = toY(pt.price);
                const isTop = pt.type === "PRED_TOP";
                const isHov = hoveredPredIdx === i;
                const r = isHov ? 6.2 : 4.4;
                const pts = `${cx},${cy - r} ${cx + r},${cy} ${cx},${cy + r} ${cx - r},${cy}`;
                return (
                  <g
                    key={`pred-pt-${i}`}
                    className="cursor-pointer"
                    onMouseEnter={() => {
                      setHoveredPredIdx(i);
                      setHoveredIdx(null);
                    }}
                    onClick={() => {
                      setHoveredPredIdx(i);
                      setHoveredIdx(null);
                    }}
                  >
                    <polygon
                      points={pts}
                      fill={isTop ? "#22d3ee" : "#f59e0b"}
                      stroke="#090d14"
                      strokeWidth="1.2"
                    />
                    {isHov && (
                      <text
                        x={cx}
                        y={isTop ? Math.max(12, cy - 10) : Math.min(H - 12, cy + 16)}
                        textAnchor="middle"
                        fontSize="9.5"
                        className={`font-mono font-bold ${isTop ? "fill-cyan-300" : "fill-amber-300"}`}
                      >
                        ◆₹{Math.round(pt.price)}
                      </text>
                    )}
                  </g>
                );
              })}
            </g>
          )}

          {/* Actual ZigZag Turning-Point Dots & Non-Overlapping Labels */}
          {pivots.map((pv, i) => {
            const cx = toX(pv.x);
            const cy = toY(pv.price);
            const isHigh = pv.type === "HIGH";
            const isHovered = hoveredIdx === i;
            const showLabel = labeledIndices.has(i) || isHovered;
            return (
              <g
                key={`pv-${i}`}
                className="cursor-pointer"
                onMouseEnter={() => {
                  setHoveredIdx(i);
                  setHoveredPredIdx(null);
                }}
                onClick={() => {
                  setHoveredIdx(i);
                  setHoveredPredIdx(null);
                }}
              >
                <circle
                  cx={cx}
                  cy={cy}
                  r={isHovered ? 5.5 : 3.8}
                  fill={isHigh ? "#f43f5e" : "#10b981"}
                  stroke="#0b0f17"
                  strokeWidth="1.2"
                />
                {showLabel && (
                  <text
                    x={cx}
                    y={isHigh ? Math.max(12, cy - 8) : Math.min(H - 12, cy + 14)}
                    textAnchor="middle"
                    fontSize="9.5"
                    className={`font-mono font-semibold ${
                      isHigh ? "fill-rose-400" : "fill-emerald-400"
                    }`}
                  >
                    ₹{pv.price >= 100 ? Math.round(pv.price) : pv.price.toFixed(1)}
                  </text>
                )}
              </g>
            );
          })}

          {/* Start, Intermediate (when wide) & End Date Labels */}
          <text
            x={PAD_L}
            y={H - 6}
            textAnchor="start"
            fontSize="10"
            className="fill-muted-foreground font-mono"
          >
            {priceSeries[0].d}
          </text>
          {W >= 1100 &&
            priceSeries.length > 20 &&
            [0.33, 0.66].map((frac) => {
              const pt = priceSeries[Math.round(frac * (priceSeries.length - 1))];
              return (
                <text
                  key={frac}
                  x={toX(pt.x)}
                  y={H - 6}
                  textAnchor="middle"
                  fontSize="10"
                  className="fill-muted-foreground font-mono"
                >
                  {pt.d}
                </text>
              );
            })}
          <text
            x={PAD_L + innerW}
            y={H - 6}
            textAnchor="end"
            fontSize="10"
            className="fill-muted-foreground font-mono"
          >
            {priceSeries[priceSeries.length - 1].d}
          </text>

          {/* Future Two-Way Scenario Branches (Independent Upside vs Pullback paths from Today) */}
          {projection && (() => {
            const originX = PAD_L + innerW;
            const originY = toY(currentPrice);
            const branchX = originX + 46;
            const topY = toY(projection.projected_top.target_price);
            const botY = toY(projection.projected_bottom.target_price);
            const topDia = `${branchX},${topY - 4.5} ${branchX + 4.5},${topY} ${branchX},${topY + 4.5} ${branchX - 4.5},${topY}`;
            const botDia = `${branchX},${botY - 4.5} ${branchX + 4.5},${botY} ${branchX},${botY + 4.5} ${branchX - 4.5},${botY}`;
            const topLabelY = Math.max(14, topY + 3);
            const botLabelY = Math.min(H - 18, Math.max(topLabelY + 15, botY + 3));

            return (
              <g>
                {/* Scenario A: Direct Upside / Breakout Target */}
                <line
                  x1={originX}
                  y1={originY}
                  x2={branchX}
                  y2={topY}
                  stroke="#22d3ee"
                  strokeWidth="2.3"
                  strokeDasharray="6 4"
                />
                <polygon points={topDia} fill="#22d3ee" stroke="#090d14" strokeWidth="1.2" />
                <text
                  x={branchX + 7}
                  y={topLabelY}
                  textAnchor="start"
                  fontSize="9.5"
                  className="fill-cyan-300 font-mono font-bold"
                >
                  ↑₹{Math.round(projection.projected_top.target_price)} (+{projection.projected_top.upside_pct}%
                  {projection.upside_prob_pct != null ? ` · ${Math.round(projection.upside_prob_pct)}%` : ""})
                </text>

                {/* Scenario B: Pullback / Support Test Target */}
                <line
                  x1={originX}
                  y1={originY}
                  x2={branchX}
                  y2={botY}
                  stroke="#f59e0b"
                  strokeWidth="2.3"
                  strokeDasharray="6 4"
                />
                <polygon points={botDia} fill="#f59e0b" stroke="#090d14" strokeWidth="1.2" />
                <text
                  x={branchX + 7}
                  y={botLabelY}
                  textAnchor="start"
                  fontSize="9.5"
                  className="fill-amber-300 font-mono font-bold"
                >
                  ↓₹{Math.round(projection.projected_bottom.target_price)} ({projection.projected_bottom.downside_pct}%
                  {projection.downside_prob_pct != null ? ` · ${Math.round(projection.downside_prob_pct)}%` : ""})
                </text>

                <text
                  x={branchX + 12}
                  y={H - 6}
                  textAnchor="middle"
                  fontSize="9.5"
                  className="fill-cyan-400 font-mono font-semibold"
                >
                  Scenarios→
                </text>
              </g>
            );
          })()}
        </svg>
      </div>
      {fullPage && W > 960 && (
        <div className="flex items-center justify-between text-[10px] text-muted-foreground font-mono">
          <span>← Scroll chart horizontally to inspect earlier {pivots.length} ZigZag pivots</span>
          <span>Dashed cyan (↑) &amp; amber (↓) branches show both possible next paths from today</span>
        </div>
      )}
    </div>
  );
}

export function SwingHistoryView({
  symbol,
  fullPage = false,
}: {
  symbol: string | null;
  fullPage?: boolean;
}) {
  const [periodKey, setPeriodKey] = useState<string>("5y");
  const [zzThresh, setZzThresh] = useState<string>("7");
  const [viewMode, setViewMode] = useState<"years" | "weeks" | "backtest">("years");
  const [data, setData] = useState<SwingHistoryPayload | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = async (sym: string, force = false) => {
    setLoading(true);
    setError(null);
    try {
      const res = (await getSymbolSwingHistory(sym, force)) as SwingHistoryPayload;
      setData(res);
      if (res.horizons) {
        const preferred = ["5y", "3y", "2y", "1y"].find((k) => Boolean(res.horizons[k]));
        if (preferred && !res.horizons[periodKey]) {
          setPeriodKey(preferred);
        }
      }
    } catch (e) {
      setError(errorMessage(e, `Failed to load multi-year history for ${sym}`));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (!symbol) {
      setData(null);
      setError(null);
      return;
    }
    setPeriodKey("5y");
    setZzThresh("7");
    setViewMode("years");
    void load(symbol, false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [symbol]);

  const activeHorizon = data?.horizons?.[periodKey] || Object.values(data?.horizons || {})[0];
  const ext = activeHorizon?.period_extremes;
  const wk = activeHorizon?.weekly_accuracy;

  return (
    <div className="space-y-4">
      <div className={`flex flex-wrap items-center justify-between gap-2 ${fullPage ? "" : "pr-8"}`}>
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <span className={`font-mono font-bold ${fullPage ? "text-2xl" : "text-lg"}`}>{symbol}</span>
            {data && (
              <>
                <Badge variant="outline" className="font-mono text-xs">
                  ₹{data.current_price.toLocaleString("en-IN", { minimumFractionDigits: 2 })}
                </Badge>
                {data.sector && (
                  <span className="text-xs font-normal text-muted-foreground">{data.sector}</span>
                )}
              </>
            )}
          </div>
          <p className="text-xs text-muted-foreground mt-0.5">
            Actual vs. Predicted ZigZag swings, multi-year lows &amp; highs, and zero-lookahead 20D proof (1Y / 2Y / 3Y / 5Y NSE bars)
          </p>
        </div>

        {data && (
          <div className="flex flex-wrap items-center gap-1">
            {HORIZON_LABELS.map((h) => {
              const available = Boolean(data.horizons?.[h.key]);
              if (!available) return null;
              return (
                <Button
                  key={h.key}
                  type="button"
                  size="sm"
                  variant={periodKey === h.key ? "default" : "outline"}
                  className="h-7 px-2.5 text-xs"
                  onClick={() => setPeriodKey(h.key)}
                >
                  {h.label}
                </Button>
              );
            })}
            <Button
              type="button"
              size="icon-sm"
              variant="ghost"
              className="h-7 w-7"
              disabled={loading}
              onClick={() => symbol && void load(symbol, true)}
              title="Refresh 5Y OHLCV bars"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            </Button>
            {symbol && (
              <Link
                href={`/predictor/accuracy?symbol=${encodeURIComponent(symbol)}`}
                className="inline-flex items-center h-7 px-2.5 rounded-md border border-emerald-500/40 bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 text-[11px] font-medium hover:bg-emerald-500/20 transition-colors"
              >
                5-Model Signal Accuracy →
              </Link>
            )}
          </div>
        )}
      </div>

      {loading && !data ? (
          <div className="py-12 flex items-center justify-center gap-2 text-sm text-muted-foreground">
            <Loader2 className="h-4 w-4 animate-spin" />
            Loading multi-year ZigZag swings, lows &amp; highs for {symbol}...
          </div>
        ) : error ? (
          <div className="py-8 text-center text-sm text-rose-500">{error}</div>
        ) : data && activeHorizon && ext && wk ? (
          <div className="space-y-4">
            {/* Historical Verdict */}
            <div
              className={`rounded-lg border p-3 text-xs flex flex-wrap items-center justify-between gap-2 ${
                data.consistency === "CONSISTENT"
                  ? "border-emerald-500/35 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                  : data.consistency === "ELEVATED_RECENTLY"
                    ? "border-amber-500/35 bg-amber-500/10 text-amber-700 dark:text-amber-300"
                    : "border-border bg-muted/40 text-foreground"
              }`}
            >
              <div className="flex items-start gap-2">
                <Target className="h-4 w-4 shrink-0 mt-0.5" />
                <span>{data.verdict}</span>
              </div>
              <Badge variant="outline" className="font-mono text-[10px] shrink-0">
                {activeHorizon.start_date} → {activeHorizon.end_date} ({activeHorizon.weeks_count} weeks)
              </Badge>
            </div>

            {/* Visual ZigZag Chart */}
            <ZigZagSwingChart
              priceSeries={activeHorizon.price_series || []}
              zigzagData={activeHorizon.zigzag?.[zzThresh]}
              predictedZigZag={activeHorizon.predicted_zigzag}
              projection={activeHorizon.next_swing_projection}
              lowPrice={ext.low_price}
              highPrice={ext.high_price}
              currentPrice={data.current_price}
              threshold={zzThresh}
              onThresholdChange={setZzThresh}
              fullPage={fullPage}
            />

            {/* Next Swing Forecast (ZigZag + S/R + Technicals Blend) */}
            {activeHorizon.next_swing_projection && (() => {
              const pr = activeHorizon.next_swing_projection;
              const ts = data.technical_snapshot;
              return (
                <div className="rounded-lg border border-primary/25 bg-primary/5 p-3.5 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="space-y-1">
                      <div className="text-xs font-semibold flex flex-wrap items-center gap-1.5">
                        <Target className="h-3.5 w-3.5 text-primary" />
                        <span>Next Swing Forecast (Quant + LightGBM Quantiles + S/R Blend)</span>
                        {pr.conviction_tier && (
                          <Badge
                            variant="outline"
                            className={`text-[10px] font-mono ${
                              pr.conviction_tier.includes("UPSIDE")
                                ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-500"
                                : pr.conviction_tier.includes("PULLBACK") || pr.conviction_tier.includes("DIP")
                                  ? "border-rose-500/40 bg-rose-500/10 text-rose-500"
                                  : "border-amber-500/40 bg-amber-500/10 text-amber-500"
                            }`}
                          >
                            {pr.conviction_tier}
                          </Badge>
                        )}
                        {pr.tb_bull_prob_pct != null && (
                          <Badge variant="outline" className="text-[10px] font-mono border-cyan-500/40 text-cyan-400">
                            +2ATR Win Odds: {pr.tb_bull_prob_pct}%
                          </Badge>
                        )}
                      </div>
                      <p className="text-xs text-muted-foreground">
                        {pr.headline}
                      </p>
                      {pr.confluence_signals && pr.confluence_signals.length > 0 && (
                        <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                          {pr.confluence_signals.map((sig) => (
                            <Badge key={sig} variant="secondary" className="text-[10px] font-mono py-0 px-1.5">
                              {sig}
                            </Badge>
                          ))}
                        </div>
                      )}
                    </div>
                    <div className="flex flex-col items-end gap-1">
                      <Badge variant="outline" className="font-mono text-[10px]">
                        Active Leg: {pr.current_leg.state === "UP_FROM_LOW" ? "↑ Up from" : "↓ Pullback from"} ₹
                        {pr.current_leg.anchor_price} ({pr.current_leg.anchor_date}) ·{" "}
                        {pr.current_leg.move_from_anchor_pct >= 0 ? "+" : ""}
                        {pr.current_leg.move_from_anchor_pct}% ({pr.current_leg.days_elapsed}d)
                      </Badge>
                      {pr.upside_prob_pct != null && pr.downside_prob_pct != null && (
                        <div className="text-[10px] font-mono text-muted-foreground">
                          Calibrated Odds:{" "}
                          <span className="text-cyan-400 font-semibold">{pr.upside_prob_pct}% Up</span> /{" "}
                          <span className="text-amber-400 font-semibold">{pr.downside_prob_pct}% Dip</span>
                        </div>
                      )}
                    </div>
                  </div>

                  <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-xs">
                    <div className="rounded-md border border-rose-500/30 bg-background/80 p-3 space-y-1">
                      <div className="flex items-center justify-between">
                        <span className="font-semibold text-rose-500">Projected Next Bottom (Support Dip Zone)</span>
                        <span className="font-mono text-[11px] text-muted-foreground">
                          ~{pr.projected_bottom.eta_trading_days} trading days
                        </span>
                      </div>
                      <div className="text-lg font-bold font-mono">
                        ₹{pr.projected_bottom.zone_low} – ₹{pr.projected_bottom.zone_high}{" "}
                        <span className="text-xs font-normal text-muted-foreground">
                          (mid ₹{pr.projected_bottom.target_price}, {pr.projected_bottom.downside_pct}% / ₹
                          {pr.projected_bottom.downside_inr})
                        </span>
                      </div>
                      <div className="text-[11px] text-muted-foreground font-mono flex flex-wrap gap-x-3 gap-y-0.5">
                        <span>S1 Support: {pr.projected_bottom.sr_support_s1 ? `₹${pr.projected_bottom.sr_support_s1}` : "—"}</span>
                        <span>S2: {pr.projected_bottom.sr_support_s2 ? `₹${pr.projected_bottom.sr_support_s2}` : "—"}</span>
                        <span>ZigZag Pullback: ₹{pr.projected_bottom.zigzag_avg_pullback}</span>
                        <span>2×ATR SL: ₹{pr.projected_bottom.atr_stop_2x}</span>
                        {pr.projected_bottom.lgbm_quantile_mid ? (
                          <span className="text-amber-400">LGBM Q50: ₹{pr.projected_bottom.lgbm_quantile_mid}</span>
                        ) : null}
                      </div>
                    </div>

                    <div className="rounded-md border border-emerald-500/30 bg-background/80 p-3 space-y-1">
                      <div className="flex items-center justify-between">
                        <span className="font-semibold text-emerald-500">Projected Next Top (Resistance Target Zone)</span>
                        <span className="font-mono text-[11px] text-muted-foreground">
                          ~{pr.projected_top.eta_trading_days} trading days
                        </span>
                      </div>
                      <div className="text-lg font-bold font-mono">
                        ₹{pr.projected_top.zone_low} – ₹{pr.projected_top.zone_high}{" "}
                        <span className="text-xs font-normal text-muted-foreground">
                          (mid ₹{pr.projected_top.target_price}, +{pr.projected_top.upside_pct}% / +₹
                          {pr.projected_top.upside_inr})
                        </span>
                      </div>
                      <div className="text-[11px] text-muted-foreground font-mono flex flex-wrap gap-x-3 gap-y-0.5">
                        <span>R1 Resist: {pr.projected_top.sr_resistance_r1 ? `₹${pr.projected_top.sr_resistance_r1}` : "—"}</span>
                        <span>R2: {pr.projected_top.sr_resistance_r2 ? `₹${pr.projected_top.sr_resistance_r2}` : "—"}</span>
                        <span>ZigZag Rally: ₹{pr.projected_top.zigzag_avg_target}</span>
                        <span>ATR T1: ₹{pr.projected_top.atr_target_1}</span>
                        {pr.projected_top.lgbm_quantile_mid ? (
                          <span className="text-cyan-400">LGBM Q50: ₹{pr.projected_top.lgbm_quantile_mid}</span>
                        ) : null}
                      </div>
                    </div>
                  </div>

                  {/* Zero-Lookahead Walk-Forward Track Record Strip + Before vs After Upgrade Comparison */}
                  {activeHorizon.walkforward_backtest && activeHorizon.walkforward_backtest.total_checkpoints > 0 && (() => {
                    const wf = activeHorizon.walkforward_backtest;
                    const cmp = wf.baseline_comparison;
                    return (
                      <div className="rounded-md border border-border/70 bg-background/70 px-2.5 py-2 space-y-1.5 text-[11px]">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex flex-wrap items-center gap-3 font-mono">
                            <span className="font-semibold text-foreground">
                              Zero-Lookahead Proof ({wf.total_checkpoints} past tests, {wf.horizon_days}d):
                            </span>
                            <span>
                              Bias Right: <strong className="text-emerald-500">{wf.bias_accuracy_pct}%</strong>
                            </span>
                            {wf.high_conviction_count ? (
                              <span>
                                High-Edge Calls ({wf.high_conviction_count}):{" "}
                                <strong className="text-cyan-400">{wf.high_conviction_accuracy_pct}%</strong>
                              </span>
                            ) : null}
                            <span>
                              Hit Top Zone: <strong>{wf.top_zone_hit_rate}%</strong> (Mid {wf.top_mid_hit_rate}%)
                            </span>
                            <span>
                              Support Held: <strong>{wf.support_held_rate}%</strong>
                            </span>
                            <span className="text-muted-foreground">
                              Avg Error: Top ±{wf.mae_top_pct}% · Bot ±{wf.mae_bottom_pct}%
                            </span>
                          </div>
                          <Button
                            type="button"
                            size="sm"
                            variant="secondary"
                            className="h-6 px-2 text-[11px]"
                            onClick={() => setViewMode("backtest")}
                          >
                            See Predicted vs Actual →
                          </Button>
                        </div>
                        {cmp && (
                          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 pt-1 border-t border-border/40 text-[10px] font-mono text-muted-foreground">
                            <span className="font-semibold text-foreground">Before vs After Upgrade (Same Dates):</span>
                            <span>
                              Bias: {cmp.legacy_bias_accuracy_pct}% →{" "}
                              <strong className={cmp.bias_gain_pct >= 0 ? "text-emerald-500" : "text-rose-400"}>
                                {wf.bias_accuracy_pct}% ({cmp.bias_gain_pct >= 0 ? "+" : ""}
                                {cmp.bias_gain_pct}%)
                              </strong>
                            </span>
                            <span>
                              Top Error MAE: ±{cmp.legacy_mae_top_pct}% →{" "}
                              <strong className={cmp.mae_top_improvement_pct >= 0 ? "text-emerald-500" : "text-amber-400"}>
                                ±{wf.mae_top_pct}% ({cmp.mae_top_improvement_pct >= 0 ? "-" : "+"}
                                {Math.abs(cmp.mae_top_improvement_pct)}%)
                              </strong>
                            </span>
                            <span>
                              Bot Error MAE: ±{cmp.legacy_mae_bottom_pct}% →{" "}
                              <strong className={cmp.mae_bottom_improvement_pct >= 0 ? "text-emerald-500" : "text-amber-400"}>
                                ±{wf.mae_bottom_pct}% ({cmp.mae_bottom_improvement_pct >= 0 ? "-" : "+"}
                                {Math.abs(cmp.mae_bottom_improvement_pct)}%)
                              </strong>
                            </span>
                            {wf.oos_ml_checkpoints ? (
                              <span className="text-cyan-400/90">
                                Strictly OOS LightGBM Folds: {wf.oos_ml_checkpoints}/{wf.total_checkpoints}
                              </span>
                            ) : null}
                          </div>
                        )}
                      </div>
                    );
                  })()}

                  {/* Technical Signals Confluence Bar */}
                  <div className="flex flex-wrap items-center justify-between gap-2 pt-1 border-t border-border/50 text-[11px]">
                    <div className="flex flex-wrap items-center gap-2 font-mono">
                      <Badge variant="outline">Tech Score {pr.drivers.score}/100</Badge>
                      <Badge variant="outline">RSI {pr.drivers.rsi}</Badge>
                      <Badge variant="outline">Supertrend {pr.drivers.supertrend}</Badge>
                      <Badge variant="outline">MACD {pr.drivers.macd}</Badge>
                      <Badge variant="outline">ADX {pr.drivers.adx}</Badge>
                      {ts?.fib_golden ? <Badge variant="outline">Fib 61.8%: ₹{ts.fib_golden}</Badge> : null}
                      <Badge variant="outline">Reversal Odds {pr.drivers.reversal_prob}%</Badge>
                    </div>
                    <div className="flex items-center gap-2">
                      <Link
                        href={`/technicals?tab=sr&symbol=${encodeURIComponent(data.symbol)}`}
                        className="text-primary hover:underline font-medium"
                      >
                        Full S/R &amp; Pivots →
                      </Link>
                      <Link
                        href={`/predictor?symbol=${encodeURIComponent(data.symbol)}`}
                        className="text-primary hover:underline font-medium"
                      >
                        AI 5D/10D/20D Predictor →
                      </Link>
                    </div>
                  </div>
                </div>
              );
            })()}

            {/* Extremes + Range Bar + Weekly Accuracy (side-by-side on Full Page for smooth scrolling) */}
            <div className={fullPage ? "grid grid-cols-1 lg:grid-cols-12 gap-4 items-stretch" : "space-y-4"}>
              <div className={fullPage ? "lg:col-span-5 flex flex-col gap-3" : "space-y-4"}>
                {/* Period Bottom & Top Cards */}
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div className="rounded-lg border border-emerald-500/30 bg-emerald-500/5 p-3.5 space-y-1">
                    <div className="flex items-center justify-between text-xs text-muted-foreground">
                      <span className="inline-flex items-center gap-1 font-medium">
                        <ArrowDownRight className="h-3.5 w-3.5 text-emerald-500" />
                        Lowest Bottom ({periodKey.toUpperCase()})
                      </span>
                      <span className="font-mono inline-flex items-center gap-1">
                        <Calendar className="h-3 w-3" /> {ext.low_date}
                      </span>
                    </div>
                    <div className="text-2xl font-bold font-mono text-emerald-600 dark:text-emerald-400">
                      ₹{ext.low_price.toLocaleString("en-IN", { minimumFractionDigits: 2 })}
                    </div>
                    <div className="text-xs text-muted-foreground">
                      Current price is <strong className="text-foreground">+{ext.pct_above_low}% (+₹{ext.inr_above_low.toLocaleString("en-IN")})</strong> above this bottom
                    </div>
                  </div>

                  <div className="rounded-lg border border-rose-500/30 bg-rose-500/5 p-3.5 space-y-1">
                    <div className="flex items-center justify-between text-xs text-muted-foreground">
                      <span className="inline-flex items-center gap-1 font-medium">
                        <ArrowUpRight className="h-3.5 w-3.5 text-rose-500" />
                        Highest Top ({periodKey.toUpperCase()})
                      </span>
                      <span className="font-mono inline-flex items-center gap-1">
                        <Calendar className="h-3 w-3" /> {ext.high_date}
                      </span>
                    </div>
                    <div className="text-2xl font-bold font-mono text-rose-600 dark:text-rose-400">
                      ₹{ext.high_price.toLocaleString("en-IN", { minimumFractionDigits: 2 })}
                    </div>
                    <div className="text-xs text-muted-foreground">
                      Current price is <strong className="text-foreground">{ext.pct_below_high}% (₹{ext.inr_below_high.toLocaleString("en-IN")})</strong> from this top
                    </div>
                  </div>
                </div>

                {/* Price Position inside Multi-Year Low -> High Range */}
                <div className="rounded-lg border p-3 space-y-1.5 text-xs flex-1 flex flex-col justify-center">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-muted-foreground">
                      Position inside {periodKey.toUpperCase()} Bottom → Top range
                    </span>
                    <span className="font-mono font-semibold">
                      {ext.position_in_range_pct}% up from bottom
                    </span>
                  </div>
                  <div className="relative h-2.5 w-full rounded-full bg-muted overflow-hidden">
                    <div
                      className="h-full bg-gradient-to-r from-emerald-500 via-amber-500 to-rose-500"
                      style={{ width: `${ext.position_in_range_pct}%` }}
                    />
                  </div>
                  <div className="flex justify-between font-mono text-[11px] text-muted-foreground">
                    <span>Bottom ₹{ext.low_price}</span>
                    <span>Now ₹{data.current_price}</span>
                    <span>Top ₹{ext.high_price}</span>
                  </div>
                </div>
              </div>

              {/* Weekly Swing Historical Accuracy */}
              <div className={`rounded-lg border p-3.5 space-y-3 flex flex-col justify-between ${fullPage ? "lg:col-span-7" : ""}`}>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="text-xs font-semibold">
                    Weekly Accuracy ({periodKey.toUpperCase()} — {activeHorizon.weeks_count} Calendar Weeks)
                  </div>
                  <div className="text-[11px] text-muted-foreground font-mono">
                    75% of weeks hit ≥ <strong>{wk.p25_pct}% (₹{wk.p25_inr})</strong> · Median{" "}
                    <strong>{wk.median_pct}% (₹{wk.median_inr})</strong> · Top 25%{" "}
                    <strong>{wk.p75_pct}% (₹{wk.p75_inr})</strong>
                  </div>
                </div>

                <div className="grid grid-cols-2 sm:grid-cols-3 xl:grid-cols-5 gap-2">
                  {wk.hit_rates.map((hr) => (
                    <div
                      key={hr.label}
                      className="rounded-md border bg-muted/30 p-2.5 text-xs space-y-1"
                      title={`${hr.hits} out of ${hr.total} weeks moved at least ${hr.threshold_pct}% (~₹${hr.threshold_inr ?? 0}) from weekly low to high`}
                    >
                      <div className="text-[11px] text-muted-foreground truncate">{hr.label}</div>
                      <div className="text-base font-bold font-mono">{hr.rate_pct}%</div>
                      <div className="text-[10px] font-mono text-muted-foreground">
                        {hr.hits}/{hr.total} wks {hr.threshold_inr ? `· ₹${hr.threshold_inr}` : ""}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </div>

            {/* Year-by-Year vs Last 24 Weeks vs Predicted-vs-Actual Walk-Forward */}
            <div className="space-y-2">
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  type="button"
                  size="sm"
                  variant={viewMode === "years" ? "default" : "outline"}
                  className="h-7 text-xs"
                  onClick={() => setViewMode("years")}
                >
                  Year-by-Year Breakdown ({activeHorizon.yearly_breakdown.length} yrs)
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant={viewMode === "weeks" ? "default" : "outline"}
                  className="h-7 text-xs"
                  onClick={() => setViewMode("weeks")}
                >
                  Last {activeHorizon.recent_weeks.length} Weeks (Low &amp; Top)
                </Button>
                {activeHorizon.walkforward_backtest && (
                  <Button
                    type="button"
                    size="sm"
                    variant={viewMode === "backtest" ? "default" : "outline"}
                    className="h-7 text-xs"
                    onClick={() => setViewMode("backtest")}
                  >
                    Predicted vs Actual Proof ({activeHorizon.walkforward_backtest.total_checkpoints})
                  </Button>
                )}
              </div>

              {viewMode === "backtest" && activeHorizon.walkforward_backtest ? (
                <div className="space-y-2">
                  <div className="text-[11px] text-muted-foreground bg-muted/35 rounded-md px-3 py-2 flex flex-wrap items-center justify-between gap-2">
                    <span>
                      Strictly <strong>zero lookahead</strong>: at each historical date below, only prior bars were visible when computing Predicted Bottom &amp; Predicted Top, then verified against the next {activeHorizon.walkforward_backtest.horizon_days} trading days.
                    </span>
                    <span className="font-mono">
                      Top Hit First: <strong className="text-emerald-500">{activeHorizon.walkforward_backtest.top_first_count}</strong> ·
                      Bottom First: <strong className="text-rose-500">{activeHorizon.walkforward_backtest.bottom_first_count}</strong> ·
                      Inside Range: <strong>{activeHorizon.walkforward_backtest.neither_count}</strong>
                    </span>
                  </div>

                  <div className={fullPage ? "rounded-lg border overflow-x-auto" : "rounded-lg border overflow-x-auto max-h-[320px]"}>
                    <Table>
                      <TableHeader>
                        <TableRow className="text-[11px]">
                          <TableHead>Test Date</TableHead>
                          <TableHead className="text-right">Price Then</TableHead>
                          <TableHead>Bias</TableHead>
                          <TableHead className="text-right">Pred Bottom → Actual Low</TableHead>
                          <TableHead className="text-right">Pred Top → Actual High</TableHead>
                          <TableHead className="text-right">20D First Hit</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {activeHorizon.walkforward_backtest.rows.map((r) => (
                          <TableRow key={r.date} className="text-xs font-mono">
                            <TableCell className="text-muted-foreground">{r.date}</TableCell>
                            <TableCell className="text-right">₹{r.price}</TableCell>
                            <TableCell className="text-[11px]">
                              <Badge variant="outline" className="text-[10px]">
                                {r.bias.replace(/_/g, " ")}
                              </Badge>
                            </TableCell>
                            <TableCell className="text-right">
                              <span className="text-muted-foreground">₹{r.pred_bottom}</span>
                              {" → "}
                              <span className={r.support_held ? "text-emerald-500 font-semibold" : "text-rose-500 font-semibold"}>
                                ₹{r.actual_low_20d}
                              </span>{" "}
                              <span className="text-[10px] text-muted-foreground">
                                ({r.bottom_err_pct >= 0 ? "+" : ""}{r.bottom_err_pct}%)
                              </span>
                            </TableCell>
                            <TableCell className="text-right">
                              <span className="text-muted-foreground">₹{r.pred_top}</span>
                              {" → "}
                              <span className={r.top_mid_hit ? "text-emerald-500 font-semibold" : r.top_zone_hit ? "text-amber-500" : ""}>
                                ₹{r.actual_high_20d}
                              </span>{" "}
                              <span className="text-[10px] text-muted-foreground">
                                ({r.top_err_pct >= 0 ? "+" : ""}{r.top_err_pct}%)
                              </span>
                            </TableCell>
                            <TableCell className="text-right">
                              {r.first_hit === "TOP_FIRST" ? (
                                <span className="text-emerald-500 font-semibold">✓ Top ({r.first_hit_days}d)</span>
                              ) : r.first_hit === "BOTTOM_FIRST" ? (
                                <span className="text-rose-500 font-semibold">✗ Bot ({r.first_hit_days}d)</span>
                              ) : (
                                <span className="text-muted-foreground">~ Range</span>
                              )}
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </div>
                </div>
              ) : viewMode === "years" ? (
                <div className="rounded-lg border overflow-x-auto">
                  <Table>
                    <TableHeader>
                      <TableRow className="text-[11px]">
                        <TableHead>Year</TableHead>
                        <TableHead className="text-right">Bottom (Low)</TableHead>
                        <TableHead className="text-right">Top (High)</TableHead>
                        <TableHead className="text-right">Year Return</TableHead>
                        <TableHead className="text-right">Median Week</TableHead>
                        <TableHead className="text-right">Wks ≥7%</TableHead>
                        <TableHead className="text-right">Wks ≥{data.benchmark_1y_5d_pct}%</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {activeHorizon.yearly_breakdown.map((yr) => (
                        <TableRow key={yr.year} className="text-xs font-mono">
                          <TableCell className="font-semibold">{yr.year}</TableCell>
                          <TableCell className="text-right text-emerald-600 dark:text-emerald-400">
                            ₹{yr.year_low}{" "}
                            <span className="text-[10px] text-muted-foreground">({yr.low_date.slice(5)})</span>
                          </TableCell>
                          <TableCell className="text-right text-rose-600 dark:text-rose-400">
                            ₹{yr.year_high}{" "}
                            <span className="text-[10px] text-muted-foreground">({yr.high_date.slice(5)})</span>
                          </TableCell>
                          <TableCell
                            className={`text-right ${yr.year_return_pct >= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-rose-500"}`}
                          >
                            {yr.year_return_pct >= 0 ? "+" : ""}
                            {yr.year_return_pct}%
                          </TableCell>
                          <TableCell className="text-right font-semibold">
                            {yr.med_week_swing_pct}%{" "}
                            <span className="text-[10px] font-normal text-muted-foreground">(₹{yr.med_week_swing_inr})</span>
                          </TableCell>
                          <TableCell className="text-right">{yr.hit_7pct_rate}%</TableCell>
                          <TableCell className="text-right font-semibold text-primary">{yr.hit_bench_rate}%</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </div>
              ) : (
                <div className={fullPage ? "rounded-lg border overflow-x-auto" : "rounded-lg border overflow-x-auto max-h-[300px]"}>
                  <Table>
                    <TableHeader>
                      <TableRow className="text-[11px]">
                        <TableHead>Week</TableHead>
                        <TableHead className="text-right">Week Bottom</TableHead>
                        <TableHead className="text-right">Week Top</TableHead>
                        <TableHead className="text-right">Week Swing</TableHead>
                        <TableHead className="text-right">Week Close %</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {activeHorizon.recent_weeks.map((wkRow) => (
                        <TableRow key={wkRow.week_start} className="text-xs font-mono">
                          <TableCell className="text-muted-foreground">
                            {wkRow.week_start} → {wkRow.week_end.slice(5)}
                          </TableCell>
                          <TableCell className="text-right text-emerald-600 dark:text-emerald-400">
                            ₹{wkRow.week_low}{" "}
                            <span className="text-[10px] text-muted-foreground">({wkRow.low_date.slice(5)})</span>
                          </TableCell>
                          <TableCell className="text-right text-rose-600 dark:text-rose-400">
                            ₹{wkRow.week_high}{" "}
                            <span className="text-[10px] text-muted-foreground">({wkRow.high_date.slice(5)})</span>
                          </TableCell>
                          <TableCell
                            className={`text-right font-semibold ${
                              wkRow.swing_pct >= data.benchmark_1y_5d_pct ? "text-amber-500" : ""
                            }`}
                          >
                            {wkRow.swing_pct}%{" "}
                            <span className="text-[10px] font-normal text-muted-foreground">(₹{wkRow.swing_inr})</span>
                          </TableCell>
                          <TableCell
                            className={`text-right ${
                              wkRow.close_return_pct >= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-rose-500"
                            }`}
                          >
                            {wkRow.close_return_pct >= 0 ? "+" : ""}
                            {wkRow.close_return_pct}%
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </div>
              )}
            </div>
          </div>
        ) : null}
    </div>
  );
}

export function SwingHistoryDialog({
  symbol,
  onClose,
}: {
  symbol: string | null;
  onClose: () => void;
}) {
  return (
    <Dialog open={Boolean(symbol)} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="sm:max-w-5xl w-[95vw] max-h-[92vh] overflow-y-auto p-5">
        <DialogHeader className="sr-only">
          <DialogTitle>{symbol || "Swing History"}</DialogTitle>
          <DialogDescription>Multi-year ZigZag and weekly swing history</DialogDescription>
        </DialogHeader>
        <SwingHistoryView symbol={symbol} />
      </DialogContent>
    </Dialog>
  );
}
