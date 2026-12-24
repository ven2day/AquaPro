"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import type { TerminalSectorRadar, TerminalSectorRow } from "./types";
import { Badge } from "@/components/ui/badge";
import { ExternalLink } from "lucide-react";

const QUAD_COLOR: Record<TerminalSectorRow["quadrant"], string> = {
  LEADING: "text-emerald-500 border-emerald-500/35 bg-emerald-500/10",
  IMPROVING: "text-sky-400 border-sky-500/35 bg-sky-500/10",
  WEAKENING: "text-amber-400 border-amber-500/35 bg-amber-500/10",
  LAGGING: "text-rose-500 border-rose-500/35 bg-rose-500/10",
};

const QUAD_DOT: Record<TerminalSectorRow["quadrant"], string> = {
  LEADING: "#10b981",
  IMPROVING: "#38bdf8",
  WEAKENING: "#f59e0b",
  LAGGING: "#f43f5e",
};

export function SectorMatrixPanel({
  radar,
  loading,
  onSelectTicker,
}: {
  radar: TerminalSectorRadar | null;
  loading: boolean;
  onSelectTicker: (ticker: string) => void;
}) {
  const [view, setView] = useState<"table" | "rrg">("table");
  const [sortBy, setSortBy] = useState<"score" | "ret5" | "ret20" | "adv">("score");
  const [sortDesc, setSortDesc] = useState(true);

  const toggleSort = (k: typeof sortBy) => {
    if (sortBy === k) setSortDesc((v) => !v);
    else {
      setSortBy(k);
      setSortDesc(true);
    }
  };

  const rows = useMemo(() => {
    const list = [...(radar?.sectors || [])];
    return list.sort((a, b) => {
      let d = 0;
      if (sortBy === "ret5") d = (a.ret_5d_pct ?? 0) - (b.ret_5d_pct ?? 0);
      else if (sortBy === "ret20") d = (a.ret_20d_pct ?? 0) - (b.ret_20d_pct ?? 0);
      else if (sortBy === "adv") d = (a.adv_pct ?? 0) - (b.adv_pct ?? 0);
      else d = (a.potential_score ?? 0) - (b.potential_score ?? 0);
      return sortDesc ? -d : d;
    });
  }, [radar, sortBy, sortDesc]);

  // SVG RRG bounds centered on (100, 100)
  const rrgPlot = useMemo(() => {
    if (!rows.length) return null;
    const maxDx = Math.max(4, ...rows.map((r) => Math.abs(r.rs_ratio - 100))) * 1.15;
    const maxDy = Math.max(3, ...rows.map((r) => Math.abs(r.rs_momentum - 100))) * 1.2;
    const W = 460;
    const H = 260;
    const toX = (rs: number) => W / 2 + ((rs - 100) / maxDx) * (W / 2 - 22);
    const toY = (mom: number) => H / 2 - ((mom - 100) / maxDy) * (H / 2 - 20);
    return { W, H, toX, toY };
  }, [rows]);

  return (
    <div className="rounded-lg border border-border/80 bg-card/95 flex flex-col h-[328px] overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 border-b border-border/70 bg-muted/25">
        <div className="flex items-center gap-2 min-w-0">
          <span className="text-xs font-semibold tracking-tight">RRG Sector Rotation Matrix</span>
          <span className="text-[10px] font-mono text-muted-foreground hidden sm:inline">
            vs NIFTY 50 ({radar?.sectors_count ?? 0})
          </span>
        </div>
        <div className="flex items-center gap-1.5 font-mono text-[10px]">
          {view === "table" && (
            <div className="flex items-center gap-0.5 border border-border/70 rounded p-0.5 bg-background/50">
              {(
                [
                  ["score", "SCR"],
                  ["ret5", "5D"],
                  ["ret20", "20D"],
                  ["adv", "ADV"],
                ] as const
              ).map(([k, lbl]) => (
                <button
                  key={k}
                  type="button"
                  onClick={() => toggleSort(k)}
                  className={`px-1.5 py-0.5 rounded ${
                    sortBy === k ? "bg-muted text-foreground font-bold" : "text-muted-foreground hover:text-foreground"
                  }`}
                >
                  {lbl}{sortBy === k ? (sortDesc ? "↓" : "↑") : ""}
                </button>
              ))}
            </div>
          )}
          <div className="flex items-center gap-0.5 border border-border/70 rounded p-0.5 bg-background/50">
            <button
              type="button"
              onClick={() => setView("table")}
              className={`px-1.5 py-0.5 rounded ${view === "table" ? "bg-primary/20 text-primary font-bold" : "text-muted-foreground"}`}
            >
              Table
            </button>
            <button
              type="button"
              onClick={() => setView("rrg")}
              className={`px-1.5 py-0.5 rounded ${view === "rrg" ? "bg-primary/20 text-primary font-bold" : "text-muted-foreground"}`}
            >
              RRG
            </button>
          </div>
          <Link href="/sectors" className="text-muted-foreground hover:text-foreground p-0.5" title="Open full Sector Radar">
            <ExternalLink className="h-3.5 w-3.5" />
          </Link>
        </div>
      </div>

      {loading && rows.length === 0 ? (
        <div className="p-3 space-y-1.5">
          {Array.from({ length: 7 }).map((_, i) => (
            <div key={i} className="h-7 rounded bg-muted/30 animate-pulse" />
          ))}
        </div>
      ) : rows.length === 0 ? (
        <div className="flex-1 flex items-center justify-center text-xs font-mono text-muted-foreground">
          No sector rotation data available.
        </div>
      ) : view === "rrg" && rrgPlot ? (
        <div className="flex-1 p-2 flex items-center justify-center">
          <svg viewBox={`0 0 ${rrgPlot.W} ${rrgPlot.H}`} className="w-full h-full max-h-[268px]">
            {/* Quadrant tints */}
            <rect x={rrgPlot.W / 2} y={0} width={rrgPlot.W / 2} height={rrgPlot.H / 2} fill="rgba(16,185,129,0.06)" />
            <rect x={0} y={0} width={rrgPlot.W / 2} height={rrgPlot.H / 2} fill="rgba(56,189,248,0.06)" />
            <rect x={rrgPlot.W / 2} y={rrgPlot.H / 2} width={rrgPlot.W / 2} height={rrgPlot.H / 2} fill="rgba(245,158,11,0.06)" />
            <rect x={0} y={rrgPlot.H / 2} width={rrgPlot.W / 2} height={rrgPlot.H / 2} fill="rgba(244,63,94,0.06)" />
            {/* Axes */}
            <line x1={rrgPlot.W / 2} y1={0} x2={rrgPlot.W / 2} y2={rrgPlot.H} stroke="currentColor" strokeOpacity={0.18} strokeDasharray="3 3" />
            <line x1={0} y1={rrgPlot.H / 2} x2={rrgPlot.W} y2={rrgPlot.H / 2} stroke="currentColor" strokeOpacity={0.18} strokeDasharray="3 3" />
            {/* Labels */}
            <text x={8} y={14} fontSize={9} fill="#38bdf8" fontFamily="monospace" fontWeight={700}>IMPROVING</text>
            <text x={rrgPlot.W - 56} y={14} fontSize={9} fill="#10b981" fontFamily="monospace" fontWeight={700}>LEADING</text>
            <text x={8} y={rrgPlot.H - 6} fontSize={9} fill="#f43f5e" fontFamily="monospace" fontWeight={700}>LAGGING</text>
            <text x={rrgPlot.W - 64} y={rrgPlot.H - 6} fontSize={9} fill="#f59e0b" fontFamily="monospace" fontWeight={700}>WEAKENING</text>
            {/* Dots */}
            {rows.map((s) => {
              const cx = rrgPlot.toX(s.rs_ratio);
              const cy = rrgPlot.toY(s.rs_momentum);
              const col = QUAD_DOT[s.quadrant];
              const leader = s.top_up_stocks?.[0]?.symbol;
              return (
                <g
                  key={s.slug}
                  className={leader ? "cursor-pointer" : ""}
                  onClick={() => leader && onSelectTicker(leader)}
                >
                  <circle cx={cx} cy={cy} r={4.5} fill={col} fillOpacity={0.9} />
                  <text
                    x={cx + 6}
                    y={cy + 3}
                    fontSize={9}
                    fill="currentColor"
                    fillOpacity={0.85}
                    fontFamily="monospace"
                  >
                    {s.short_name.split(" ")[0]}
                  </text>
                </g>
              );
            })}
          </svg>
        </div>
      ) : (
        <div className="flex-1 overflow-auto custom-scrollbar">
          <div className="min-w-[420px]">
          <div className="grid grid-cols-12 px-3 py-1 border-b border-border/60 bg-card text-[10px] font-mono uppercase tracking-wider text-muted-foreground sticky top-0 z-10">
            <div className="col-span-3">Sector</div>
            <div className="col-span-2">Quad</div>
            <button type="button" className="col-span-1 text-right hover:text-foreground" onClick={() => toggleSort("score")}>
              Scr{sortBy === "score" ? (sortDesc ? "↓" : "↑") : ""}
            </button>
            <button type="button" className="col-span-1 text-right hover:text-foreground" onClick={() => toggleSort("ret5")}>
              5D{sortBy === "ret5" ? (sortDesc ? "↓" : "↑") : ""}
            </button>
            <button type="button" className="col-span-2 text-right hover:text-foreground" onClick={() => toggleSort("ret20")}>
              20D{sortBy === "ret20" ? (sortDesc ? "↓" : "↑") : ""}
            </button>
            <button type="button" className="col-span-1 text-right hover:text-foreground" onClick={() => toggleSort("adv")}>
              &gt;20D
            </button>
            <div className="col-span-2 text-right">Leader</div>
          </div>
          <div className="divide-y divide-border/40">
            {rows.map((s) => {
              const leader = s.top_up_stocks?.[0]?.symbol;
              return (
                <div
                  key={s.slug}
                  className="grid grid-cols-12 items-center px-3 py-1.5 text-[11px] font-mono tabular-nums hover:bg-muted/35 transition-colors"
                >
                  <div className="col-span-3 font-medium text-foreground truncate pr-1" title={s.name}>
                    {s.short_name}
                  </div>
                  <div className="col-span-2">
                    <Badge variant="outline" className={`text-[9px] px-1 py-0 ${QUAD_COLOR[s.quadrant]}`}>
                      {(s.quadrant || "").slice(0, 4)}
                    </Badge>
                  </div>
                  <div className="col-span-1 text-right font-bold">
                    {Number.isFinite(s.potential_score) ? Math.round(s.potential_score) : "—"}
                  </div>
                  <div className={`col-span-1 text-right ${(s.ret_5d_pct ?? 0) >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
                    {Number.isFinite(s.ret_5d_pct) ? `${s.ret_5d_pct >= 0 ? "+" : ""}${s.ret_5d_pct.toFixed(1)}` : "—"}
                  </div>
                  <div className={`col-span-2 text-right ${(s.ret_20d_pct ?? 0) >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
                    {Number.isFinite(s.ret_20d_pct) ? `${s.ret_20d_pct >= 0 ? "+" : ""}${s.ret_20d_pct.toFixed(1)}%` : "—"}
                  </div>
                  <div className="col-span-1 text-right text-muted-foreground">
                    {Number.isFinite(s.pct_above_20dma) ? `${Math.round(s.pct_above_20dma)}%` : "—"}
                  </div>
                  <div className="col-span-2 text-right">
                    {leader ? (
                      <button
                        type="button"
                        onClick={() => onSelectTicker(leader)}
                        className="text-primary hover:underline font-semibold truncate max-w-full"
                      >
                        {leader}
                      </button>
                    ) : (
                      <span className="text-muted-foreground">—</span>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
          </div>
        </div>
      )}
    </div>
  );
}
