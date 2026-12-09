"use client";

import { useMemo } from "react";
import {
  formatInr,
  getMonogram,
  inferBuildupLabel,
  type OrderBlockItem,
} from "./VolumeLadderTile";

interface MiniOBCandleChartProps {
  item: OrderBlockItem;
  height?: number;
  showTimeAxis?: boolean;
  showLegend?: boolean;
}

export function MiniOBCandleChart({
  item,
  height = 108,
  showTimeAxis = false,
  showLegend = true,
}: MiniOBCandleChartProps) {
  const isBull = item.aligned_side === "BULL";
  const ob = item.order_block;
  const fc = item.flow_confluence;
  const tp = item.trade_plan;
  const bars = item.spark_bars || [];

  const s1 = ob?.ob_sl ?? tp?.ob_sl ?? (isBull ? item.price * 0.985 : item.price * 1.015);
  const zPrice = item.price;
  const r1 = tp?.target_1 ?? (isBull ? item.price * 1.025 : item.price * 0.975);
  const r2 = tp?.target_2 ?? (isBull ? item.price * 1.042 : item.price * 0.958);
  const vwap = fc?.vwap ?? null;

  const geometry = useMemo(() => {
    const prices = [
      s1,
      zPrice,
      r1,
      r2,
      ...(ob ? [ob.bot, ob.top] : []),
      ...(vwap ? [vwap] : []),
      ...bars.flatMap((b) => [b.h, b.l]),
    ].filter((v) => typeof v === "number" && Number.isFinite(v));

    const minP = prices.length ? Math.min(...prices) : item.price * 0.96;
    const maxP = prices.length ? Math.max(...prices) : item.price * 1.04;
    const span = Math.max(maxP - minP, item.price * 0.005);
    const pLo = minP - span * 0.05;
    const pHi = maxP + span * 0.05;

    const W = 280;
    const H = height;
    const chipW = 72;
    const plotW = W - chipW - 18;
    const nowX = plotW;
    const padY = 6;
    const yOf = (p: number) =>
      padY + ((pHi - p) / (pHi - pLo)) * (H - padY * 2 - (showTimeAxis ? 12 : 0));

    // Order level chips vertically and dodge collisions
    const rawChips = [
      { key: isBull ? "R2" : "S2", tag: "T2", price: r2 },
      { key: isBull ? "R1" : "S1", tag: "T1", price: r1 },
      { key: "Z", tag: "E", price: zPrice },
      { key: isBull ? "S1" : "R1", tag: "SL", price: s1 },
    ]
      .map((c) => ({ ...c, ty: yOf(c.price), y: yOf(c.price) }))
      .sort((a, b) => a.ty - b.ty);

    const minGap = Math.max(14, (H - 12) / 4.8);
    const minY = 9;
    const maxY = H - 9;
    for (let iter = 0; iter < 40; iter++) {
      for (let i = 1; i < rawChips.length; i++) {
        const d = rawChips[i].y - rawChips[i - 1].y;
        if (d < minGap) {
          const push = (minGap - d) / 2;
          rawChips[i - 1].y -= push;
          rawChips[i].y += push;
        }
      }
      rawChips.forEach((c) => {
        c.y = Math.max(minY, Math.min(maxY, c.y));
      });
    }
    for (let i = 1; i < rawChips.length; i++) {
      rawChips[i].y = Math.max(rawChips[i].y, rawChips[i - 1].y + minGap);
    }
    if (rawChips[3].y > maxY) {
      const over = rawChips[3].y - maxY;
      rawChips.forEach((c) => (c.y -= over));
    }

    return { W, H, nowX, plotW, chipW, yOf, chips: rawChips };
  }, [bars, height, isBull, item.price, ob, r1, r2, s1, showTimeAxis, vwap, zPrice]);

  const { W, H, nowX, yOf, chips } = geometry;
  const nBars = Math.max(1, bars.length);
  const candlePitch = (nowX - 10) / nBars;
  const candleW = Math.max(2.2, Math.min(6, candlePitch * 0.72));
  const obBarIdx = Math.max(0, Math.min(nBars - 1, item.ob_bar_idx ?? Math.floor(nBars * 0.55)));
  const obX = 6 + obBarIdx * candlePitch;

  const areaPoints = bars
    .map((b, i) => `${(6 + (i + 0.5) * candlePitch).toFixed(1)},${yOf(b.c).toFixed(1)}`)
    .join(" ");
  const baselineY = isBull ? H - 4 : 4;
  const areaPolygon =
    bars.length >= 2
      ? `6,${baselineY} ${areaPoints} ${(6 + (nBars - 0.5) * candlePitch).toFixed(1)},${baselineY}`
      : "";

  const buildup = inferBuildupLabel(item);
  const flowAgree = fc?.agree ?? 0;
  const rrRatio = tp?.rr_ratio ?? 2.8;

  return (
    <div className="relative w-full overflow-hidden rounded-[6px] border border-slate-900/10 dark:border-white/[0.07] bg-white/80 dark:bg-[#05080F]/75">
      <svg
        viewBox={`0 0 ${W} ${H}`}
        preserveAspectRatio="none"
        className="w-full block"
        style={{ height }}
      >
        <defs>
          <linearGradient id={`area-${item.ticker}-${isBull ? "b" : "s"}`} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor={isBull ? "#19E58C" : "#FF3B5C"} stopOpacity={isBull ? 0.22 : 0.04} />
            <stop offset="100%" stopColor={isBull ? "#19E58C" : "#FF3B5C"} stopOpacity={isBull ? 0.02 : 0.22} />
          </linearGradient>
        </defs>

        {/* Subtle horizontal grid */}
        {[0.2, 0.4, 0.6, 0.8].map((f) => (
          <line
            key={f}
            x1={4}
            y1={H * f}
            x2={nowX + 14}
            y2={H * f}
            stroke="currentColor"
            className="text-slate-900/[0.05] dark:text-white/[0.05]"
            strokeWidth={0.7}
          />
        ))}

        {/* Projection tint to right of NOW */}
        <rect
          x={nowX}
          y={0}
          width={18}
          height={H}
          fill={isBull ? "rgba(25,229,140,0.08)" : "rgba(255,59,92,0.08)"}
        />

        {/* Risk / Reward Zone Box right of NOW */}
        <rect
          x={nowX + 1}
          y={Math.min(yOf(zPrice), yOf(r2))}
          width={14}
          height={Math.max(4, Math.abs(yOf(r2) - yOf(zPrice)))}
          fill={isBull ? "rgba(25,229,140,0.16)" : "rgba(255,59,92,0.16)"}
          stroke={isBull ? "rgba(25,229,140,0.55)" : "rgba(255,59,92,0.55)"}
          strokeWidth={0.7}
        />
        <rect
          x={nowX + 1}
          y={Math.min(yOf(zPrice), yOf(s1))}
          width={14}
          height={Math.max(3, Math.abs(yOf(s1) - yOf(zPrice)))}
          fill="rgba(255,176,32,0.14)"
          stroke="rgba(255,176,32,0.5)"
          strokeWidth={0.7}
        />

        {/* Shaded OB Zone Box extending to right edge */}
        {ob && (
          <g>
            <rect
              x={obX}
              y={Math.min(yOf(ob.top), yOf(ob.bot))}
              width={W - obX - 70}
              height={Math.max(4, Math.abs(yOf(ob.bot) - yOf(ob.top)))}
              fill={isBull ? "rgba(25,229,140,0.18)" : "rgba(255,59,92,0.18)"}
              stroke={isBull ? "rgba(25,229,140,0.75)" : "rgba(255,59,92,0.75)"}
              strokeWidth={0.8}
            />
            <line
              x1={obX}
              y1={Math.min(yOf(ob.top), yOf(ob.bot))}
              x2={obX}
              y2={Math.max(yOf(ob.top), yOf(ob.bot))}
              stroke={isBull ? "#7CFFC4" : "#FF9AA8"}
              strokeWidth={2}
            />
            <text
              x={obX + 4}
              y={Math.min(yOf(ob.top), yOf(ob.bot)) + 7}
              fontSize="6.5"
              fontWeight="700"
              fontFamily="monospace"
              fill={isBull ? "#19E58C" : "#FF9AA8"}
            >
              OB
            </text>
          </g>
        )}

        {/* Area Fill Under Price Curve */}
        {areaPolygon && (
          <polygon points={areaPolygon} fill={`url(#area-${item.ticker}-${isBull ? "b" : "s"})`} />
        )}

        {/* Dotted Blue VWAP Reference Line */}
        {vwap && (
          <g>
            <line
              x1={4}
              y1={yOf(vwap)}
              x2={nowX}
              y2={yOf(vwap)}
              stroke="#6FA3FF"
              strokeDasharray="2.5 2"
              strokeWidth={1}
            />
            <text
              x={nowX - 4}
              y={Math.max(10, Math.min(H - 5, yOf(vwap) - 3))}
              textAnchor="end"
              fontSize="6.5"
              fontWeight="600"
              fontFamily="monospace"
              fill="#6FA3FF"
            >
              VWAP {formatInr(vwap, 1)}
            </text>
          </g>
        )}

        {/* OHLC Candlesticks */}
        {bars.map((b, i) => {
          const cx = 6 + (i + 0.5) * candlePitch;
          const up = b.c >= b.o;
          const trendAligned = isBull ? up : !up;
          const bodyTop = yOf(Math.max(b.o, b.c));
          const bodyBot = yOf(Math.min(b.o, b.c));
          const bodyH = Math.max(1.4, bodyBot - bodyTop);
          const col = trendAligned
            ? isBull
              ? "#19E58C"
              : "#FF3B5C"
            : "#64748B";
          return (
            <g key={i}>
              <line
                x1={cx}
                y1={yOf(b.h)}
                x2={cx}
                y2={yOf(b.l)}
                stroke={col}
                strokeWidth={0.9}
                opacity={0.85}
              />
              <rect
                x={cx - candleW / 2}
                y={bodyTop}
                width={candleW}
                height={bodyH}
                fill={col}
                rx={0.5}
              />
            </g>
          );
        })}

        {/* Vertical NOW Dotted Separator */}
        <line
          x1={nowX}
          y1={0}
          x2={nowX}
          y2={H}
          stroke="currentColor"
          className="text-slate-500/50 dark:text-white/40"
          strokeDasharray="1.5 2"
          strokeWidth={0.9}
        />

        {/* Level Guide Lines + Leader Connectors to Price Chips */}
        {chips.map((c) => {
          const stroke =
            c.tag === "SL"
              ? "#FFB020"
              : c.tag === "E"
                ? isBull
                  ? "#E2E8F0"
                  : "#E2E8F0"
                : isBull
                  ? "#19E58C"
                  : "#FF3B5C";
          return (
            <g key={c.tag}>
              <line
                x1={nowX}
                y1={c.ty}
                x2={nowX + 12}
                y2={c.ty}
                stroke={stroke}
                strokeDasharray={c.tag === "SL" ? "3 2" : c.tag === "T1" ? "1.5 2" : undefined}
                strokeWidth={0.8}
                opacity={0.85}
              />
              <line
                x1={nowX + 12}
                y1={c.ty}
                x2={W - 72}
                y2={c.y}
                stroke={stroke}
                strokeWidth={0.7}
                opacity={0.65}
              />
            </g>
          );
        })}

        {/* Live Price Glowing Dot at NOW */}
        <circle
          cx={nowX}
          cy={yOf(zPrice)}
          r={3.2}
          fill="#FFFFFF"
          stroke={isBull ? "#19E58C" : "#FF3B5C"}
          strokeWidth={1.5}
        />

        {/* R:R Badge on Projection */}
        <text
          x={nowX + 8}
          y={isBull ? Math.max(9, yOf(r2) + 8) : Math.min(H - 5, yOf(r2) - 4)}
          textAnchor="middle"
          fontSize="6.5"
          fontWeight="700"
          fontFamily="monospace"
          fill={isBull ? "#7CFFC4" : "#FF9AA8"}
        >
          {rrRatio.toFixed(1)}R
        </text>
      </svg>

      {/* Top-Left / Bottom-Left Inside-Chart Legend */}
      {showLegend && (
        <div
          className={`pointer-events-none absolute left-1.5 ${
            isBull ? "top-1.5" : "bottom-1.5"
          } flex flex-col gap-0.5 rounded bg-white/85 dark:bg-[#04070B]/75 px-1.5 py-0.5 border border-slate-900/5 dark:border-white/[0.05]`}
        >
          <span
            className={`text-[7.5px] font-bold tracking-wider uppercase leading-none ${
              isBull ? "text-emerald-700 dark:text-[#7CFFC4]" : "text-rose-700 dark:text-[#FF9AA8]"
            }`}
          >
            {buildup}
          </span>
          <span className="text-[8px] font-mono text-slate-600 dark:text-slate-300 leading-none">
            Flow {flowAgree}/5 · {fc?.buy_pct != null ? `Buy ${fc.buy_pct.toFixed(0)}%` : "OHLCV"}
          </span>
        </div>
      )}

      {/* Right-Edge Stacked Price Chips (R2, R1, Z, S1) */}
      <div className="pointer-events-none absolute right-[2px] inset-y-0 w-[68px]">
        {chips.map((c) => {
          const badgeStyle =
            c.tag === "T2"
              ? isBull
                ? "border-emerald-500/90 bg-emerald-500/20 text-emerald-800 dark:bg-[#0B1E18] dark:text-[#C9FFE9]"
                : "border-rose-500/90 bg-rose-500/20 text-rose-800 dark:bg-[#220B11] dark:text-[#FFD3DC]"
              : c.tag === "T1"
                ? isBull
                  ? "border-dashed border-emerald-500/70 bg-white/95 text-emerald-700 dark:bg-[#0A0E14] dark:text-[#7CFFC4]"
                  : "border-dashed border-rose-500/70 bg-white/95 text-rose-700 dark:bg-[#0A0E14] dark:text-[#FF9AA8]"
                : c.tag === "E"
                  ? "border-slate-700 bg-white text-slate-950 dark:border-white/80 dark:bg-[#18202C] dark:text-white"
                  : "border-amber-500/90 bg-amber-50 text-amber-800 dark:bg-[#1E1508] dark:text-[#FFC65C]";
          return (
            <div
              key={c.tag}
              style={{ top: Math.max(2, Math.min(H - 16, c.y - 7)) }}
              className={`absolute right-0 w-full h-[14px] px-1 rounded-[2px] border flex items-center justify-between text-[8px] font-mono font-bold tabular-nums leading-none shadow-xs ${badgeStyle}`}
            >
              <span className="opacity-80 text-[7px]">{c.key}</span>
              <span>{formatInr(c.price)}</span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

interface HeroTradeTicketProps {
  item: OrderBlockItem;
  rank: 1 | 2 | 3;
  highlighted?: boolean;
  dimmed?: boolean;
  onHover?: (ticker: string | null) => void;
  onClick?: (item: OrderBlockItem) => void;
  className?: string;
}

export function HeroTradeTicket({
  item,
  rank,
  highlighted = false,
  dimmed = false,
  onHover,
  onClick,
  className = "",
}: HeroTradeTicketProps) {
  const isBull = item.aligned_side === "BULL";
  const isHero1 = rank === 1;
  const fc = item.flow_confluence;
  const ob = item.order_block;
  const tp = item.trade_plan;
  const agree = fc?.agree ?? 0;
  const totalChecks = fc?.total_checks ?? 5;
  const score = Math.round(item.setup_score);
  const absChg = item.abs_chg ?? item.price - item.prev_close;

  const s1 = ob?.ob_sl ?? tp?.ob_sl ?? (isBull ? item.price * 0.985 : item.price * 1.015);
  const zLo = ob ? Math.min(ob.bot, ob.top) : item.price;
  const zHi = ob ? Math.max(ob.bot, ob.top) : item.price;
  const r1 = tp?.target_1 ?? (isBull ? item.price * 1.025 : item.price * 0.975);
  const r2 = tp?.target_2 ?? (isBull ? item.price * 1.042 : item.price * 0.958);
  const riskPct = tp?.risk_pct ?? (item.price > 0 ? Math.abs(item.price - s1) / item.price * 100 : 1.5);
  const rrRatio = tp?.rr_ratio ?? 2.8;

  const ringRadius = isHero1 ? 13 : 10.5;
  const ringCirc = 2 * Math.PI * ringRadius;
  const ringOffset = ringCirc * (1 - Math.max(0, Math.min(100, score)) / 100);

  const cardSurface = isBull
    ? "border-emerald-500/45 dark:border-[#19E58C]/45 bg-gradient-to-br from-[#E2F5EB] via-[#F5FBF8] to-[#FFFFFF] dark:from-[#1B4F3B]/95 dark:via-[#0F2429]/95 dark:to-[#0A1118]/98"
    : "border-rose-500/45 dark:border-[#FF3B5C]/45 bg-gradient-to-br from-[#FBE4E8] via-[#FCF4F5] to-[#FFFFFF] dark:from-[#571A29]/95 dark:via-[#1E141E]/95 dark:to-[#0C1018]/98";

  const highlightRing = highlighted
    ? "ring-2 ring-slate-900/60 dark:ring-white/80 shadow-xl z-10"
    : "hover:border-slate-700/60 dark:hover:border-white/50";

  return (
    <div
      role="button"
      tabIndex={0}
      onClick={() => onClick?.(item)}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onClick?.(item);
        }
      }}
      onMouseEnter={() => onHover?.(item.ticker)}
      onMouseLeave={() => onHover?.(null)}
      className={`group relative overflow-hidden rounded-[10px] border transition-all duration-150 cursor-pointer select-none ${cardSurface} ${highlightRing} ${
        dimmed ? "opacity-35" : "opacity-100"
      } ${isHero1 ? "p-2.5 pl-5" : "p-2 pl-5"} ${className}`}
    >
      {/* Top Specular Edge */}
      <div className="pointer-events-none absolute inset-x-4 top-0 h-[1px] bg-gradient-to-r from-transparent via-white/80 dark:via-white/40 to-transparent" />

      {/* Left Glowing Accent Edge */}
      <div
        className={`pointer-events-none absolute left-0 top-2.5 bottom-2.5 w-[2.5px] rounded-r ${
          isBull
            ? "bg-emerald-600 dark:bg-[#19E58C] shadow-[0_0_8px_rgba(25,229,140,0.8)]"
            : "bg-rose-600 dark:bg-[#FF3B5C] shadow-[0_0_8px_rgba(255,59,92,0.8)]"
        }`}
      />

      {/* Far-Left Miniature Depth Rail */}
      <div className="pointer-events-none absolute left-[4px] inset-y-2 w-[10px] flex flex-col justify-between opacity-75">
        {(item.ladder?.bins || []).slice(0, isHero1 ? 12 : 8).map((b, i) => (
          <div key={i} className="flex items-center justify-between h-[2px] gap-[1px]">
            <span
              className="h-full bg-emerald-500/80"
              style={{ width: `${Math.max(20, Math.min(100, b.buy_width_pct))}%` }}
            />
            <span
              className="h-full bg-rose-500/80"
              style={{ width: `${Math.max(20, Math.min(100, b.sell_width_pct))}%` }}
            />
          </div>
        ))}
      </div>
      <div className="pointer-events-none absolute left-[16px] inset-y-2 w-[1px] bg-slate-900/10 dark:bg-white/10" />

      {/* Main Content Grid: Left Info + Right Mini Candlestick Chart */}
      <div className="grid grid-cols-12 gap-2 items-stretch">
        {/* Left Info Column */}
        <div className="col-span-5 flex flex-col justify-between min-w-0">
          {/* Row A: Monogram + Ticker + Name */}
          <div className="flex items-center gap-1.5 min-w-0">
            <div
              className={`shrink-0 rounded-[6px] flex items-center justify-center font-bold text-white border shadow-xs ${
                isHero1 ? "h-7 w-7 text-[12px]" : "h-6 w-6 text-[10px]"
              } ${
                isBull
                  ? "bg-gradient-to-br from-emerald-600 to-emerald-950 border-emerald-400/50"
                  : "bg-gradient-to-br from-rose-600 to-rose-950 border-rose-400/50"
              }`}
            >
              {getMonogram(item.ticker)}
            </div>
            <div className="min-w-0">
              <div
                className={`font-extrabold tracking-tight text-slate-950 dark:text-[#EEF3FA] leading-none truncate ${
                  isHero1 ? "text-[16px]" : "text-[14px]"
                }`}
              >
                {item.ticker}
              </div>
              {isHero1 && (
                <div className="text-[9px] text-slate-600 dark:text-slate-300/80 truncate mt-0.5">
                  {item.name} · <span className="uppercase font-semibold">{item.sector}</span>
                </div>
              )}
            </div>
          </div>

          {/* Row B: BULLISH/BEARISH Pill + Score Ring + Vertical Flow Pips */}
          <div className="flex items-center gap-1.5 my-1">
            <span
              className={`inline-flex items-center justify-center rounded-[4px] px-2 font-extrabold tracking-widest uppercase leading-none shadow-xs ${
                isHero1 ? "h-[22px] text-[10px]" : "h-[19px] text-[9px]"
              } ${
                isBull
                  ? "bg-emerald-600 text-white dark:bg-[#19E58C] dark:text-[#04060A]"
                  : "bg-rose-600 text-white dark:bg-[#FF3B5C] dark:text-[#04060A]"
              }`}
            >
              {isBull ? "BULLISH" : "BEARISH"}
            </span>

            {/* Score Circle */}
            <div className="relative flex items-center justify-center shrink-0" style={{ width: isHero1 ? 30 : 25, height: isHero1 ? 30 : 25 }}>
              <svg width={isHero1 ? 30 : 25} height={isHero1 ? 30 : 25} className="-rotate-90">
                <circle
                  cx={isHero1 ? 15 : 12.5}
                  cy={isHero1 ? 15 : 12.5}
                  r={ringRadius}
                  fill="none"
                  stroke="currentColor"
                  strokeWidth={2.5}
                  className="text-slate-900/10 dark:text-white/15"
                />
                <circle
                  cx={isHero1 ? 15 : 12.5}
                  cy={isHero1 ? 15 : 12.5}
                  r={ringRadius}
                  fill="none"
                  stroke={isBull ? "#19E58C" : "#FF3B5C"}
                  strokeWidth={2.5}
                  strokeDasharray={ringCirc}
                  strokeDashoffset={ringOffset}
                  strokeLinecap="round"
                />
              </svg>
              <span className="absolute text-[9px] font-mono font-bold text-slate-900 dark:text-white">
                {score}
              </span>
            </div>

            {/* Vertical 5-Pip Stack */}
            <div className="flex flex-col gap-[2px]">
              {Array.from({ length: totalChecks }, (_, i) => (
                <span
                  key={i}
                  className={`h-[3.5px] w-[3.5px] rounded-full ${
                    i < agree
                      ? isBull
                        ? "bg-emerald-600 dark:bg-[#19E58C]"
                        : "bg-rose-600 dark:bg-[#FF3B5C]"
                      : "bg-slate-400/35 dark:bg-white/20"
                  }`}
                />
              ))}
            </div>
          </div>

          {/* Row C & D: Giant % Change + LTP + Abs Change */}
          <div className="leading-none">
            <div
              className={`font-mono font-extrabold tabular-nums tracking-tighter ${
                isHero1 ? "text-[28px] xl:text-[31px]" : "text-[20px] xl:text-[22px]"
              } ${
                isBull
                  ? "text-emerald-700 dark:text-[#7CFFC4]"
                  : "text-rose-700 dark:text-[#FF9AA8]"
              }`}
            >
              {item.chg_pct >= 0 ? "+" : ""}
              {item.chg_pct.toFixed(2)}%
            </div>
            <div className="mt-0.5 flex flex-wrap items-baseline gap-1.5 font-mono tabular-nums">
              <span className="text-[11px] font-semibold text-slate-900 dark:text-[#EEF3FA]">
                ₹{formatInr(item.price)}
              </span>
              <span
                className={`text-[10px] font-semibold ${
                  isBull ? "text-emerald-700 dark:text-[#7CFFC4]" : "text-rose-700 dark:text-[#FF9AA8]"
                }`}
              >
                {absChg >= 0 ? "+" : ""}
                {formatInr(absChg)}
              </span>
            </div>
          </div>
        </div>

        {/* Right Mini Candlestick Chart */}
        <div className="col-span-7 flex items-stretch">
          <MiniOBCandleChart
            item={item}
            height={isHero1 ? 112 : 84}
            showTimeAxis={isHero1}
            showLegend={true}
          />
        </div>
      </div>

      {/* Bottom Level Strip (Hero #1 gets 5-column plan + R:R bar; #2 & #3 get sleek compact strip) */}
      {isHero1 ? (
        <div className="mt-2 pt-1.5 border-t border-slate-900/10 dark:border-white/10">
          <div className="grid grid-cols-5 gap-1 text-[9.5px] font-mono tabular-nums leading-tight">
            <div>
              <div className="text-[7px] font-sans font-bold uppercase tracking-wider text-amber-700 dark:text-[#FFC65C]">
                {isBull ? "SUPPORT 1" : "RESISTANCE 1"}
              </div>
              <div className="font-bold text-amber-800 dark:text-[#FFB020]">{formatInr(s1)}</div>
            </div>
            <div className="col-span-2">
              <div className="text-[7px] font-sans font-bold uppercase tracking-wider text-slate-500 dark:text-slate-300/70">
                ZONE
              </div>
              <div className="font-semibold text-slate-900 dark:text-[#F4F7FB] truncate">
                {formatInr(zLo)}–{formatInr(zHi)}
              </div>
            </div>
            <div>
              <div
                className={`text-[7px] font-sans font-bold uppercase tracking-wider ${
                  isBull ? "text-emerald-700 dark:text-[#7CFFC4]/80" : "text-rose-700 dark:text-[#FF9AA8]/80"
                }`}
              >
                {isBull ? "RESISTANCE 1" : "SUPPORT 1"}
              </div>
              <div
                className={`font-semibold ${
                  isBull ? "text-emerald-800 dark:text-[#7CFFC4]" : "text-rose-800 dark:text-[#FF9AA8]"
                }`}
              >
                {formatInr(r1)}
              </div>
            </div>
            <div className="text-right">
              <div className="text-[7px] font-sans font-bold uppercase tracking-wider text-slate-500 dark:text-slate-300/75">
                RISK {riskPct.toFixed(2)}%
              </div>
              <div className="font-extrabold text-slate-950 dark:text-white">
                1:{rrRatio.toFixed(1)}
              </div>
            </div>
          </div>
          {/* Multi-segment R:R Bar */}
          <div className="mt-1.5 relative h-[5px] rounded-full bg-slate-900/10 dark:bg-white/[0.06] overflow-hidden flex">
            <div className="h-full w-[22%] bg-amber-500/80" />
            <div className="h-full w-[12%] bg-slate-400/50 dark:bg-white/45" />
            <div
              className={`h-full flex-1 ${
                isBull
                  ? "bg-gradient-to-r from-emerald-500/40 to-emerald-400"
                  : "bg-gradient-to-r from-rose-500/40 to-rose-400"
              }`}
            />
          </div>
        </div>
      ) : (
        <div className="mt-1.5 pt-1 border-t border-slate-900/10 dark:border-white/10 flex items-center justify-between gap-2 text-[9px] font-mono tabular-nums whitespace-nowrap overflow-hidden">
          <span className="truncate">
            <span className="text-[7.5px] font-sans font-bold text-slate-500 dark:text-slate-400 mr-1">ZONE</span>
            <strong className="text-slate-900 dark:text-[#F4F7FB]">
              {formatInr(zLo)}–{formatInr(zHi)}
            </strong>
          </span>
          <span>
            <span className="text-[7.5px] font-sans font-bold text-slate-500 dark:text-slate-400 mr-1">
              {isBull ? "R1" : "S1"}
            </span>
            <strong className={isBull ? "text-emerald-700 dark:text-[#7CFFC4]" : "text-rose-700 dark:text-[#FF9AA8]"}>
              {formatInr(r1)}
            </strong>
          </span>
          <span>
            <span className="text-[7.5px] font-sans font-bold text-slate-500 dark:text-slate-400 mr-1">
              {isBull ? "R2" : "S2"}
            </span>
            <strong className={isBull ? "text-emerald-700 dark:text-[#7CFFC4]" : "text-rose-700 dark:text-[#FF9AA8]"}>
              {formatInr(r2)}
            </strong>
          </span>
          <span className="font-extrabold text-slate-950 dark:text-white">
            1:{rrRatio.toFixed(1)}
          </span>
        </div>
      )}
    </div>
  );
}
