"use client";

import { useState } from "react";
import { Calculator, CandlestickChart, Layers, Target, X } from "lucide-react";
import Link from "next/link";
import { Button } from "@/components/ui/button";
import { DecisionVerdictBadge } from "@/components/decision/DecisionVerdictBadge";
import { MiniOBCandleChart } from "./HeroTradeTicket";
import {
  formatInr,
  getMonogram,
  inferBuildupLabel,
  VolumeLadderTile,
  type OrderBlockItem,
} from "./VolumeLadderTile";

interface InspectorOverlayProps {
  item: OrderBlockItem | null;
  rank?: number | null;
  totalSide?: number;
  paperBusy?: boolean;
  deskVerdict?: {
    action: string;
    action_label: string;
    conviction_pct: number;
    gates_passed: number;
    summary: string;
  } | null;
  onClose: () => void;
  onOpenFullChart: (item: OrderBlockItem) => void;
  onOpenPaperTrade: (item: OrderBlockItem) => void;
  onSizeTrade?: (item: OrderBlockItem) => void;
  onFilterSector?: (sector: string) => void;
}

export function InspectorOverlay({
  item,
  rank,
  totalSide,
  paperBusy = false,
  deskVerdict,
  onClose,
  onOpenFullChart,
  onOpenPaperTrade,
  onSizeTrade,
  onFilterSector,
}: InspectorOverlayProps) {
  const [viewTab, setViewTab] = useState<"chart" | "ladder">("chart");

  if (!item) return null;

  const isBull = item.aligned_side === "BULL";
  const fc = item.flow_confluence;
  const ob = item.order_block;
  const tp = item.trade_plan;
  const absChg = item.abs_chg ?? item.price - item.prev_close;
  const s1 = ob?.ob_sl ?? tp?.ob_sl ?? (isBull ? item.price * 0.985 : item.price * 1.015);
  const r1 = tp?.target_1 ?? (isBull ? item.price * 1.025 : item.price * 0.975);
  const r2 = tp?.target_2 ?? (isBull ? item.price * 1.042 : item.price * 0.958);
  const rr = tp?.rr_ratio ?? 2.8;
  const agree = fc?.agree ?? 0;
  const totalChecks = fc?.total_checks ?? 5;
  const buildup = inferBuildupLabel(item);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 backdrop-blur-[2px] p-3"
      onClick={onClose}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className={`relative w-full max-w-[420px] rounded-xl border p-3.5 shadow-2xl transition-all ${
          isBull
            ? "border-emerald-500/45 bg-gradient-to-b from-emerald-50/95 via-white to-white dark:from-[#0E1E19] dark:via-[#080C12] dark:to-[#080C12]"
            : "border-rose-500/45 bg-gradient-to-b from-rose-50/95 via-white to-white dark:from-[#210D14] dark:via-[#080C12] dark:to-[#080C12]"
        }`}
      >
        {/* Side accent bar */}
        <div
          className={`absolute left-0 top-3 bottom-3 w-[3px] rounded-r ${
            isBull
              ? "bg-emerald-500 dark:bg-[#19E58C] shadow-[0_0_8px_rgba(25,229,140,0.85)]"
              : "bg-rose-500 dark:bg-[#FF3B5C] shadow-[0_0_8px_rgba(255,59,92,0.85)]"
          }`}
        />

        {/* Header: Monogram + Ticker + Name + Sector + Close */}
        <div className="flex items-start justify-between gap-2 pb-2.5 border-b border-slate-200 dark:border-white/10">
          <div className="flex items-center gap-2.5 min-w-0">
            <div
              className={`h-8 w-8 shrink-0 rounded-md flex items-center justify-center font-bold text-xs text-white border ${
                isBull
                  ? "bg-gradient-to-br from-emerald-600 to-emerald-950 border-emerald-400/50"
                  : "bg-gradient-to-br from-rose-600 to-rose-950 border-rose-400/50"
              }`}
            >
              {getMonogram(item.ticker)}
            </div>
            <div className="min-w-0">
              <div className="flex items-center gap-1.5">
                <span className="text-lg font-extrabold tracking-tight text-slate-950 dark:text-white leading-none">
                  {item.ticker}
                </span>
                <span
                  className={`rounded px-1.5 py-0.5 text-[9px] font-bold uppercase ${
                    isBull
                      ? "bg-emerald-500/20 text-emerald-700 dark:text-[#7CFFC4]"
                      : "bg-rose-500/20 text-rose-700 dark:text-[#FF9AA8]"
                  }`}
                >
                  {isBull ? "BULLISH" : "BEARISH"}
                </span>
              </div>
              <div className="text-[10px] text-slate-500 dark:text-slate-400 truncate mt-0.5">
                {item.name} ·{" "}
                <button
                  type="button"
                  onClick={() => {
                    onFilterSector?.(item.sector);
                    onClose();
                  }}
                  className="font-semibold uppercase hover:underline text-slate-700 dark:text-slate-300"
                >
                  {item.sector}
                </button>
              </div>
            </div>
          </div>

          <button
            type="button"
            onClick={onClose}
            className="rounded-md p-1 text-slate-400 hover:text-slate-900 dark:hover:text-white hover:bg-slate-200/60 dark:hover:bg-white/10"
            aria-label="Close inspector"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Price Row */}
        <div className="flex items-baseline justify-between gap-2 pt-2.5 pb-2">
          <span className="text-base font-mono font-bold tabular-nums text-slate-950 dark:text-white">
            ₹{formatInr(item.price)}
          </span>
          <div className="flex items-baseline gap-2 font-mono text-xs font-bold tabular-nums">
            <span className={isBull ? "text-emerald-700 dark:text-[#7CFFC4]" : "text-rose-700 dark:text-[#FF9AA8]"}>
              {item.chg_pct >= 0 ? "+" : ""}
              {item.chg_pct.toFixed(2)}%
            </span>
            <span className={isBull ? "text-emerald-700 dark:text-[#7CFFC4]" : "text-rose-700 dark:text-[#FF9AA8]"}>
              {absChg >= 0 ? "+" : ""}
              {formatInr(absChg)}
            </span>
          </div>
        </div>

        {/* Canonical 4-Gate Desk Call */}
        {deskVerdict && (
          <div className="mb-2 rounded-md border border-primary/30 bg-primary/5 px-2.5 py-1.5 flex items-center justify-between gap-2 text-[10px]">
            <div className="min-w-0 flex items-center gap-1.5">
              <DecisionVerdictBadge
                action={deskVerdict.action}
                label={`Desk: ${deskVerdict.action_label}`}
                conviction={deskVerdict.conviction_pct}
              />
              <span className="font-mono text-slate-600 dark:text-slate-300 truncate">
                {deskVerdict.gates_passed}/4 · {deskVerdict.summary}
              </span>
            </div>
            <Link
              href={`/predictor?symbol=${encodeURIComponent(item.ticker)}`}
              className="shrink-0 font-mono font-semibold text-primary hover:underline"
            >
              Proof →
            </Link>
          </div>
        )}

        {/* 2-Column Telemetry Grid matching Screenshot Inspector */}
        <div className="grid grid-cols-2 gap-x-3 gap-y-1.5 border-y border-slate-200 dark:border-white/10 py-2 text-[11px] font-mono tabular-nums">
          <div className="flex items-center justify-between gap-1">
            <span className="font-sans text-[9px] font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
              RANK
            </span>
            <span className="font-semibold text-slate-900 dark:text-slate-100">
              {rank ? `#${rank}${totalSide ? `/${totalSide}` : ""}` : `Q${ob?.quality ?? 0}`}
            </span>
          </div>

          <div className="flex items-center justify-between gap-1">
            <span className="font-sans text-[9px] font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
              SCORE
            </span>
            <span className="inline-flex items-center gap-1.5 font-semibold text-slate-900 dark:text-slate-100">
              <span>{Math.round(item.setup_score)}</span>
              <span className="inline-flex gap-[2px]">
                {Array.from({ length: totalChecks }, (_, i) => (
                  <span
                    key={i}
                    className={`h-1.5 w-1.5 rounded-full ${
                      i < agree
                        ? isBull
                          ? "bg-emerald-500 dark:bg-[#19E58C]"
                          : "bg-rose-500 dark:bg-[#FF3B5C]"
                        : "bg-slate-300 dark:bg-white/20"
                    }`}
                  />
                ))}
              </span>
            </span>
          </div>

          <div className="flex items-center justify-between gap-1">
            <span className="font-sans text-[9px] font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
              FLOW
            </span>
            <span className="truncate text-[10px] font-semibold text-slate-800 dark:text-slate-200">
              {buildup}
            </span>
          </div>

          <div className="flex items-center justify-between gap-1">
            <span className="font-sans text-[9px] font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
              BUY / BOOK
            </span>
            <span className="text-[10px] font-semibold text-slate-800 dark:text-slate-200">
              {fc?.buy_pct != null ? `${fc.buy_pct.toFixed(0)}%` : "—"}
              {fc?.book_imbalance_pct != null
                ? ` · ${fc.book_imbalance_pct >= 0 ? "+" : ""}${fc.book_imbalance_pct.toFixed(0)}%`
                : ""}
            </span>
          </div>

          <div className="flex items-center justify-between gap-1">
            <span className="font-sans text-[9px] font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
              VWAP
            </span>
            <span className="text-blue-600 dark:text-[#6FA3FF] font-semibold">
              {fc?.vwap ? formatInr(fc.vwap) : "—"}
            </span>
          </div>

          <div className="flex items-center justify-between gap-1">
            <span className="font-sans text-[9px] font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
              OB ZONE
            </span>
            <span className="font-semibold text-slate-900 dark:text-slate-100">
              {ob ? `${formatInr(ob.bot)}–${formatInr(ob.top)}` : "—"}
            </span>
          </div>

          <div className="flex items-center justify-between gap-1">
            <span className="font-sans text-[9px] font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
              Z / S1
            </span>
            <span className="font-semibold">
              <span className="text-slate-900 dark:text-white">{formatInr(item.price)}</span>
              <span className="text-slate-400 mx-0.5">·</span>
              <span className="text-amber-600 dark:text-[#FFB020]">{formatInr(s1)}</span>
            </span>
          </div>

          <div className="flex items-center justify-between gap-1">
            <span className="font-sans text-[9px] font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
              R1 / R2
            </span>
            <span className={isBull ? "text-emerald-700 dark:text-[#7CFFC4]" : "text-rose-700 dark:text-[#FF9AA8]"}>
              {formatInr(r1)} · {formatInr(r2)}
            </span>
          </div>

          <div className="flex items-center justify-between gap-1">
            <span className="font-sans text-[9px] font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
              R:R
            </span>
            <span className="font-bold text-slate-950 dark:text-white">1:{rr.toFixed(1)}</span>
          </div>

          <div className="flex items-center justify-between gap-1">
            <span className="font-sans text-[9px] font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
              SOURCE
            </span>
            <span className="uppercase text-[10px] font-semibold text-slate-700 dark:text-slate-300">
              {item.flow_source}
            </span>
          </div>
        </div>

        {/* Toggle Tabs: Mini Candlestick Chart vs 70% Value-Area Ladder */}
        <div className="mt-2.5 flex items-center justify-between gap-2 mb-1.5">
          <div className="inline-flex rounded-md border border-slate-200 dark:border-white/10 bg-slate-100 dark:bg-white/[0.04] p-0.5">
            <button
              type="button"
              onClick={() => setViewTab("chart")}
              className={`px-2 py-0.5 rounded text-[10px] font-semibold flex items-center gap-1 ${
                viewTab === "chart"
                  ? "bg-white dark:bg-[#151D2B] text-slate-950 dark:text-white shadow-xs"
                  : "text-slate-500 dark:text-slate-400"
              }`}
            >
              <CandlestickChart className="h-3 w-3" /> OB Price Chart
            </button>
            <button
              type="button"
              onClick={() => setViewTab("ladder")}
              className={`px-2 py-0.5 rounded text-[10px] font-semibold flex items-center gap-1 ${
                viewTab === "ladder"
                  ? "bg-white dark:bg-[#151D2B] text-slate-950 dark:text-white shadow-xs"
                  : "text-slate-500 dark:text-slate-400"
              }`}
            >
              <Layers className="h-3 w-3" /> VAP Ladder (70% VA)
            </button>
          </div>
          {ob && (
            <span className="text-[10px] font-mono text-slate-500 dark:text-slate-400">
              {ob.status} · Q{ob.quality}
            </span>
          )}
        </div>

        {viewTab === "chart" ? (
          <MiniOBCandleChart item={item} height={156} showTimeAxis={true} showLegend={false} />
        ) : (
          <VolumeLadderTile
            ladder={item.ladder}
            ob={ob}
            side={item.aligned_side}
            ltp={item.price}
            vwap={fc?.vwap}
            compact={false}
          />
        )}

        {/* 5-Check Flow Breakdown Pills */}
        {fc?.checks && fc.checks.length > 0 && (
          <div className="mt-2 flex flex-wrap gap-1">
            {fc.checks.map((c) => (
              <span
                key={c.key}
                className={`rounded px-1.5 py-0.5 text-[9px] font-mono font-semibold border ${
                  c.dir > 0
                    ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-[#7CFFC4]"
                    : c.dir < 0
                      ? "border-rose-500/40 bg-rose-500/10 text-rose-700 dark:text-[#FF9AA8]"
                      : "border-slate-300 dark:border-white/10 text-slate-500 dark:text-slate-400"
                }`}
              >
                {c.label}: {c.dir > 0 ? "BULL" : c.dir < 0 ? "BEAR" : "FLAT"}
              </span>
            ))}
          </div>
        )}

        {/* Smart Money Concepts: BOS/CHoCH, Liquidity Sweep, Unfilled FVG */}
        {item.smc_structure &&
          (item.smc_structure.latest_bos_choch ||
            item.smc_structure.liquidity_sweep ||
            item.smc_structure.bull_fvg ||
            item.smc_structure.bear_fvg) && (
            <div className="mt-1.5 flex flex-wrap gap-1">
              {item.smc_structure.latest_bos_choch && (
                <span
                  className={`rounded px-1.5 py-0.5 text-[9px] font-mono font-semibold border ${
                    item.smc_structure.latest_bos_choch.startsWith("BULL")
                      ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-[#7CFFC4]"
                      : "border-rose-500/40 bg-rose-500/10 text-rose-700 dark:text-[#FF9AA8]"
                  }`}
                >
                  {item.smc_structure.latest_bos_choch}
                  {item.smc_structure.structure_level ? ` ₹${formatInr(item.smc_structure.structure_level)}` : ""}
                </span>
              )}
              {item.smc_structure.liquidity_sweep && (
                <span className="rounded px-1.5 py-0.5 text-[9px] font-mono font-semibold border border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300">
                  {item.smc_structure.liquidity_sweep.type} ₹{formatInr(item.smc_structure.liquidity_sweep.level)}
                </span>
              )}
              {item.smc_structure.bull_fvg && (
                <span className="rounded px-1.5 py-0.5 text-[9px] font-mono border border-sky-500/40 bg-sky-500/10 text-sky-700 dark:text-sky-300">
                  Bull FVG ₹{formatInr(item.smc_structure.bull_fvg.bot)}–{formatInr(item.smc_structure.bull_fvg.top)}
                </span>
              )}
              {item.smc_structure.bear_fvg && (
                <span className="rounded px-1.5 py-0.5 text-[9px] font-mono border border-purple-500/40 bg-purple-500/10 text-purple-700 dark:text-purple-300">
                  Bear FVG ₹{formatInr(item.smc_structure.bear_fvg.bot)}–{formatInr(item.smc_structure.bear_fvg.top)}
                </span>
              )}
            </div>
          )}

        {/* Action Buttons */}
        <div className="mt-3 flex flex-wrap items-center justify-end gap-2">
          {onSizeTrade && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="h-8 text-xs gap-1.5"
              onClick={() => onSizeTrade(item)}
            >
              <Calculator className="h-3.5 w-3.5" /> Size Trade
            </Button>
          )}
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="h-8 text-xs gap-1.5"
            onClick={() => {
              onOpenFullChart(item);
              onClose();
            }}
          >
            <CandlestickChart className="h-3.5 w-3.5" /> Full Chart
          </Button>
          <Button
            type="button"
            size="sm"
            disabled={paperBusy}
            className="h-8 text-xs gap-1.5"
            onClick={() => onOpenPaperTrade(item)}
          >
            <Target className="h-3.5 w-3.5" />
            {paperBusy ? "Opening…" : "Paper Trade (OB SL)"}
          </Button>
        </div>
      </div>
    </div>
  );
}
