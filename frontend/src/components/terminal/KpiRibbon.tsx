"use client";

import { useState } from "react";
import Link from "next/link";
import type {
  MarketStatus,
  TerminalConcentration,
  TerminalFiiDii,
  TerminalPaperStats,
  TerminalPositionsPayload,
  TerminalRecommendations,
  TerminalRegime,
  TerminalVerdict,
} from "./types";
import { Badge } from "@/components/ui/badge";
import { CheckCircle2, ChevronDown, ChevronUp, XCircle } from "lucide-react";

function fmtCr(val: number | null | undefined): string {
  if (val == null || !Number.isFinite(val)) return "—";
  const sign = val >= 0 ? "+" : "−";
  return `${sign}₹${Math.abs(Math.round(val)).toLocaleString("en-IN")}`;
}

function fmtLakh(val: number | null | undefined): string {
  if (val == null || !Number.isFinite(val)) return "—";
  const abs = Math.abs(val);
  if (abs >= 100000) return `${val < 0 ? "−" : ""}₹${(abs / 100000).toFixed(2)}L`;
  if (abs >= 1000) return `${val < 0 ? "−" : ""}₹${(abs / 1000).toFixed(1)}k`;
  return `${val < 0 ? "−" : ""}₹${abs.toFixed(0)}`;
}

export function KpiRibbon({
  marketStatus,
  verdict,
  regime,
  fiiDii,
  recs,
  positions,
  concentration,
  paperStats,
}: {
  marketStatus: MarketStatus | null;
  verdict: TerminalVerdict | null;
  regime: TerminalRegime | null;
  fiiDii: TerminalFiiDii | null;
  recs: TerminalRecommendations | null;
  positions: TerminalPositionsPayload | null;
  concentration: TerminalConcentration | null;
  paperStats: TerminalPaperStats | null;
}) {
  const [showExplain, setShowExplain] = useState(false);

  const bullCount = (recs?.strong_buys?.length ?? 0) + (recs?.buys?.length ?? 0);
  const bearCount = (recs?.strong_sells?.length ?? 0) + (recs?.sells?.length ?? 0);
  const totalSig = bullCount + bearCount;
  const bullPct = totalSig > 0 ? (bullCount / totalSig) * 100 : 50;

  const fiiNet = fiiDii?.today_fii_net ?? null;
  const diiNet = fiiDii?.today_dii_net ?? null;
  const instTotal = fiiNet != null && diiNet != null ? fiiNet + diiNet : null;

  const vColor =
    verdict?.verdict === "GREEN"
      ? "text-emerald-500 border-l-emerald-500"
      : verdict?.verdict === "RED"
        ? "text-rose-500 border-l-rose-500"
        : "text-amber-500 border-l-amber-500";

  const pSum = positions?.summary;
  const topSec = concentration?.top_sector;
  const paperLive = paperStats?.live_summary;

  return (
    <div className="space-y-1.5">
      <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-px bg-border/80 rounded-lg overflow-hidden border border-border/80">
        {/* 1. Desk Verdict */}
        <button
          type="button"
          onClick={() => setShowExplain((v) => !v)}
          className={`bg-card/95 hover:bg-muted/40 transition-colors text-left px-3 py-2 border-l-2 ${verdict ? vColor : "border-l-muted-foreground/40"}`}
          title="Click to toggle verdict drivers"
        >
          <div className="flex items-center justify-between">
            <span className="text-[10px] font-mono uppercase tracking-wider text-muted-foreground">
              Desk Verdict
            </span>
            {showExplain ? (
              <ChevronUp className="h-3 w-3 text-muted-foreground" />
            ) : (
              <ChevronDown className="h-3 w-3 text-muted-foreground" />
            )}
          </div>
          {verdict ? (
            <>
              <div className="flex items-baseline gap-1.5 mt-0.5 font-mono tabular-nums">
                <span className={`text-sm font-bold tracking-tight ${verdict.verdict === "GREEN" ? "text-emerald-500" : verdict.verdict === "RED" ? "text-rose-500" : "text-amber-500"}`}>
                  {verdict.label}
                </span>
                <span className="text-[10px] text-muted-foreground">
                  {Math.round(verdict.recommended_position_size_pct * 100)}% size
                </span>
              </div>
              <div className="text-[10px] text-muted-foreground truncate mt-0.5 font-mono">
                Max {verdict.max_trades_today} · {verdict.min_conviction_required}+ conv
              </div>
            </>
          ) : (
            <div className="h-9 mt-1 rounded bg-muted/40 animate-pulse" />
          )}
        </button>

        {/* 2. Market Regime */}
        <div className="bg-card/95 px-3 py-2">
          <div className="flex items-center justify-between">
            <span className="text-[10px] font-mono uppercase tracking-wider text-muted-foreground">
              Market Regime
            </span>
            {regime?.annualized_vol_pct != null && (
              <span className="text-[10px] font-mono text-muted-foreground tabular-nums">
                IV {regime.annualized_vol_pct.toFixed(1)}%
              </span>
            )}
          </div>
          {regime ? (
            <>
              <div className="flex items-baseline gap-1.5 mt-0.5 font-mono tabular-nums">
                <span
                  className={`text-sm font-bold ${
                    regime.regime === "BULL"
                      ? "text-emerald-500"
                      : regime.regime === "BEAR"
                        ? "text-rose-500"
                        : regime.regime === "HIGH_VOL"
                          ? "text-purple-400"
                          : "text-amber-400"
                  }`}
                >
                  {regime.regime.replace("_", " ")}
                </span>
                {marketStatus?.nifty?.change_percent != null && (
                  <span className={`text-[10px] ${marketStatus.nifty.change_percent >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
                    N50 {marketStatus.nifty.change_percent >= 0 ? "+" : ""}{marketStatus.nifty.change_percent.toFixed(2)}%
                  </span>
                )}
              </div>
              <div className="text-[10px] text-muted-foreground truncate mt-0.5 font-mono tabular-nums">
                {regime.sma_50 && regime.sma_200
                  ? `50D ${Math.round(regime.sma_50)} / 200D ${Math.round(regime.sma_200)}`
                  : regime.date || "NIFTY baseline"}
              </div>
            </>
          ) : (
            <div className="h-9 mt-1 rounded bg-muted/40 animate-pulse" />
          )}
        </div>

        {/* 3. Institutional Flow */}
        <div className="bg-card/95 px-3 py-2">
          <div className="flex items-center justify-between">
            <span className="text-[10px] font-mono uppercase tracking-wider text-muted-foreground">
              Inst. Flow (Cr)
            </span>
            {fiiDii?.data_date && (
              <span className="text-[10px] font-mono text-muted-foreground">{fiiDii.data_date.slice(5)}</span>
            )}
          </div>
          {fiiDii ? (
            fiiNet != null ? (
              <>
                <div className="flex items-baseline gap-1.5 mt-0.5 font-mono tabular-nums">
                  <span className={`text-sm font-bold ${instTotal != null && instTotal >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
                    {instTotal != null ? `${fmtCr(instTotal)}` : fiiDii.bias}
                  </span>
                  <span className="text-[10px] text-muted-foreground">net</span>
                </div>
                <div className="text-[10px] font-mono tabular-nums mt-0.5 flex flex-wrap gap-x-2 gap-y-0">
                  <span className={fiiNet >= 0 ? "text-emerald-500/90" : "text-rose-500/90"}>
                    FII {fmtCr(fiiNet)}
                  </span>
                  <span className={diiNet != null && diiNet >= 0 ? "text-emerald-500/90" : "text-rose-500/90"}>
                    DII {fmtCr(diiNet)}
                  </span>
                </div>
              </>
            ) : (
              <>
                <div className="text-sm font-bold text-muted-foreground mt-0.5 font-mono">{fiiDii.bias || "—"}</div>
                <div className="text-[10px] text-muted-foreground mt-0.5 font-mono">No flow data</div>
              </>
            )
          ) : (
            <div className="h-9 mt-1 rounded bg-muted/40 animate-pulse" />
          )}
        </div>

        {/* 4. Universe Signal Breadth */}
        <Link href="/recommendations" className="bg-card/95 hover:bg-muted/40 transition-colors px-3 py-2 block">
          <div className="flex items-center justify-between">
            <span className="text-[10px] font-mono uppercase tracking-wider text-muted-foreground">
              Signal Breadth
            </span>
            <span className="text-[10px] font-mono text-muted-foreground tabular-nums">
              {recs?.data_freshness?.analyzed_ok ?? 0}/{recs?.data_freshness?.total_symbols ?? 0}
            </span>
          </div>
          {recs ? (
            <>
              <div className="flex items-baseline justify-between mt-0.5 font-mono tabular-nums text-sm font-bold">
                <span className="text-emerald-500">{bullCount} B</span>
                <span className="text-rose-500">{bearCount} S</span>
              </div>
              <div className="h-1.5 w-full rounded-full bg-rose-500/40 overflow-hidden mt-1.5">
                <div className="h-full bg-emerald-500 transition-all" style={{ width: `${bullPct}%` }} />
              </div>
            </>
          ) : (
            <div className="h-9 mt-1 rounded bg-muted/40 animate-pulse" />
          )}
        </Link>

        {/* 5. Real Portfolio Exposure */}
        <Link href="/equity-portfolio-analysis" className="bg-card/95 hover:bg-muted/40 transition-colors px-3 py-2 block">
          <div className="flex items-center justify-between">
            <span className="text-[10px] font-mono uppercase tracking-wider text-muted-foreground">
              Portfolio ({pSum?.total_positions ?? 0})
            </span>
            {pSum && pSum.total_pnl_pct != null && Number.isFinite(pSum.total_pnl_pct) && (
              <span className={`text-[10px] font-mono font-semibold tabular-nums ${pSum.total_pnl_pct >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
                {pSum.total_pnl_pct >= 0 ? "+" : ""}{pSum.total_pnl_pct.toFixed(1)}%
              </span>
            )}
          </div>
          {positions ? (
            pSum ? (
              <>
                <div className="flex flex-wrap items-baseline gap-x-1.5 mt-0.5 font-mono tabular-nums">
                  <span className="text-sm font-bold text-foreground">{fmtLakh(pSum.total_current)}</span>
                  <span className={`text-[10px] ${pSum.total_pnl >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
                    {fmtLakh(pSum.total_pnl)}
                  </span>
                </div>
                <div className="text-[10px] text-muted-foreground truncate mt-0.5 font-mono">
                  {topSec ? `Top: ${topSec.name} ${topSec.percent}%` : `${concentration?.risk_level || "LOW"} risk`}
                </div>
              </>
            ) : (
              <div className="text-xs font-mono text-muted-foreground mt-1.5">No positions</div>
            )
          ) : (
            <div className="h-9 mt-1 rounded bg-muted/40 animate-pulse" />
          )}
        </Link>

        {/* 6. Paper Execution Lab */}
        <Link href="/simulation" className="bg-card/95 hover:bg-muted/40 transition-colors px-3 py-2 block">
          <div className="flex items-center justify-between">
            <span className="text-[10px] font-mono uppercase tracking-wider text-muted-foreground">
              Paper Desk
            </span>
            <span className="text-[10px] font-mono text-muted-foreground tabular-nums">
              {paperStats?.active ?? 0} open
            </span>
          </div>
          {paperStats ? (
            <>
              <div className="flex items-baseline gap-1.5 mt-0.5 font-mono tabular-nums">
                <span className="text-sm font-bold text-foreground">
                  {paperStats.total_trades} trades
                </span>
                <span className="text-[10px] text-muted-foreground">
                  {paperLive?.closed_count ?? 0} closed
                </span>
              </div>
              <div className="text-[10px] font-mono truncate mt-0.5 text-muted-foreground tabular-nums">
                {paperLive?.closed_count
                  ? `Realized ${fmtLakh(paperLive.realized_pnl_inr)} · ${paperLive.closed_win_rate}% win`
                  : "Mark-to-market desk →"}
              </div>
            </>
          ) : (
            <div className="h-9 mt-1 rounded bg-muted/40 animate-pulse" />
          )}
        </Link>
      </div>

      {/* Expandable Verdict Drivers Drawer */}
      {showExplain && verdict && (
        <div className="rounded-lg border border-border/80 bg-card/95 px-3 py-2 text-xs flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="outline" className="font-mono text-[10px]">
              {verdict.action}
            </Badge>
            {(verdict.favorable_flags || []).map((f, i) => (
              <span key={`fav-${i}`} className="inline-flex items-center gap-1 text-[11px] text-emerald-500">
                <CheckCircle2 className="h-3 w-3 shrink-0" /> {f}
              </span>
            ))}
            {(verdict.caution_flags || []).map((f, i) => (
              <span key={`c-${i}`} className="inline-flex items-center gap-1 text-[11px] text-rose-500">
                <XCircle className="h-3 w-3 shrink-0" /> {f}
              </span>
            ))}
          </div>
          {fiiDii?.fii_5d_net != null && fiiDii?.dii_5d_net != null && (
            <span className="text-[10px] font-mono text-muted-foreground tabular-nums">
              5D FII {fmtCr(fiiDii.fii_5d_net)} · DII {fmtCr(fiiDii.dii_5d_net)}
            </span>
          )}
        </div>
      )}
    </div>
  );
}
