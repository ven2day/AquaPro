"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { getQuantLabOverview, getQuantPairs } from "@/lib/api";
import { useRecommendationWorkflowStore } from "@/lib/store";
import { GlobalUniverseBar } from "@/components/GlobalUniverseBar";
import { TickerSearch } from "@/components/TickerSearch";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { errorMessage } from "@/lib/utils";
import { toast } from "sonner";
import {
  Activity,
  BarChart3,
  Clock,
  GitCompare,
  Layers,
  Loader2,
  RefreshCw,
  Shield,
  TrendingUp,
} from "lucide-react";

type FactorPick = {
  symbol: string;
  sector: string;
  price: number;
  score_val?: number;
  composite_score?: number;
  mom_12_1_pct: number;
  dist_52w_pct: number;
  ann_vol_pct: number;
  beta_nifty: number;
  adv_cr: number;
  ret_5d_pct?: number;
  est_cost_pct?: number;
};

type FactorStrategy = {
  key: string;
  name: string;
  citation: string;
  rebalance: string;
  description: string;
  portfolio_size: number;
  net_cagr_pct: number;
  gross_cagr_pct: number;
  sharpe: number;
  sortino: number;
  max_dd_pct: number;
  win_days_pct: number;
  avg_turnover_pct: number;
  cost_drag_ann_pct: number;
  top_picks: FactorPick[];
};

type QuantOverview = {
  generated_at: string;
  factors: {
    universe: string;
    stocks_analyzed: number;
    start_date: string;
    end_date: string;
    years: number;
    benchmarks: {
      nifty50: { cagr_pct: number; sharpe: number; sortino: number; max_dd_pct: number };
      equal_weight: { cagr_pct: number; sharpe: number; sortino: number; max_dd_pct: number };
    };
    strategies: FactorStrategy[];
    composite_alpha_picks: FactorPick[];
    equity_curve: Array<Record<string, string | number>>;
    error?: string;
  };
  vol_targeting: {
    target_vol_pct: number;
    years: number;
    live_signal: {
      nifty_close: number;
      nifty_sma210: number;
      nifty_above_sma210: boolean;
      realized_vol_20d_pct: number;
      vol_target_equity_pct: number;
      regime_filtered_equity_pct: number;
      recommended_cash_pct: number;
    };
    modes: Array<{
      key: string;
      name: string;
      cagr_pct: number;
      sharpe: number;
      sortino: number;
      max_dd_pct: number;
      avg_exposure_pct?: number;
    }>;
    sector_risk_parity: Array<{
      sector: string;
      stocks_count: number;
      ann_vol_60d_pct: number;
      risk_parity_weight_pct: number;
    }>;
    curve: Array<{ d: string; bh: number; vt: number; gtaa: number }>;
    error?: string;
  };
  structural: {
    years: number;
    turn_of_month: {
      window_days_per_month: number;
      tom_only_cagr_pct: number;
      tom_sharpe: number;
      tom_win_months_pct: number;
      tom_avg_window_ret_pct: number;
      rest_of_month_cagr_pct: number;
      rest_sharpe: number;
      currently_in_window: boolean;
      trading_day_of_month: number;
    };
    overnight_vs_intraday: {
      nifty50_overnight: { cagr_pct: number; sharpe: number; max_dd_pct: number };
      nifty50_intraday: { cagr_pct: number; sharpe: number; max_dd_pct: number };
      nifty50_buy_hold: { cagr_pct: number; sharpe: number; max_dd_pct: number };
      note: string;
      top_liquid_stocks: Array<{
        symbol: string;
        adv_cr: number;
        overnight_cagr_pct: number;
        intraday_cagr_pct: number;
        buy_hold_cagr_pct: number;
        overnight_win_pct: number;
      }>;
    };
  };
};

type PairRow = {
  pair: string;
  sym_y: string;
  sym_x: string;
  sector?: string;
  price_y: number;
  price_x: number;
  z_score: number;
  hedge_beta: number;
  corr_1y: number;
  half_life_days: number;
  signal: string;
  net_cagr_pct: number;
  sharpe: number;
  max_dd_pct: number;
  trades_count: number;
  win_rate_pct: number;
  avg_hold_days: number;
  z_series?: Array<{ d: string; z: number }>;
};

type PairsResponse = {
  universe: string;
  pairs_evaluated: number;
  active_triggers_count: number;
  pairs: PairRow[];
  sectors: string[];
  custom_pair: PairRow | null;
};

const FACTOR_COLORS: Record<string, string> = {
  residual_mom: "#10b981",
  mom_12_1: "#22d3ee",
  high_52w: "#f59e0b",
  low_vol_bab: "#a78bfa",
  reversal_5d: "#fb7185",
  nifty50: "#94a3b8",
};

function EquityCurveSvg({
  data,
  series,
}: {
  data: Array<Record<string, string | number>>;
  series: Array<{ key: string; label: string; color: string; dashed?: boolean }>;
}) {
  if (!data || data.length < 2) return null;
  const W = 860;
  const H = 230;
  const PAD_L = 48;
  const PAD_R = 16;
  const PAD_T = 16;
  const PAD_B = 26;
  const innerW = W - PAD_L - PAD_R;
  const innerH = H - PAD_T - PAD_B;

  const vals: number[] = [];
  for (const row of data) {
    for (const s of series) {
      const v = Number(row[s.key]);
      if (Number.isFinite(v)) vals.push(v);
    }
  }
  if (!vals.length) return null;
  const minV = Math.min(...vals);
  const maxV = Math.max(...vals);
  const padY = Math.max(2, (maxV - minV) * 0.08);
  const yMin = minV - padY;
  const yMax = maxV + padY;

  const toX = (i: number) => PAD_L + (i / Math.max(1, data.length - 1)) * innerW;
  const toY = (v: number) => PAD_T + ((yMax - v) / Math.max(1e-6, yMax - yMin)) * innerH;
  const yTicks = [yMin + padY, (minV + maxV) / 2, yMax - padY];

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-3 text-[11px]">
        {series.map((s) => {
          const endVal = Number(data[data.length - 1]?.[s.key] ?? 100);
          return (
            <span key={s.key} className="inline-flex items-center gap-1.5 font-mono">
              <span
                className="inline-block w-3.5 h-0.5 rounded"
                style={{
                  backgroundColor: s.dashed ? "transparent" : s.color,
                  borderTop: s.dashed ? `2px dashed ${s.color}` : undefined,
                }}
              />
              <span className="text-muted-foreground">{s.label}:</span>
              <strong style={{ color: s.color }}>₹{endVal.toFixed(0)}</strong>
            </span>
          );
        })}
      </div>
      <div className="w-full overflow-x-auto">
        <svg viewBox={`0 0 ${W} ${H}`} className="w-full min-w-[600px] h-[220px] select-none">
          {yTicks.map((tv, idx) => (
            <g key={idx}>
              <line
                x1={PAD_L}
                y1={toY(tv)}
                x2={W - PAD_R}
                y2={toY(tv)}
                stroke="currentColor"
                strokeOpacity="0.1"
                strokeDasharray="3 3"
              />
              <text x={PAD_L - 6} y={toY(tv) + 3} textAnchor="end" fontSize="9.5" className="fill-muted-foreground font-mono">
                ₹{Math.round(tv)}
              </text>
            </g>
          ))}
          {series.map((s) => {
            let started = false;
            const path = data
              .map((row, i) => {
                const raw = row[s.key];
                if (raw == null || raw === "") return "";
                const v = Number(raw);
                if (!Number.isFinite(v)) return "";
                const cmd = started ? "L" : "M";
                started = true;
                return `${cmd}${toX(i).toFixed(1)},${toY(v).toFixed(1)}`;
              })
              .filter(Boolean)
              .join(" ");
            if (!path) return null;
            return (
              <path
                key={s.key}
                d={path}
                fill="none"
                stroke={s.color}
                strokeWidth={s.dashed ? 1.6 : 2.1}
                strokeDasharray={s.dashed ? "5 4" : undefined}
              />
            );
          })}
          <text x={PAD_L} y={H - 6} textAnchor="start" fontSize="9.5" className="fill-muted-foreground font-mono">
            {String(data[0]?.d || "")}
          </text>
          <text x={W - PAD_R} y={H - 6} textAnchor="end" fontSize="9.5" className="fill-muted-foreground font-mono">
            {String(data[data.length - 1]?.d || "")}
          </text>
        </svg>
      </div>
    </div>
  );
}

function PairZScoreSvg({ series }: { series: Array<{ d: string; z: number }> }) {
  if (!series || series.length < 5) return null;
  const W = 720;
  const H = 175;
  const PAD_L = 36;
  const PAD_R = 14;
  const PAD_T = 14;
  const PAD_B = 22;
  const innerW = W - PAD_L - PAD_R;
  const innerH = H - PAD_T - PAD_B;
  const maxAbs = Math.max(2.6, ...series.map((p) => Math.abs(p.z)));
  const toX = (i: number) => PAD_L + (i / Math.max(1, series.length - 1)) * innerW;
  const toY = (z: number) => PAD_T + ((maxAbs - z) / (2 * maxAbs)) * innerH;
  const path = series.map((p, i) => `${i === 0 ? "M" : "L"}${toX(i).toFixed(1)},${toY(p.z).toFixed(1)}`).join(" ");

  return (
    <div className="w-full overflow-x-auto">
    <svg viewBox={`0 0 ${W} ${H}`} className="w-full min-w-[520px] h-[170px] select-none">
      {[2, 0, -2].map((lvl) => (
        <g key={lvl}>
          <line
            x1={PAD_L}
            y1={toY(lvl)}
            x2={W - PAD_R}
            y2={toY(lvl)}
            stroke={lvl === 2 ? "#f43f5e" : lvl === -2 ? "#10b981" : "currentColor"}
            strokeOpacity={lvl === 0 ? 0.25 : 0.65}
            strokeDasharray={lvl === 0 ? undefined : "4 3"}
          />
          <text x={PAD_L - 5} y={toY(lvl) + 3} textAnchor="end" fontSize="9" className="fill-muted-foreground font-mono">
            {lvl > 0 ? `+${lvl}` : lvl}
          </text>
        </g>
      ))}
      <path d={path} fill="none" stroke="#22d3ee" strokeWidth="2" />
      <text x={PAD_L} y={H - 4} fontSize="9" className="fill-muted-foreground font-mono">
        {series[0].d}
      </text>
      <text x={W - PAD_R} y={H - 4} textAnchor="end" fontSize="9" className="fill-muted-foreground font-mono">
        {series[series.length - 1].d}
      </text>
    </svg>
    </div>
  );
}

export function QuantStrategiesLab() {
  const workflow = useRecommendationWorkflowStore();
  const universe = workflow.universe || "unified";

  const [tab, setTab] = useState<"factors" | "pairs" | "vol" | "calendar">("factors");
  const [targetVol, setTargetVol] = useState<number>(15);
  const [selectedStrat, setSelectedStrat] = useState<string>("composite");

  const [overview, setOverview] = useState<QuantOverview | null>(null);
  const [loadingOv, setLoadingOv] = useState<boolean>(true);
  const [ovError, setOvError] = useState<string | null>(null);

  const [pairsData, setPairsData] = useState<PairsResponse | null>(null);
  const [loadingPairs, setLoadingPairs] = useState<boolean>(false);
  const [pairsError, setPairsError] = useState<string | null>(null);
  const [sectorFilter, setSectorFilter] = useState<string>("");
  const [legY, setLegY] = useState<string>("HDFCBANK");
  const [legX, setLegX] = useState<string>("ICICIBANK");
  const [requestedCustomPair, setRequestedCustomPair] = useState<string | null>(null);

  const ovSeqRef = useRef(0);
  const pairsSeqRef = useRef(0);

  const loadOverview = useCallback(
    async (force = false) => {
      const seq = ++ovSeqRef.current;
      setLoadingOv(true);
      setOvError(null);
      try {
        const res = (await getQuantLabOverview(universe, targetVol, force)) as QuantOverview;
        if (seq !== ovSeqRef.current) return;
        setOverview(res);
      } catch (e) {
        if (seq !== ovSeqRef.current) return;
        const msg = errorMessage(e, "Failed to run Quant Factor backtests");
        setOvError(msg);
        toast.error(msg);
      } finally {
        if (seq === ovSeqRef.current) setLoadingOv(false);
      }
    },
    [universe, targetVol],
  );

  const loadPairs = useCallback(
    async (opts?: { sector?: string; symA?: string; symB?: string; force?: boolean }) => {
      const seq = ++pairsSeqRef.current;
      setLoadingPairs(true);
      setPairsError(null);
      if (opts?.symA && opts?.symB) setRequestedCustomPair(`${opts.symA}/${opts.symB}`);
      try {
        const res = (await getQuantPairs(universe, {
          sector: opts?.sector ?? (sectorFilter || undefined),
          symA: opts?.symA ?? legY,
          symB: opts?.symB ?? legX,
          forceRefresh: opts?.force,
        })) as PairsResponse;
        if (seq !== pairsSeqRef.current) return;
        setPairsData(res);
      } catch (e) {
        if (seq !== pairsSeqRef.current) return;
        const msg = errorMessage(e, "Failed to scan NSE sector pairs");
        setPairsError(msg);
        toast.error(msg);
      } finally {
        if (seq === pairsSeqRef.current) setLoadingPairs(false);
      }
    },
    [universe, sectorFilter, legY, legX],
  );

  useEffect(() => {
    void loadOverview(false);
  }, [loadOverview]);

  useEffect(() => {
    setPairsData(null);
    if (tab === "pairs") {
      void loadPairs();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [universe]);

  useEffect(() => {
    if (tab === "pairs" && !pairsData && !loadingPairs) {
      void loadPairs();
    }
  }, [tab, pairsData, loadingPairs, loadPairs]);

  const activeFactorStrategy = useMemo(() => {
    if (!overview?.factors?.strategies || selectedStrat === "composite") return null;
    return overview.factors.strategies.find((s) => s.key === selectedStrat) || null;
  }, [overview, selectedStrat]);

  const displayedPicks: FactorPick[] = useMemo(() => {
    if (!overview?.factors) return [];
    if (selectedStrat === "composite") return overview.factors.composite_alpha_picks || [];
    return activeFactorStrategy?.top_picks || [];
  }, [overview, selectedStrat, activeFactorStrategy]);

  const fac = overview?.factors;
  const vt = overview?.vol_targeting;
  const st = overview?.structural;

  return (
    <div className="p-4 sm:p-6 max-w-[1440px] mx-auto space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold flex items-center gap-2">
            <Layers className="h-6 w-6 text-primary" />
            Quant Factor &amp; Pairs Lab
          </h1>
          <p className="text-sm text-muted-foreground mt-0.5">
            5Y cost-adjusted NSE backtests &amp; live signals: Residual Momentum, 52W High Drift, Low-Vol/BAB, 5D Reversal, Sector Pairs, Vol Targeting &amp; Turn-of-Month.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Link href="/strategies" className={buttonVariants({ variant: "outline", size: "sm", className: "h-8 text-xs" })}>
            ← Core Strategies
          </Link>
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="h-8 text-xs gap-1"
            disabled={loadingOv || loadingPairs}
            onClick={() => {
              void loadOverview(true);
              if (tab === "pairs") void loadPairs({ force: true });
            }}
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loadingOv || loadingPairs ? "animate-spin" : ""}`} />
            Recompute 5Y
          </Button>
        </div>
      </div>

      <GlobalUniverseBar
        universe={universe}
        onUniverseChange={(slug) => workflow.setUniverse(slug)}
        onRefresh={() => {
          void loadOverview(true);
          if (tab === "pairs") void loadPairs({ force: true });
        }}
        loading={loadingOv || loadingPairs}
      />

      {/* Mode Switch Tabs */}
      <div className="flex flex-wrap items-center gap-2 border-b border-border pb-3">
        <Button
          type="button"
          size="sm"
          variant={tab === "factors" ? "default" : "outline"}
          className="h-8 text-xs gap-1.5"
          onClick={() => setTab("factors")}
        >
          <TrendingUp className="h-3.5 w-3.5" />
          Factor Rotation (5 Strategies)
        </Button>
        <Button
          type="button"
          size="sm"
          variant={tab === "pairs" ? "default" : "outline"}
          className="h-8 text-xs gap-1.5"
          onClick={() => setTab("pairs")}
        >
          <GitCompare className="h-3.5 w-3.5" />
          NSE Pairs Trading (Stat-Arb)
        </Button>
        <Button
          type="button"
          size="sm"
          variant={tab === "vol" ? "default" : "outline"}
          className="h-8 text-xs gap-1.5"
          onClick={() => setTab("vol")}
        >
          <Shield className="h-3.5 w-3.5" />
          Vol Targeting &amp; 210-DMA Regime
        </Button>
        <Button
          type="button"
          size="sm"
          variant={tab === "calendar" ? "default" : "outline"}
          className="h-8 text-xs gap-1.5"
          onClick={() => setTab("calendar")}
        >
          <Clock className="h-3.5 w-3.5" />
          Turn-of-Month &amp; Overnight Edge
        </Button>
      </div>

      {loadingOv && !overview ? (
        <div className="py-16 flex items-center justify-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="h-5 w-5 animate-spin" />
          Running 5-year cost-net factor backtests across NSE universe...
        </div>
      ) : !overview && ovError ? (
        <Card className="border-rose-500/40 bg-rose-500/[0.04]">
          <CardContent className="p-8 text-center space-y-3">
            <p className="text-sm text-rose-500">{ovError}</p>
            <Button type="button" size="sm" variant="outline" onClick={() => void loadOverview(true)}>
              Retry Factor Backtest
            </Button>
          </CardContent>
        </Card>
      ) : (
        <>
          {/* TAB 1: FACTOR ROTATION */}
          {tab === "factors" && fac && (
            <div className="space-y-4">
              {fac.error ? (
                <Card><CardContent className="p-6 text-sm text-rose-500">{fac.error}</CardContent></Card>
              ) : (
                <>
                  <Card>
                    <CardHeader className="pb-2">
                      <CardTitle className="text-sm flex flex-wrap items-center justify-between gap-2">
                        <span>
                          5Y Growth of ₹100 Net of NSE Costs ({fac.stocks_analyzed} stocks · {fac.start_date} → {fac.end_date})
                        </span>
                        <span className="text-xs font-mono text-muted-foreground">
                          Nifty 50: {fac.benchmarks.nifty50.cagr_pct}% CAGR (Sharpe {fac.benchmarks.nifty50.sharpe}) · Equal-Wt:{" "}
                          {fac.benchmarks.equal_weight.cagr_pct}% CAGR
                        </span>
                      </CardTitle>
                    </CardHeader>
                    <CardContent className="space-y-4">
                      <EquityCurveSvg
                        data={fac.equity_curve}
                        series={[
                          ...fac.strategies.map((s) => ({
                            key: s.key,
                            label: s.key === "residual_mom" ? "Residual Mom" : s.key === "mom_12_1" ? "12-1 Mom" : s.key === "high_52w" ? "52W High" : s.key === "low_vol_bab" ? "Low-Vol BAB" : "5D Reversal",
                            color: FACTOR_COLORS[s.key] || "#38bdf8",
                          })),
                          { key: "nifty50", label: "Nifty 50", color: FACTOR_COLORS.nifty50, dashed: true },
                        ]}
                      />

                      <div className="rounded-lg border overflow-x-auto">
                        <Table>
                          <TableHeader>
                            <TableRow className="text-[11px]">
                              <TableHead>Strategy</TableHead>
                              <TableHead>Rebalance</TableHead>
                              <TableHead className="text-right">Net CAGR</TableHead>
                              <TableHead className="text-right">Gross CAGR</TableHead>
                              <TableHead className="text-right">Sharpe</TableHead>
                              <TableHead className="text-right">Sortino</TableHead>
                              <TableHead className="text-right">Max DD</TableHead>
                              <TableHead className="text-right">Cost Drag/yr</TableHead>
                              <TableHead className="text-right">Action</TableHead>
                            </TableRow>
                          </TableHeader>
                          <TableBody>
                            {fac.strategies.map((s) => {
                              const isSel = selectedStrat === s.key;
                              return (
                                <TableRow key={s.key} className={`text-xs ${isSel ? "bg-primary/5" : ""}`}>
                                  <TableCell>
                                    <div className="font-semibold flex items-center gap-1.5">
                                      <span className="inline-block w-2 h-2 rounded-full" style={{ backgroundColor: FACTOR_COLORS[s.key] }} />
                                      {s.name}
                                    </div>
                                    <div className="text-[11px] text-muted-foreground">{s.citation} — {s.description}</div>
                                  </TableCell>
                                  <TableCell className="font-mono">{s.rebalance} ({s.portfolio_size})</TableCell>
                                  <TableCell className={`text-right font-mono font-bold ${s.net_cagr_pct >= fac.benchmarks.nifty50.cagr_pct ? "text-emerald-500" : "text-amber-500"}`}>
                                    {s.net_cagr_pct}%
                                  </TableCell>
                                  <TableCell className="text-right font-mono text-muted-foreground">{s.gross_cagr_pct}%</TableCell>
                                  <TableCell className="text-right font-mono font-semibold">{s.sharpe}</TableCell>
                                  <TableCell className="text-right font-mono">{s.sortino}</TableCell>
                                  <TableCell className="text-right font-mono text-rose-500">{s.max_dd_pct}%</TableCell>
                                  <TableCell className="text-right font-mono text-muted-foreground">{s.cost_drag_ann_pct}%</TableCell>
                                  <TableCell className="text-right">
                                    <Button
                                      type="button"
                                      size="sm"
                                      variant={isSel ? "default" : "outline"}
                                      className="h-7 px-2 text-[11px]"
                                      onClick={() => setSelectedStrat(s.key)}
                                    >
                                      View Picks
                                    </Button>
                                  </TableCell>
                                </TableRow>
                              );
                            })}
                          </TableBody>
                        </Table>
                      </div>
                    </CardContent>
                  </Card>

                  {/* Live Ranked Factor Picks */}
                  <Card>
                    <CardHeader className="pb-2">
                      <CardTitle className="text-sm flex flex-wrap items-center justify-between gap-2">
                        <span>
                          {selectedStrat === "composite"
                            ? "Composite Alpha Top 20 (Residual Momentum + 52W High + Low-Vol/BAB Blend)"
                            : `Current Top Picks — ${activeFactorStrategy?.name}`}
                        </span>
                        <div className="flex flex-wrap gap-1">
                          <Button
                            type="button"
                            size="sm"
                            variant={selectedStrat === "composite" ? "default" : "outline"}
                            className="h-7 px-2.5 text-xs"
                            onClick={() => setSelectedStrat("composite")}
                          >
                            Composite Top 20
                          </Button>
                          {fac.strategies.map((s) => (
                            <Button
                              key={s.key}
                              type="button"
                              size="sm"
                              variant={selectedStrat === s.key ? "default" : "outline"}
                              className="h-7 px-2 text-xs"
                              onClick={() => setSelectedStrat(s.key)}
                            >
                              {s.key === "residual_mom" ? "Residual" : s.key === "mom_12_1" ? "12-1" : s.key === "high_52w" ? "52W High" : s.key === "low_vol_bab" ? "Low Vol" : "5D Rev"}
                            </Button>
                          ))}
                        </div>
                      </CardTitle>
                    </CardHeader>
                    <CardContent className="p-0">
                      <div className="overflow-x-auto">
                        <Table>
                          <TableHeader>
                            <TableRow className="text-[11px]">
                              <TableHead>#</TableHead>
                              <TableHead>Symbol</TableHead>
                              <TableHead>Sector</TableHead>
                              <TableHead className="text-right">Price</TableHead>
                              <TableHead className="text-right">
                                {selectedStrat === "composite" ? "Alpha %ile" : "Factor Score"}
                              </TableHead>
                              <TableHead className="text-right">12-1 Mom</TableHead>
                              <TableHead className="text-right">From 52W Hi</TableHead>
                              <TableHead className="text-right">Ann. Vol</TableHead>
                              <TableHead className="text-right">Beta</TableHead>
                              <TableHead className="text-right">ADV (₹Cr)</TableHead>
                              {selectedStrat !== "composite" && <TableHead className="text-right">5D Ret / RT Cost</TableHead>}
                            </TableRow>
                          </TableHeader>
                          <TableBody>
                            {displayedPicks.map((p, idx) => (
                              <TableRow key={p.symbol} className="text-xs font-mono">
                                <TableCell className="text-muted-foreground">{idx + 1}</TableCell>
                                <TableCell className="font-semibold">
                                  <Link href={`/universes/swing-history?symbol=${encodeURIComponent(p.symbol)}`} className="text-primary hover:underline">
                                    {p.symbol}
                                  </Link>
                                </TableCell>
                                <TableCell className="font-sans text-muted-foreground">{p.sector || "—"}</TableCell>
                                <TableCell className="text-right">₹{p.price.toFixed(2)}</TableCell>
                                <TableCell className="text-right font-semibold text-emerald-500">
                                  {selectedStrat === "composite" ? `${p.composite_score}%` : p.score_val}
                                </TableCell>
                                <TableCell className={`text-right ${p.mom_12_1_pct >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
                                  {p.mom_12_1_pct >= 0 ? "+" : ""}{p.mom_12_1_pct}%
                                </TableCell>
                                <TableCell className="text-right">{p.dist_52w_pct}%</TableCell>
                                <TableCell className="text-right">{p.ann_vol_pct}%</TableCell>
                                <TableCell className="text-right">{p.beta_nifty}</TableCell>
                                <TableCell className="text-right text-muted-foreground">₹{p.adv_cr}</TableCell>
                                {selectedStrat !== "composite" && (
                                  <TableCell className="text-right">
                                    <span className={(p.ret_5d_pct ?? 0) >= 0 ? "text-emerald-500" : "text-rose-500"}>
                                      {(p.ret_5d_pct ?? 0) >= 0 ? "+" : ""}{p.ret_5d_pct}%
                                    </span>{" "}
                                    <span className="text-[10px] text-muted-foreground">/ {p.est_cost_pct}%</span>
                                  </TableCell>
                                )}
                              </TableRow>
                            ))}
                          </TableBody>
                        </Table>
                      </div>
                    </CardContent>
                  </Card>
                </>
              )}
            </div>
          )}

          {/* TAB 2: PAIRS TRADING */}
          {tab === "pairs" && (
            <div className="space-y-4">
              <Card>
                <CardHeader className="pb-2">
                  <CardTitle className="text-sm flex flex-wrap items-center justify-between gap-2">
                    <span>Inspect Any NSE Pair (120D Rolling OLS Spread Z-Score + Ornstein-Uhlenbeck Half-Life)</span>
                    {pairsData && (
                      <Badge variant="outline" className="font-mono text-xs">
                        {pairsData.active_triggers_count} Live |Z| ≥ 2.0 Triggers · {pairsData.pairs_evaluated} Sector Pairs Evaluated
                      </Badge>
                    )}
                  </CardTitle>
                </CardHeader>
                <CardContent className="space-y-4">
                  <div className="flex flex-wrap items-end gap-2">
                    <div className="w-44">
                      <label className="text-[11px] text-muted-foreground">Leg Y (Dependent)</label>
                      <TickerSearch value={legY} onChange={(v) => setLegY(v.toUpperCase())} placeholder="HDFCBANK" className="h-8 text-xs" />
                    </div>
                    <div className="w-44">
                      <label className="text-[11px] text-muted-foreground">Leg X (Hedge)</label>
                      <TickerSearch value={legX} onChange={(v) => setLegX(v.toUpperCase())} placeholder="ICICIBANK" className="h-8 text-xs" />
                    </div>
                    <select
                      value={sectorFilter}
                      onChange={(e) => {
                        setSectorFilter(e.target.value);
                        void loadPairs({ sector: e.target.value });
                      }}
                      className="h-8 rounded border border-input bg-background px-2 text-xs"
                    >
                      <option value="">All 15 NSE Sectors</option>
                      {(pairsData?.sectors || []).map((sec) => (
                        <option key={sec} value={sec}>{sec}</option>
                      ))}
                    </select>
                    <Button
                      type="button"
                      size="sm"
                      className="h-8 text-xs"
                      disabled={loadingPairs}
                      onClick={() => void loadPairs({ symA: legY, symB: legX })}
                    >
                      {loadingPairs ? <Loader2 className="h-3.5 w-3.5 animate-spin mr-1" /> : null}
                      Analyze Pair
                    </Button>
                  </div>

                  {pairsError && (
                    <div className="rounded-lg border border-rose-500/35 bg-rose-500/10 p-3 text-xs text-rose-700 dark:text-rose-300 flex flex-wrap items-center justify-between gap-2">
                      <span>{pairsError}</span>
                      <Button type="button" size="sm" variant="outline" className="h-7 text-xs" onClick={() => void loadPairs({ force: true })}>
                        Retry
                      </Button>
                    </div>
                  )}

                  {loadingPairs && !pairsData && (
                    <div className="py-8 flex items-center justify-center gap-2 text-xs text-muted-foreground">
                      <Loader2 className="h-4 w-4 animate-spin" /> Scanning NSE sector pairs...
                    </div>
                  )}

                  {pairsData && pairsData.custom_pair === null && requestedCustomPair && (
                    <div className="rounded-lg border border-amber-500/35 bg-amber-500/10 p-3 text-xs text-amber-700 dark:text-amber-300">
                      Pair <strong>{requestedCustomPair}</strong> has insufficient overlapping history in this universe.
                    </div>
                  )}

                  {pairsData?.custom_pair && (
                    <div className="rounded-lg border border-primary/30 bg-primary/5 p-3.5 space-y-2.5">
                      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                        <div className="flex flex-wrap items-center gap-2 font-mono">
                          <span className="text-sm font-bold">{pairsData.custom_pair.pair}</span>
                          <Badge variant={Math.abs(pairsData.custom_pair.z_score) >= 2 ? "default" : "outline"}>
                            Z = {pairsData.custom_pair.z_score}
                          </Badge>
                          <Badge variant="outline">{pairsData.custom_pair.signal}</Badge>
                        </div>
                        <div className="font-mono text-[11px] text-muted-foreground">
                          Beta {pairsData.custom_pair.hedge_beta} · Corr {pairsData.custom_pair.corr_1y} · Half-Life{" "}
                          <strong>{pairsData.custom_pair.half_life_days}d</strong> · 5Y Net{" "}
                          <strong>{pairsData.custom_pair.net_cagr_pct}%</strong> (Sharpe {pairsData.custom_pair.sharpe}, Win{" "}
                          {pairsData.custom_pair.win_rate_pct}% / {pairsData.custom_pair.trades_count} trades)
                        </div>
                      </div>
                      {pairsData.custom_pair.z_series && <PairZScoreSvg series={pairsData.custom_pair.z_series} />}
                    </div>
                  )}

                  {pairsData && (
                    pairsData.pairs.length === 0 ? (
                      <div className="py-8 text-center text-xs text-muted-foreground rounded-lg border border-dashed">
                        No sector pairs matched this filter/universe.
                      </div>
                    ) : (
                    <div className="rounded-lg border overflow-x-auto">
                      <Table className="min-w-[760px]">
                        <TableHeader>
                          <TableRow className="text-[11px]">
                            <TableHead>Pair (Y / X)</TableHead>
                            <TableHead>Sector</TableHead>
                            <TableHead className="text-right">Z-Score</TableHead>
                            <TableHead>Signal</TableHead>
                            <TableHead className="text-right">Hedge β</TableHead>
                            <TableHead className="text-right">1Y Corr</TableHead>
                            <TableHead className="text-right">Half-Life</TableHead>
                            <TableHead className="text-right">5Y Net CAGR</TableHead>
                            <TableHead className="text-right">Sharpe</TableHead>
                            <TableHead className="text-right">Win % (Trades)</TableHead>
                          </TableRow>
                        </TableHeader>
                        <TableBody>
                          {pairsData.pairs.map((pr) => (
                            <TableRow
                              key={pr.pair}
                              className="text-xs font-mono cursor-pointer hover:bg-muted/40"
                              onClick={() => {
                                setLegY(pr.sym_y);
                                setLegX(pr.sym_x);
                                void loadPairs({ symA: pr.sym_y, symB: pr.sym_x });
                              }}
                            >
                              <TableCell className="font-semibold text-primary">{pr.pair}</TableCell>
                              <TableCell className="font-sans text-muted-foreground">{pr.sector || "—"}</TableCell>
                              <TableCell className={`text-right font-bold ${pr.z_score <= -2 ? "text-emerald-500" : pr.z_score >= 2 ? "text-rose-500" : ""}`}>
                                {pr.z_score >= 0 ? "+" : ""}{pr.z_score}
                              </TableCell>
                              <TableCell>
                                <Badge variant={Math.abs(pr.z_score) >= 2 ? "default" : "outline"} className="text-[10px]">
                                  {pr.signal}
                                </Badge>
                              </TableCell>
                              <TableCell className="text-right">{pr.hedge_beta}</TableCell>
                              <TableCell className="text-right">{pr.corr_1y}</TableCell>
                              <TableCell className="text-right">{pr.half_life_days}d</TableCell>
                              <TableCell className={`text-right font-semibold ${pr.net_cagr_pct > 0 ? "text-emerald-500" : "text-rose-500"}`}>
                                {pr.net_cagr_pct}%
                              </TableCell>
                              <TableCell className="text-right">{pr.sharpe}</TableCell>
                              <TableCell className="text-right">{pr.win_rate_pct}% ({pr.trades_count})</TableCell>
                            </TableRow>
                          ))}
                        </TableBody>
                      </Table>
                    </div>
                    )
                  )}
                </CardContent>
              </Card>
            </div>
          )}

          {/* TAB 3: VOLATILITY TARGETING + 210-DMA REGIME + SECTOR RISK PARITY */}
          {tab === "vol" && vt?.error && (
            <Card className="border-rose-500/40 bg-rose-500/[0.04]">
              <CardContent className="p-6 text-sm text-rose-500">{vt.error}</CardContent>
            </Card>
          )}
          {tab === "vol" && vt && !vt.error && (
            <div className="space-y-4">
              <Card>
                <CardHeader className="pb-2">
                  <CardTitle className="text-sm flex flex-wrap items-center justify-between gap-2">
                    <span>Volatility Targeting &amp; 210-DMA Regime Capital Allocation ({vt.years}Y Nifty Backtest)</span>
                    <div className="flex items-center gap-1.5 text-xs font-normal">
                      <span className="text-muted-foreground">Target Vol:</span>
                      {[10, 12, 15, 18, 20].map((v) => (
                        <Button
                          key={v}
                          type="button"
                          size="sm"
                          variant={targetVol === v ? "default" : "outline"}
                          className="h-7 px-2 text-xs"
                          onClick={() => setTargetVol(v)}
                        >
                          {v}%
                        </Button>
                      ))}
                    </div>
                  </CardTitle>
                </CardHeader>
                <CardContent className="space-y-4">
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                    <div className="rounded-lg border p-3">
                      <div className="text-[11px] text-muted-foreground">Nifty 50 vs 210-DMA</div>
                      <div className="text-lg font-bold font-mono">{vt.live_signal.nifty_close}</div>
                      <div className={`text-xs font-mono ${vt.live_signal.nifty_above_sma210 ? "text-emerald-500" : "text-rose-500"}`}>
                        {vt.live_signal.nifty_above_sma210 ? "ABOVE" : "BELOW"} SMA210 ({vt.live_signal.nifty_sma210})
                      </div>
                    </div>
                    <div className="rounded-lg border p-3">
                      <div className="text-[11px] text-muted-foreground">20D Realized Vol</div>
                      <div className="text-lg font-bold font-mono">{vt.live_signal.realized_vol_20d_pct}%</div>
                      <div className="text-xs text-muted-foreground">Target {vt.target_vol_pct}% annualized</div>
                    </div>
                    <div className="rounded-lg border border-emerald-500/30 bg-emerald-500/5 p-3">
                      <div className="text-[11px] text-muted-foreground">Recommended Equity Exposure</div>
                      <div className="text-2xl font-bold font-mono text-emerald-500">{vt.live_signal.regime_filtered_equity_pct}%</div>
                      <div className="text-xs text-muted-foreground">Vol-Scaled only: {vt.live_signal.vol_target_equity_pct}%</div>
                    </div>
                    <div className="rounded-lg border p-3">
                      <div className="text-[11px] text-muted-foreground">Recommended Cash / Liquid</div>
                      <div className="text-2xl font-bold font-mono">{vt.live_signal.recommended_cash_pct}%</div>
                      <div className="text-xs text-muted-foreground">Protects ₹50L+ during crashes</div>
                    </div>
                  </div>

                  <EquityCurveSvg
                    data={vt.curve}
                    series={[
                      { key: "gtaa", label: `Vol-Target (${vt.target_vol_pct}%) + 210-DMA`, color: "#10b981" },
                      { key: "vt", label: `Vol-Target (${vt.target_vol_pct}%)`, color: "#22d3ee" },
                      { key: "bh", label: "Nifty Buy & Hold", color: "#94a3b8", dashed: true },
                    ]}
                  />

                  <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                    <div className="rounded-lg border overflow-x-auto">
                      <Table>
                        <TableHeader>
                          <TableRow className="text-[11px]">
                            <TableHead>Allocation Mode</TableHead>
                            <TableHead className="text-right">CAGR</TableHead>
                            <TableHead className="text-right">Sharpe</TableHead>
                            <TableHead className="text-right">Max DD</TableHead>
                          </TableRow>
                        </TableHeader>
                        <TableBody>
                          {vt.modes.map((m) => (
                            <TableRow key={m.key} className="text-xs font-mono">
                              <TableCell className="font-sans font-medium">{m.name}</TableCell>
                              <TableCell className="text-right font-semibold text-emerald-500">{m.cagr_pct}%</TableCell>
                              <TableCell className="text-right">{m.sharpe}</TableCell>
                              <TableCell className="text-right text-rose-500">{m.max_dd_pct}%</TableCell>
                            </TableRow>
                          ))}
                        </TableBody>
                      </Table>
                    </div>

                    <div className="rounded-lg border overflow-x-auto">
                      <Table>
                        <TableHeader>
                          <TableRow className="text-[11px]">
                            <TableHead>NSE Sector (Risk Parity 1/Vol)</TableHead>
                            <TableHead className="text-right">60D Vol</TableHead>
                            <TableHead className="text-right">Target Wt</TableHead>
                          </TableRow>
                        </TableHeader>
                        <TableBody>
                          {vt.sector_risk_parity.slice(0, 8).map((sr) => (
                            <TableRow key={sr.sector} className="text-xs font-mono">
                              <TableCell className="font-sans">{sr.sector} ({sr.stocks_count})</TableCell>
                              <TableCell className="text-right">{sr.ann_vol_60d_pct}%</TableCell>
                              <TableCell className="text-right font-semibold text-primary">{sr.risk_parity_weight_pct}%</TableCell>
                            </TableRow>
                          ))}
                        </TableBody>
                      </Table>
                    </div>
                  </div>
                </CardContent>
              </Card>
            </div>
          )}

          {/* TAB 4: TURN OF MONTH + OVERNIGHT VS INTRADAY */}
          {tab === "calendar" && st && (
            <div className="space-y-4">
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <Card>
                  <CardHeader className="pb-2">
                    <CardTitle className="text-sm flex flex-wrap items-center justify-between gap-2">
                      <span>Turn-of-Month Effect (Last Day + First 3 Days)</span>
                      <Badge variant={st.turn_of_month.currently_in_window ? "default" : "outline"}>
                        {st.turn_of_month.currently_in_window ? "IN WINDOW NOW" : `Day ${st.turn_of_month.trading_day_of_month} of Month`}
                      </Badge>
                    </CardTitle>
                  </CardHeader>
                  <CardContent className="space-y-2 text-xs">
                    <div className="grid grid-cols-2 gap-3 font-mono">
                      <div className="rounded border border-emerald-500/30 bg-emerald-500/5 p-3">
                        <div className="text-[11px] text-muted-foreground">4-Day Window Only (Nifty 50)</div>
                        <div className="text-xl font-bold text-emerald-500">{st.turn_of_month.tom_only_cagr_pct}% CAGR</div>
                        <div className="text-[11px] text-muted-foreground">
                          Win Months: {st.turn_of_month.tom_win_months_pct}% · Avg {st.turn_of_month.tom_avg_window_ret_pct}%
                        </div>
                      </div>
                      <div className="rounded border p-3">
                        <div className="text-[11px] text-muted-foreground">Rest of Month (~17 Days)</div>
                        <div className="text-xl font-bold">{st.turn_of_month.rest_of_month_cagr_pct}% CAGR</div>
                        <div className="text-[11px] text-muted-foreground">Sharpe {st.turn_of_month.rest_sharpe} vs {st.turn_of_month.tom_sharpe}</div>
                      </div>
                    </div>
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader className="pb-2">
                    <CardTitle className="text-sm flex items-center gap-2">
                      <BarChart3 className="h-4 w-4 text-primary" />
                      Overnight vs Intraday Return Decomposition ({st.years}Y)
                    </CardTitle>
                  </CardHeader>
                  <CardContent className="space-y-2 text-xs">
                    <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 font-mono">
                      <div className="rounded border p-2.5">
                        <div className="text-[10px] text-muted-foreground">Overnight (C→O)</div>
                        <div className="text-base font-bold text-cyan-600 dark:text-cyan-400">{st.overnight_vs_intraday.nifty50_overnight.cagr_pct}%</div>
                        <div className="text-[10px] text-muted-foreground">Sharpe {st.overnight_vs_intraday.nifty50_overnight.sharpe}</div>
                      </div>
                      <div className="rounded border p-2.5">
                        <div className="text-[10px] text-muted-foreground">Intraday (O→C)</div>
                        <div className="text-base font-bold text-amber-600 dark:text-amber-400">{st.overnight_vs_intraday.nifty50_intraday.cagr_pct}%</div>
                        <div className="text-[10px] text-muted-foreground">Sharpe {st.overnight_vs_intraday.nifty50_intraday.sharpe}</div>
                      </div>
                      <div className="rounded border p-2.5">
                        <div className="text-[10px] text-muted-foreground">Buy &amp; Hold</div>
                        <div className="text-base font-bold">{st.overnight_vs_intraday.nifty50_buy_hold.cagr_pct}%</div>
                        <div className="text-[10px] text-muted-foreground">MaxDD {st.overnight_vs_intraday.nifty50_buy_hold.max_dd_pct}%</div>
                      </div>
                    </div>
                    <p className="text-[11px] text-muted-foreground">{st.overnight_vs_intraday.note}</p>
                  </CardContent>
                </Card>
              </div>

              <Card>
                <CardHeader className="pb-2">
                  <CardTitle className="text-sm">Top Liquid NSE Stocks — Overnight Gap vs Intraday Session CAGR</CardTitle>
                </CardHeader>
                <CardContent className="p-0">
                  <div className="overflow-x-auto">
                    <Table>
                      <TableHeader>
                        <TableRow className="text-[11px]">
                          <TableHead>Symbol</TableHead>
                          <TableHead className="text-right">20D ADV (₹Cr)</TableHead>
                          <TableHead className="text-right">Overnight (C→O) CAGR</TableHead>
                          <TableHead className="text-right">Intraday (O→C) CAGR</TableHead>
                          <TableHead className="text-right">Buy &amp; Hold CAGR</TableHead>
                          <TableHead className="text-right">Gap Up Win %</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {st.overnight_vs_intraday.top_liquid_stocks.map((row) => (
                          <TableRow key={row.symbol} className="text-xs font-mono">
                            <TableCell className="font-semibold">
                              <Link href={`/universes/swing-history?symbol=${encodeURIComponent(row.symbol)}`} className="text-primary hover:underline">
                                {row.symbol}
                              </Link>
                            </TableCell>
                            <TableCell className="text-right text-muted-foreground">₹{row.adv_cr}</TableCell>
                            <TableCell className={`text-right font-semibold ${row.overnight_cagr_pct >= row.intraday_cagr_pct ? "text-cyan-400" : ""}`}>
                              {row.overnight_cagr_pct}%
                            </TableCell>
                            <TableCell className={`text-right font-semibold ${row.intraday_cagr_pct > row.overnight_cagr_pct ? "text-amber-400" : ""}`}>
                              {row.intraday_cagr_pct}%
                            </TableCell>
                            <TableCell className="text-right">{row.buy_hold_cagr_pct}%</TableCell>
                            <TableCell className="text-right">{row.overnight_win_pct}%</TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </div>
                </CardContent>
              </Card>
            </div>
          )}
        </>
      )}
    </div>
  );
}
