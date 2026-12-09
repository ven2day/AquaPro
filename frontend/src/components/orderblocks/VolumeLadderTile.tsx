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

export interface OrderBlockItem {
  ticker: string;
  symbol: string;
  name: string;
  sector: string;
  price: number;
  prev_close: number;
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
  ladder?: VolumeLadder;
  trade_plan?: {
    side: "BULL" | "BEAR";
    entry: number;
    ob_sl: number;
    target_1: number;
    target_2: number;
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
  in_ob_zone: boolean;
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
      className={`rounded-lg border border-border/70 bg-slate-950/90 dark:bg-[#05080f] text-slate-100 select-none ${
        compact ? "p-2" : "p-2.5"
      }`}
      onMouseLeave={() => setHoverIdx(null)}
    >
      {/* Top micro price legend */}
      <div className="flex items-center justify-between gap-2 pb-1.5 text-[10px] font-mono text-slate-400">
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
          const obBorderColor = isBull ? "border-emerald-400/80" : "border-rose-400/80";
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
                  ? `border-l-[3px] ${isBull ? "border-l-emerald-400" : "border-l-rose-400"} ${
                      isObStart ? `border-t ${obBorderColor}` : ""
                    } ${isObEnd ? `border-b ${obBorderColor}` : ""}`
                  : bin.in_value_area
                    ? "border-l-2 border-l-sky-300/65"
                    : "border-l-2 border-l-transparent"
              } ${hoverIdx === idx ? "bg-white/10" : ""}`}
            >
              {/* Bar track (uniform 4x avg density scale) */}
              <div className={`relative flex-1 overflow-hidden rounded-[1px] bg-white/[0.04] ${rowHeight}`}>
                {bin.norm_width_pct > 0 && (
                  <div
                    className="relative flex h-full items-center overflow-hidden rounded-[1px]"
                    style={{ width: `${Math.max(2, bin.norm_width_pct)}%` }}
                  >
                    {/* Base POC/VA neutral highlight */}
                    <div
                      className={`absolute inset-0 ${
                        bin.is_poc
                          ? "bg-slate-100/90"
                          : bin.in_value_area
                            ? "bg-slate-300/35"
                            : "bg-slate-400/20"
                      }`}
                    />
                    {/* Aggressive Buy / Sell split */}
                    {!bin.is_poc && (
                      <>
                        <div
                          className="relative h-full bg-emerald-400/85"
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
                    {/* End tick when density > 4x */}
                    {bin.capped && (
                      <div className="absolute right-0 top-0 bottom-0 w-[2px] bg-white shadow-[0_0_4px_#fff]" />
                    )}
                  </div>
                )}

                {/* Dotted VWAP marker */}
                {bin.has_vwap && (
                  <div
                    className="pointer-events-none absolute inset-x-0 top-1/2 -translate-y-1/2 border-t border-dotted border-sky-400"
                    title={vwap ? `Session VWAP ₹${vwap}` : "VWAP"}
                  />
                )}
              </div>

              {/* Right micro markers (POC / OB / VWAP / LTP) */}
              <div className="flex w-[64px] shrink-0 items-center justify-end gap-1 text-[9px] font-mono leading-none">
                {bin.is_poc && (
                  <span className="rounded bg-white px-1 py-[1px] font-bold text-slate-950">
                    POC
                  </span>
                )}
                {bin.has_vwap && !bin.is_poc && !bin.has_ltp && (
                  <span className="text-sky-300 font-semibold">VWAP</span>
                )}
                {isObStart && !bin.has_ltp && (
                  <span
                    className={`rounded px-1 py-[1px] font-bold ${
                      isBull ? "bg-emerald-500/25 text-emerald-300" : "bg-rose-500/25 text-rose-300"
                    }`}
                  >
                    OB
                  </span>
                )}
                {bin.has_ltp && (
                  <span className="rounded bg-white px-1 py-[1px] font-bold text-slate-950 shadow-xs">
                    ₹{ltp.toFixed(0)}
                  </span>
                )}
                {!bin.is_poc && !bin.has_vwap && !isObStart && !bin.has_ltp && (
                  <span className="text-[8px] text-slate-500 tabular-nums">
                    {bin.price_mid.toFixed(0)}
                  </span>
                )}
              </div>
            </div>
          );
        })}
      </div>

      {/* Interactive inspector footer */}
      <div className="mt-1.5 flex items-center justify-between gap-2 border-t border-white/10 pt-1 text-[10px] font-mono text-slate-400 min-h-[18px]">
        {hovered ? (
          <>
            <span className="text-slate-200 truncate">
              ₹{hovered.price_low.toFixed(1)}–{hovered.price_high.toFixed(1)} ·{" "}
              <span className="text-sky-300">{hovered.density.toFixed(1)}x</span> avg
            </span>
            <span className="shrink-0">
              <span className="text-emerald-300">B {buyFrac(hovered)}%</span>
              {" / "}
              <span className="text-rose-300">S {100 - buyFrac(hovered)}%</span>
              {hovered.is_poc ? " · POC" : hovered.in_ob_zone ? " · OB" : hovered.in_value_area ? " · VA" : ""}
            </span>
          </>
        ) : (
          <>
            <span>Hover bars to inspect liquidity</span>
            {ob ? (
              <span className={isBull ? "text-emerald-300" : "text-rose-300"}>
                OB ₹{ob.bot}–{ob.top}
              </span>
            ) : (
              <span className="text-slate-500">No active OB</span>
            )}
          </>
        )}
      </div>
    </div>
  );
}
