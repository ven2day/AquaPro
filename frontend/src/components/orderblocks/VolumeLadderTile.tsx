"use client";

import { useState } from "react";

export interface VolumeLadderBin {
  price_low: number;
  price_high: number;
  price_mid: number;
  total_vol: number;
  buy_vol: number;
  sell_vol: number;
  density: number;
  norm_width_pct: number;
  buy_width_pct: number;
  sell_width_pct: number;
  capped: boolean;
  is_poc: boolean;
  in_value_area: boolean;
  in_ob_zone: boolean;
  has_ltp: boolean;
  has_vwap: boolean;
}

export interface VolumeLadder {
  bins: VolumeLadderBin[];
  poc: number | null;
  vah: number | null;
  val: number | null;
  lo?: number;
  hi?: number;
  avg_bin_vol: number;
  total_vol: number;
}

export interface OrderBlockZone {
  side: "BULL" | "BEAR";
  bull: boolean;
  bot: number;
  top: number;
  mid: number;
  status: "IN_ZONE" | "UNTESTED" | "RETESTED_HELD" | "MITIGATED" | string;
  quality: number;
  quality_notes?: string[];
  dist_pct?: number | null;
  age_bars?: number;
  ob_sl?: number | null;
  date_str?: string | null;
  str?: number;
}

export interface FlowCheck {
  key: string;
  label: string;
  dir: number;
}

export interface FlowConfluence {
  side: "BULL" | "BEAR" | "FLAT" | string;
  agree: number;
  total_checks: number;
  bull: number;
  bear: number;
  neutral: number;
  score: number;
  strength_score?: number;
  label: string;
  vwap?: number | null;
  poc?: number | null;
  buy_pct?: number | null;
  cvd?: number | null;
  book_imbalance_pct?: number | null;
  rupee_flow_cr?: number | null;
  checks?: FlowCheck[];
}

export interface SparkBar {
  t: string;
  o: number;
  h: number;
  l: number;
  c: number;
}

export interface SmcFvgZone {
  side: "BULL" | "BEAR";
  bot: number;
  top: number;
  mid: number;
  gap_pct: number;
  filled_pct: number;
  dist_pct: number;
  age_bars: number;
  date_str?: string | null;
}

export interface SmcStructure {
  smc_bias?: "BULLISH" | "BEARISH" | "NEUTRAL" | string;
  latest_bos_choch?: string | null;
  structure_level?: number | null;
  structure_age_bars?: number | null;
  structure_date?: string | null;
  liquidity_sweep?: {
    type: "BULL_SWEEP" | "BEAR_SWEEP" | string;
    level: number;
    age_bars: number;
    date_str?: string | null;
  } | null;
  bull_fvg?: SmcFvgZone | null;
  bear_fvg?: SmcFvgZone | null;
  bull_fvg_count?: number;
  bear_fvg_count?: number;
}

export interface OrderBlockItem {
  ticker: string;
  symbol: string;
  name: string;
  sector: string;
  price: number;
  prev_close: number;
  abs_chg?: number;
  chg_pct: number;
  atr14: number;
  aligned_side: "BULL" | "BEAR";
  flow_source: string;
  buildup?: string | null;
  doi?: number | null;
  rel_volume?: number | null;
  flow_confluence: FlowConfluence;
  order_block?: OrderBlockZone | null;
  best_bull_ob?: OrderBlockZone | null;
  best_bear_ob?: OrderBlockZone | null;
  ob_zones?: OrderBlockZone[];
  smc_structure?: SmcStructure | null;
  ladder?: VolumeLadder;
  spark_bars?: SparkBar[];
  ob_bar_idx?: number;
  plume_series?: number[];
  trade_plan?: {
    side: "BULL" | "BEAR";
    entry: number;
    ob_sl: number;
    target_1: number;
    target_2: number;
    risk_pct?: number;
    rr_ratio?: number;
  };
  setup_score: number;
  is_hero?: boolean;
  hero_rank?: number | null;
}

export interface SectorSummary {
  sector: string;
  total: number;
  bull: number;
  bear: number;
  avg_chg_pct: number;
}

export interface PulseDot {
  ticker: string;
  sector: string;
  chg_pct: number;
  side: "BULL" | "BEAR";
  setup_score: number;
  agree: number;
  is_hero: boolean;
  is_selected?: boolean;
  in_ob_zone: boolean;
  plume_series?: number[];
}

export interface OrderBlockTerminalResponse {
  universe: string;
  interval: "15m" | "1h" | "4h" | "1d";
  period: string;
  sort: "SETUP_SCORE" | "MAX_GAINS" | "FLOW_SCORE";
  side: "ALL" | "BULL" | "BEAR";
  sector: string;
  total_scanned: number;
  market_open: boolean;
  generated_at_ist: string;
  feeds: {
    ohlcv: { active: boolean; symbols: number };
    dhan: { configured: boolean; active: boolean; depth_symbols: number };
    tredye: {
      configured: boolean;
      enabled: boolean;
      mode: string;
      email_masked?: string | null;
      has_cookie: boolean;
      has_password: boolean;
      cached_stocks: number;
      matched_symbols: number;
      last_synced_ist?: string | null;
      last_error?: string | null;
    };
  };
  pulse: {
    n_bull: number;
    n_bear: number;
    total: number;
    bull_pct: number;
    top_bull_sector?: SectorSummary | null;
    top_bear_sector?: SectorSummary | null;
    sectors: SectorSummary[];
    dots: PulseDot[];
  };
  hero_bulls: OrderBlockItem[];
  hero_bears: OrderBlockItem[];
  bulls: OrderBlockItem[];
  bears: OrderBlockItem[];
}

export function getMonogram(ticker: string): string {
  const clean = ticker.replace(/[^A-Z0-9]/gi, "").toUpperCase();
  if (clean.length <= 2) return clean;
  return clean[0] + (clean[Math.min(4, clean.length - 1)] || clean[1]);
}

export function formatInr(n: number | null | undefined, decimals = 2): string {
  if (n == null || !Number.isFinite(n)) return "—";
  return n.toLocaleString("en-IN", {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  });
}

export function inferBuildupLabel(item: OrderBlockItem): string {
  if (item.buildup) {
    return item.buildup.toUpperCase().replace(/\bBUILDUP\b/, "BUILD-UP");
  }
  const isBull = item.aligned_side === "BULL";
  const agree = item.flow_confluence?.agree ?? 0;
  if (isBull) return agree >= 3 ? "LONG BUILD-UP" : "SHORT COVERING";
  return agree >= 3 ? "SHORT BUILD-UP" : "LONG UNWINDING";
}

interface MosaicTileProps {
  item: OrderBlockItem;
  tier: "c1" | "c2" | "c3" | "c4";
  rank: number;
  highlighted?: boolean;
  dimmed?: boolean;
  onHover?: (ticker: string | null) => void;
  onClick?: (item: OrderBlockItem) => void;
  className?: string;
}

export function MosaicTile({
  item,
  tier,
  rank,
  highlighted = false,
  dimmed = false,
  onHover,
  onClick,
  className = "",
}: MosaicTileProps) {
  const isBull = item.aligned_side === "BULL";
  const bins = item.ladder?.bins || [];
  const ob = item.order_block;
  const agree = item.flow_confluence?.agree ?? 0;
  const totalChecks = item.flow_confluence?.total_checks ?? 5;
  const buildup = inferBuildupLabel(item);
  const isPick = tier === "c1";
  const showBuildup = tier === "c1" || tier === "c2";
  const showLtpChip = tier === "c1" || tier === "c2" || tier === "c3";

  const borderCls = highlighted
    ? "border-slate-900 dark:border-white ring-1 ring-slate-900/40 dark:ring-white/60 shadow-lg z-10"
    : isBull
      ? isPick
        ? "border-emerald-600/70 dark:border-[#19E58C]/65 shadow-[0_0_16px_rgba(25,229,140,0.14)]"
        : "border-emerald-600/35 dark:border-[#19E58C]/32 hover:border-emerald-500/75"
      : isPick
        ? "border-rose-600/70 dark:border-[#FF3B5C]/65 shadow-[0_0_16px_rgba(255,59,92,0.14)]"
        : "border-rose-600/35 dark:border-[#FF3B5C]/32 hover:border-rose-500/75";

  const bgGradient = isBull
    ? "bg-gradient-to-b from-emerald-500/[0.08] to-white/95 dark:from-[#19E58C]/[0.07] dark:to-[#080C13]/95"
    : "bg-gradient-to-b from-rose-500/[0.08] to-white/95 dark:from-[#FF3B5C]/[0.07] dark:to-[#080C13]/95";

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
      title={`${item.ticker} (${item.sector}) · ${item.chg_pct >= 0 ? "+" : ""}${item.chg_pct.toFixed(2)}% · ₹${formatInr(item.price)} · Score ${Math.round(item.setup_score)} · Click to inspect`}
      className={`group relative overflow-hidden cursor-pointer select-none transition-all duration-150 ${
        tier === "c4" ? "rounded-[4px]" : "rounded-[6px]"
      } border ${borderCls} ${bgGradient} ${dimmed ? "opacity-30" : "opacity-100"} ${className}`}
    >
      {/* Background VAP Ladder Bars */}
      <div className="absolute inset-0 flex flex-col justify-between py-[2px] px-[2px] pointer-events-none">
        {bins.slice(0, tier === "c4" ? 10 : tier === "c3" ? 12 : 16).map((bin, idx) => {
          const buyFrac = bin.total_vol > 0 ? (bin.buy_vol / bin.total_vol) * 100 : isBull ? 65 : 35;
          const sellFrac = 100 - buyFrac;
          const barWidth = Math.max(8, Math.min(100, bin.norm_width_pct));
          return (
            <div
              key={`${bin.price_low}-${idx}`}
              className={`relative flex-1 flex items-center my-[0.5px] ${
                bin.in_ob_zone
                  ? isBull
                    ? "bg-emerald-500/18 dark:bg-[#19E58C]/16 border-l-2 border-l-emerald-500 dark:border-l-[#7CFFC4]"
                    : "bg-rose-500/18 dark:bg-[#FF3B5C]/16 border-l-2 border-l-rose-500 dark:border-l-[#FF9AA8]"
                  : bin.in_value_area
                    ? "border-l border-l-slate-400/45 dark:border-l-slate-400/50"
                    : ""
              }`}
            >
              <div
                className="h-[72%] min-h-[1.5px] flex overflow-hidden rounded-[0.5px]"
                style={{ width: `${barWidth}%` }}
              >
                {bin.is_poc ? (
                  <div className="w-full h-full bg-slate-700/80 dark:bg-[#ECF2FA]/85" />
                ) : (
                  <>
                    <div
                      className={`h-full ${
                        bin.in_value_area
                          ? "bg-emerald-600/70 dark:bg-[#19E58C]/72"
                          : "bg-emerald-600/35 dark:bg-[#19E58C]/38"
                      }`}
                      style={{ width: `${buyFrac}%` }}
                    />
                    <div
                      className={`h-full ${
                        bin.in_value_area
                          ? "bg-rose-600/70 dark:bg-[#FF3B5C]/72"
                          : "bg-rose-600/35 dark:bg-[#FF3B5C]/38"
                      }`}
                      style={{ width: `${sellFrac}%` }}
                    />
                  </>
                )}
              </div>
              {bin.has_vwap && (
                <div className="absolute inset-x-0 top-1/2 border-t border-dotted border-blue-500/75 dark:border-[#6FA3FF]/75" />
              )}
              {bin.has_ltp && (
                <div className="absolute inset-x-0 top-1/2 border-t border-dashed border-slate-700/75 dark:border-[#F4F7FF]/75" />
              )}
            </div>
          );
        })}
      </div>

      {/* Corner Reticle Brackets on Pick / c2 */}
      {(isPick || tier === "c2") && (
        <>
          <span
            className={`pointer-events-none absolute top-[2px] left-[2px] w-1.5 h-1.5 border-t-[1.5px] border-l-[1.5px] ${
              isBull ? "border-emerald-600 dark:border-[#19E58C]" : "border-rose-600 dark:border-[#FF3B5C]"
            }`}
          />
          <span
            className={`pointer-events-none absolute top-[2px] right-[2px] w-1.5 h-1.5 border-t-[1.5px] border-r-[1.5px] ${
              isBull ? "border-emerald-600 dark:border-[#19E58C]" : "border-rose-600 dark:border-[#FF3B5C]"
            }`}
          />
          <span
            className={`pointer-events-none absolute bottom-[2px] left-[2px] w-1.5 h-1.5 border-b-[1.5px] border-l-[1.5px] ${
              isBull ? "border-emerald-600 dark:border-[#19E58C]" : "border-rose-600 dark:border-[#FF3B5C]"
            }`}
          />
          <span
            className={`pointer-events-none absolute bottom-[2px] right-[2px] w-1.5 h-1.5 border-b-[1.5px] border-r-[1.5px] ${
              isBull ? "border-emerald-600 dark:border-[#19E58C]" : "border-rose-600 dark:border-[#FF3B5C]"
            }`}
          />
        </>
      )}

      {/* Right-Edge Latch for Hero Col 1 Picks */}
      {isPick && (
        <span
          className={`pointer-events-none absolute right-0 top-[20%] bottom-[20%] w-[3px] rounded-l ${
            isBull
              ? "bg-emerald-500 dark:bg-[#19E58C] shadow-[0_0_8px_rgba(25,229,140,0.85)]"
              : "bg-rose-500 dark:bg-[#FF3B5C] shadow-[0_0_8px_rgba(255,59,92,0.85)]"
          }`}
        />
      )}

      {/* Semi-Opaque Label Plate (top-left) */}
      <div
        className={`relative z-10 m-[3px] inline-flex flex-col rounded-[3px] border border-slate-900/10 dark:border-white/[0.06] bg-white/94 dark:bg-[#05080F]/90 shadow-xs backdrop-blur-[1px] ${
          tier === "c4"
            ? "px-1 py-[1.5px] max-w-[calc(100%-22px)]"
            : tier === "c3"
              ? "px-1.5 py-[2px] max-w-[calc(100%-24px)]"
              : "px-1.5 py-1 max-w-[calc(100%-26px)]"
        }`}
      >
        <div className="flex items-center gap-1.5 min-w-0">
          {isPick && (
            <div
              className={`h-5 w-5 shrink-0 rounded-[4px] flex items-center justify-center text-[10px] font-bold text-white border ${
                isBull
                  ? "bg-gradient-to-br from-emerald-600 to-emerald-950 border-emerald-400/60"
                  : "bg-gradient-to-br from-rose-600 to-rose-950 border-rose-400/60"
              }`}
            >
              {getMonogram(item.ticker)}
            </div>
          )}
          <div className="min-w-0 leading-none">
            <div
              className={`font-bold tracking-tight truncate text-slate-950 dark:text-[#F4F7FF] ${
                isPick
                  ? "text-[12px]"
                  : tier === "c2"
                    ? "text-[11px]"
                    : tier === "c3"
                      ? "text-[10px]"
                      : "text-[9.5px]"
              }`}
            >
              {item.ticker}
            </div>
            <div
              className={`font-mono font-bold tabular-nums leading-tight ${
                isBull ? "text-emerald-700 dark:text-[#7CFFC4]" : "text-rose-700 dark:text-[#FFB0BB]"
              } ${isPick ? "text-[11px]" : tier === "c4" ? "text-[9px]" : "text-[9.5px]"}`}
            >
              {item.chg_pct >= 0 ? "+" : ""}
              {item.chg_pct.toFixed(2)}%
            </div>
          </div>
        </div>

        {showBuildup && (
          <div className="mt-0.5 flex flex-wrap items-center gap-1">
            <span
              className={`rounded-[2px] px-1 py-[1px] text-[7px] font-bold tracking-wider uppercase leading-none ${
                isBull
                  ? "bg-emerald-500/15 text-emerald-700 dark:text-[#7CFFC4] border border-emerald-500/25"
                  : "bg-rose-500/15 text-rose-700 dark:text-[#FFB0BB] border border-rose-500/25"
              }`}
            >
              {buildup}
            </span>
            {isPick && (
              <span className="inline-flex items-center gap-[2px]" title={`Flow ${agree}/${totalChecks}`}>
                {Array.from({ length: totalChecks }, (_, i) => (
                  <span
                    key={i}
                    className={`h-[4px] w-[4px] rounded-full ${
                      i < agree
                        ? isBull
                          ? "bg-emerald-500 dark:bg-[#19E58C]"
                          : "bg-rose-500 dark:bg-[#FF3B5C]"
                        : "bg-slate-400/35 dark:bg-white/20"
                    }`}
                  />
                ))}
              </span>
            )}
          </div>
        )}
      </div>

      {/* Top-Right Rank Pill */}
      <span
        className={`absolute top-[3px] right-[4px] z-10 rounded-[3px] px-1 py-[1px] font-mono font-bold leading-none tabular-nums border ${
          isBull
            ? "bg-white/95 dark:bg-[#06090E]/92 text-emerald-700 dark:text-[#7CFFC4] border-emerald-500/40"
            : "bg-white/95 dark:bg-[#06090E]/92 text-rose-700 dark:text-[#FFB0BB] border-rose-500/40"
        } ${isPick ? "text-[9.5px]" : "text-[8px]"}`}
      >
        {String(rank).padStart(2, "0")}
      </span>

      {/* Bottom-Right LTP Chip (matching screenshot black/white badge) */}
      {showLtpChip && (
        <span
          className={`absolute bottom-[4px] right-[6px] z-10 rounded-[2px] px-1 py-[1px] font-mono font-bold leading-none tabular-nums shadow-xs ${
            isPick ? "text-[9px]" : "text-[8px]"
          } bg-slate-900 text-white dark:bg-[#ECF2FA] dark:text-[#05070B]`}
        >
          {formatInr(item.price)}
        </span>
      )}

      {/* Subtle OB + SMC status dot bottom-left on c1 */}
      {isPick && (ob || item.smc_structure?.latest_bos_choch || item.smc_structure?.liquidity_sweep) && (
        <div className="absolute bottom-[4px] left-[4px] z-10 flex items-center gap-1">
          {ob && (
            <span
              className={`rounded-[2px] px-1 py-[1px] font-mono font-bold text-[7.5px] leading-none ${
                ob.status === "IN_ZONE"
                  ? isBull
                    ? "bg-emerald-500/25 text-emerald-700 dark:text-[#7CFFC4]"
                    : "bg-rose-500/25 text-rose-700 dark:text-[#FFB0BB]"
                  : "bg-slate-900/10 dark:bg-white/10 text-slate-700 dark:text-slate-300"
              }`}
            >
              OB {ob.status === "IN_ZONE" ? "IN" : `Q${ob.quality}`}
            </span>
          )}
          {(item.smc_structure?.liquidity_sweep || item.smc_structure?.latest_bos_choch) && (
            <span className="rounded-[2px] px-1 py-[1px] font-mono font-bold text-[7px] leading-none bg-sky-500/20 text-sky-700 dark:text-sky-300">
              {item.smc_structure?.liquidity_sweep
                ? item.smc_structure.liquidity_sweep.type.replace("_SWEEP", " SWP")
                : item.smc_structure?.latest_bos_choch?.replace("_", " ")}
            </span>
          )}
        </div>
      )}
    </div>
  );
}

interface VolumeLadderTileProps {
  ladder?: VolumeLadder;
  ob?: OrderBlockZone | null;
  side: "BULL" | "BEAR";
  ltp: number;
  vwap?: number | null;
  compact?: boolean;
}

export function VolumeLadderTile({
  ladder,
  ob,
  side,
  ltp,
  vwap,
  compact = false,
}: VolumeLadderTileProps) {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);
  const bins = ladder?.bins || [];
  const isBull = side === "BULL";

  if (!bins.length) {
    return (
      <div className="flex h-28 items-center justify-center rounded-lg border border-border/60 bg-muted/20 text-[11px] font-mono text-muted-foreground">
        NO VOLUME LADDER DATA
      </div>
    );
  }

  const hovered = hoverIdx !== null ? bins[hoverIdx] : null;
  const firstObIdx = bins.findIndex((b) => b.in_ob_zone);
  const lastObIdx = (() => {
    for (let i = bins.length - 1; i >= 0; i--) {
      if (bins[i].in_ob_zone) return i;
    }
    return -1;
  })();

  const buyFrac = (b: VolumeLadderBin) =>
    b.total_vol > 0 ? Math.round((b.buy_vol / b.total_vol) * 100) : 50;

  return (
    <div
      className={`rounded-lg border border-slate-200 dark:border-white/10 bg-slate-50 dark:bg-[#05080f] text-slate-900 dark:text-slate-100 select-none ${
        compact ? "p-2" : "p-2.5"
      }`}
      onMouseLeave={() => setHoverIdx(null)}
    >
      {/* Top micro price legend */}
      <div className="flex items-center justify-between gap-2 pb-1.5 text-[10px] font-mono text-slate-500 dark:text-slate-400">
        <span>
          VA {ladder?.val ? `₹${ladder.val}` : "—"}–{ladder?.vah ? `₹${ladder.vah}` : "—"}
        </span>
        <span className="truncate">
          {ladder?.poc ? `POC ₹${ladder.poc}` : ""}{" "}
          {vwap ? `· VWAP ₹${vwap.toFixed(1)}` : ""}
        </span>
      </div>

      {/* Ladder rows */}
      <div className="relative space-y-[2px]">
        {bins.map((bin, idx) => {
          const isObStart = idx === firstObIdx;
          const isObEnd = idx === lastObIdx;
          const obBorderColor = isBull ? "border-emerald-500/80 dark:border-emerald-400/80" : "border-rose-500/80 dark:border-rose-400/80";
          const obBg = bin.in_ob_zone
            ? isBull
              ? "bg-emerald-500/14"
              : "bg-rose-500/14"
            : "";
          const rowHeight = compact ? "h-[7px]" : "h-[9px]";

          return (
            <div
              key={`${bin.price_low}-${idx}`}
              onMouseEnter={() => setHoverIdx(idx)}
              className={`relative flex items-center gap-1.5 rounded-[2px] px-1 transition-colors ${
                compact ? "py-[1px]" : "py-[1.5px]"
              } ${obBg} ${
                bin.in_ob_zone
                  ? `border-l-[3px] ${isBull ? "border-l-emerald-500 dark:border-l-emerald-400" : "border-l-rose-500 dark:border-l-rose-400"} ${
                      isObStart ? `border-t ${obBorderColor}` : ""
                    } ${isObEnd ? `border-b ${obBorderColor}` : ""}`
                  : bin.in_value_area
                    ? "border-l-2 border-l-sky-500/65 dark:border-l-sky-300/65"
                    : "border-l-2 border-l-transparent"
              } ${hoverIdx === idx ? "bg-slate-200/70 dark:bg-white/10" : ""}`}
            >
              <div className={`relative flex-1 overflow-hidden rounded-[1px] bg-slate-200/70 dark:bg-white/[0.04] ${rowHeight}`}>
                {bin.norm_width_pct > 0 && (
                  <div
                    className="relative flex h-full items-center overflow-hidden rounded-[1px]"
                    style={{ width: `${Math.max(2, bin.norm_width_pct)}%` }}
                  >
                    <div
                      className={`absolute inset-0 ${
                        bin.is_poc
                          ? "bg-slate-800/90 dark:bg-slate-100/90"
                          : bin.in_value_area
                            ? "bg-slate-400/40 dark:bg-slate-300/35"
                            : "bg-slate-400/20"
                      }`}
                    />
                    {!bin.is_poc && (
                      <>
                        <div
                          className="relative h-full bg-emerald-500/85 dark:bg-emerald-400/85"
                          style={{
                            width: `${bin.total_vol > 0 ? (bin.buy_vol / bin.total_vol) * 100 : 50}%`,
                          }}
                        />
                        <div
                          className="relative h-full bg-rose-500/85"
                          style={{
                            width: `${bin.total_vol > 0 ? (bin.sell_vol / bin.total_vol) * 100 : 50}%`,
                          }}
                        />
                      </>
                    )}
                    {bin.capped && (
                      <div className="absolute right-0 top-0 bottom-0 w-[2px] bg-slate-900 dark:bg-white shadow-[0_0_4px_#fff]" />
                    )}
                  </div>
                )}

                {bin.has_vwap && (
                  <div
                    className="pointer-events-none absolute inset-x-0 top-1/2 -translate-y-1/2 border-t border-dotted border-blue-500 dark:border-sky-400"
                    title={vwap ? `Session VWAP ₹${vwap}` : "VWAP"}
                  />
                )}
              </div>

              <div className="flex w-[64px] shrink-0 items-center justify-end gap-1 text-[9px] font-mono leading-none">
                {bin.is_poc && (
                  <span className="rounded bg-slate-900 text-white dark:bg-white dark:text-slate-950 px-1 py-[1px] font-bold">
                    POC
                  </span>
                )}
                {bin.has_vwap && !bin.is_poc && !bin.has_ltp && (
                  <span className="text-blue-600 dark:text-sky-300 font-semibold">VWAP</span>
                )}
                {isObStart && !bin.has_ltp && (
                  <span
                    className={`rounded px-1 py-[1px] font-bold ${
                      isBull
                        ? "bg-emerald-500/20 text-emerald-700 dark:text-emerald-300"
                        : "bg-rose-500/20 text-rose-700 dark:text-rose-300"
                    }`}
                  >
                    OB
                  </span>
                )}
                {bin.has_ltp && (
                  <span className="rounded bg-slate-900 text-white dark:bg-white dark:text-slate-950 px-1 py-[1px] font-bold shadow-xs">
                    ₹{ltp.toFixed(0)}
                  </span>
                )}
                {!bin.is_poc && !bin.has_vwap && !isObStart && !bin.has_ltp && (
                  <span className="text-[8px] text-slate-400 dark:text-slate-500 tabular-nums">
                    {bin.price_mid.toFixed(0)}
                  </span>
                )}
              </div>
            </div>
          );
        })}
      </div>

      {/* Interactive inspector footer */}
      <div className="mt-1.5 flex items-center justify-between gap-2 border-t border-slate-200 dark:border-white/10 pt-1 text-[10px] font-mono text-slate-500 dark:text-slate-400 min-h-[18px]">
        {hovered ? (
          <>
            <span className="text-slate-800 dark:text-slate-200 truncate">
              ₹{hovered.price_low.toFixed(1)}–{hovered.price_high.toFixed(1)} ·{" "}
              <span className="text-blue-600 dark:text-sky-300">{hovered.density.toFixed(1)}x</span> avg
            </span>
            <span className="shrink-0">
              <span className="text-emerald-600 dark:text-emerald-300">B {buyFrac(hovered)}%</span>
              {" / "}
              <span className="text-rose-600 dark:text-rose-300">S {100 - buyFrac(hovered)}%</span>
              {hovered.is_poc ? " · POC" : hovered.in_ob_zone ? " · OB" : hovered.in_value_area ? " · VA" : ""}
            </span>
          </>
        ) : (
          <>
            <span>Hover bars to inspect liquidity</span>
            {ob ? (
              <span className={isBull ? "text-emerald-600 dark:text-emerald-300" : "text-rose-600 dark:text-rose-300"}>
                OB ₹{ob.bot}–{ob.top}
              </span>
            ) : (
              <span className="text-slate-400 dark:text-slate-500">No active OB</span>
            )}
          </>
        )}
      </div>
    </div>
  );
}
