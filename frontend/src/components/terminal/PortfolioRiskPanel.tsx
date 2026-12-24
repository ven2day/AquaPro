"use client";

import Link from "next/link";
import type { TerminalConcentration, TerminalPositionsPayload } from "./types";
import { Badge } from "@/components/ui/badge";
import { ExternalLink } from "lucide-react";

const SECTOR_BAR_COLORS: Record<string, string> = {
  "FMCG & Textiles": "bg-emerald-500",
  "Insurance & Markets": "bg-sky-500",
  Healthcare: "bg-pink-400",
  Pharma: "bg-pink-500",
  FMCG: "bg-teal-500",
  "Infra, Oil & Power": "bg-amber-500",
  Energy: "bg-amber-400",
  "NBFC & Housing": "bg-violet-500",
  Finance: "bg-violet-400",
  "Hotels & Realty": "bg-yellow-500",
  IT: "bg-cyan-500",
  Banking: "bg-indigo-500",
  Banks: "bg-indigo-500",
  Auto: "bg-orange-500",
  "Metals & Cement": "bg-zinc-400",
  Other: "bg-slate-500",
};

function fmtK(v: number): string {
  const abs = Math.abs(v);
  if (abs >= 100000) return `${v < 0 ? "−" : ""}₹${(abs / 100000).toFixed(2)}L`;
  return `${v < 0 ? "−" : ""}₹${(abs / 1000).toFixed(1)}k`;
}

export function PortfolioRiskPanel({
  positions,
  concentration,
  loading,
  onSelectTicker,
}: {
  positions: TerminalPositionsPayload | null;
  concentration: TerminalConcentration | null;
  loading: boolean;
  onSelectTicker: (ticker: string) => void;
}) {
  const sectors = Object.entries(concentration?.by_sector || {})
    .map(([name, s]) => ({ name, ...s }))
    .sort((a, b) => b.percent - a.percent);
  const totalAlloc = Math.max(1, sectors.reduce((acc, s) => acc + Math.max(0, s.percent || 0), 0));
  const rows = positions?.positions || [];
  const sum = positions?.summary;

  return (
    <div className="rounded-lg border border-border/80 bg-card/95 flex flex-col h-[328px] overflow-hidden">
      <div className="flex items-center justify-between gap-2 px-3 py-2 border-b border-border/70 bg-muted/25">
        <div className="flex items-center gap-2 min-w-0">
          <span className="text-xs font-semibold tracking-tight truncate">Real Portfolio &amp; Risk</span>
          {concentration && (
            <Badge
              variant="outline"
              className={`shrink-0 text-[9px] font-mono px-1.5 py-0 ${
                concentration.risk_level === "HIGH"
                  ? "border-rose-500/45 text-rose-500 bg-rose-500/10"
                  : concentration.risk_level === "MEDIUM"
                    ? "border-amber-500/45 text-amber-500 bg-amber-500/10"
                    : "border-emerald-500/45 text-emerald-500 bg-emerald-500/10"
              }`}
            >
              {concentration.risk_level} · {concentration.total_positions} pos
            </Badge>
          )}
        </div>
        <Link
          href="/equity-portfolio-analysis"
          className="text-muted-foreground hover:text-foreground p-0.5"
          title="Open Brokers & Auto-Sell"
        >
          <ExternalLink className="h-3.5 w-3.5" />
        </Link>
      </div>

      {loading && !positions ? (
        <div className="p-3 space-y-2">
          <div className="h-3 rounded bg-muted/40 animate-pulse" />
          <div className="h-12 rounded bg-muted/30 animate-pulse" />
          {Array.from({ length: 5 }).map((_, i) => (
            <div key={i} className="h-7 rounded bg-muted/30 animate-pulse" />
          ))}
        </div>
      ) : (
        <>
          {/* Sector Exposure Bar */}
          {sectors.length > 0 && (
            <div className="px-3 py-2 border-b border-border/60 space-y-1.5">
              <div className="flex h-2 rounded-full overflow-hidden bg-muted/40">
                {sectors.map((s) => (
                  <div
                    key={s.name}
                    className={SECTOR_BAR_COLORS[s.name] || "bg-slate-500"}
                    style={{ width: `${Math.max(0, ((s.percent || 0) / totalAlloc) * 100)}%` }}
                    title={`${s.name}: ${s.percent}% (${s.count} pos)`}
                  />
                ))}
              </div>
              <div className="flex flex-wrap gap-x-2.5 gap-y-0.5 text-[10px] font-mono tabular-nums text-muted-foreground">
                {sectors.slice(0, 4).map((s) => {
                  const over = concentration?.concentrated_sectors?.includes(s.name);
                  return (
                    <span key={s.name} className="inline-flex items-center gap-1">
                      <span className={`h-1.5 w-1.5 rounded-full ${SECTOR_BAR_COLORS[s.name] || "bg-slate-500"}`} />
                      <span className={over ? "text-rose-400 font-semibold" : ""}>
                        {s.name.split(" ")[0]} {s.percent.toFixed(0)}%
                      </span>
                    </span>
                  );
                })}
                {sum && (
                  <span className="ml-auto text-foreground font-semibold">
                    {fmtK(sum.total_current)}
                  </span>
                )}
              </div>
            </div>
          )}

          {/* Holdings Table */}
          <div className="flex-1 overflow-auto custom-scrollbar">
            <div className="min-w-[360px]">
            <div className="grid grid-cols-12 px-3 py-1 border-b border-border/60 bg-card text-[10px] font-mono uppercase tracking-wider text-muted-foreground sticky top-0 z-10">
              <div className="col-span-4">Symbol / Brk</div>
              <div className="col-span-2 text-right">Qty</div>
              <div className="col-span-2 text-right">Val</div>
              <div className="col-span-2 text-right">P&amp;L%</div>
              <div className="col-span-2 text-right">Alloc</div>
            </div>
            {rows.length === 0 ? (
              <div className="py-10 text-center text-xs text-muted-foreground font-mono">
                No synced broker positions.
              </div>
            ) : (
              <div className="divide-y divide-border/40">
                {rows.map((pos) => (
                  <button
                    key={`${pos.tradingsymbol}-${pos.exchange}-${pos.source}`}
                    type="button"
                    onClick={() => onSelectTicker(pos.tradingsymbol)}
                    className="w-full grid grid-cols-12 items-center px-3 py-1.5 text-left text-[11px] font-mono tabular-nums hover:bg-muted/35 transition-colors"
                  >
                    <div className="col-span-4 flex items-center gap-1.5 min-w-0">
                      <span className="font-bold text-foreground truncate">{pos.tradingsymbol}</span>
                      <span className="text-[9px] uppercase text-muted-foreground shrink-0">
                        {pos.source === "dhan" ? "DH" : pos.source === "kite" ? "KT" : "MN"}
                      </span>
                    </div>
                    <div className="col-span-2 text-right text-muted-foreground">{Number.isFinite(pos.quantity) ? Math.round(pos.quantity) : "—"}</div>
                    <div className="col-span-2 text-right">{Number.isFinite(pos.current_value) ? fmtK(pos.current_value) : "—"}</div>
                    <div className={`col-span-2 text-right font-semibold ${(pos.pnl_pct ?? 0) >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
                      {pos.pnl_pct != null && Number.isFinite(pos.pnl_pct)
                        ? `${pos.pnl_pct >= 0 ? "+" : ""}${pos.pnl_pct.toFixed(1)}%`
                        : "—"}
                    </div>
                    <div className="col-span-2 text-right text-muted-foreground">
                      {pos.allocation_pct != null && Number.isFinite(pos.allocation_pct) ? `${pos.allocation_pct.toFixed(1)}%` : "—"}
                    </div>
                  </button>
                ))}
              </div>
            )}
            </div>
          </div>
        </>
      )}
    </div>
  );
}
