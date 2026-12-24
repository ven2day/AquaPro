"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { getUniverseSignalAudit } from "@/lib/api";
import { GlobalUniverseBar } from "@/components/GlobalUniverseBar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { toast } from "sonner";
import { errorMessage } from "@/lib/utils";
import {
  ArrowDownUp,
  Loader2,
  Search,
  TrendingDown,
  TrendingUp,
} from "lucide-react";

type WindowKey = "1y" | "2y" | "3y" | "5y";
type ModelFilterKey = "ALL_MODELS" | "composite" | "logistic_v1" | "lgbm_v2" | "order_block" | "support_rsi";
type ProfitFilterKey = "PROFITABLE" | "STRONG_PF" | "MULTI_MODEL" | "ALL";

type StrategyWindowCell = {
  available?: boolean;
  win_rate_pct?: number | null;
  wins: number;
  signals: number;
  avg_return_pct?: number | null;
  profit_factor?: number | null;
  pnl_per_share_inr?: number | null;
  buy_pnl_per_share_inr?: number | null;
  buy_signals?: number;
  buy_wins?: number;
  buy_win_rate_pct?: number | null;
  profitable_models?: number;
  total_models?: number;
};

type UniverseSymbolRow = {
  symbol: string;
  ticker: string;
  current_price: number;
  as_of_date: string;
  history_bars: number;
  today_signal: "BUY" | "SELL" | "WAIT";
  buy_votes: number;
  sell_votes: number;
  today_triggers: Array<{ strategy_id: string; short_name: string; signal: "BUY" | "SELL" }>;
  focus_strategy_id?: string | null;
  focus_strategy_name?: string | null;
  focus_windows: Record<WindowKey, StrategyWindowCell>;
  all_models_windows?: Record<WindowKey, StrategyWindowCell>;
  strategies?: Record<
    string,
    {
      strategy_id: string;
      short_name: string;
      today_signal: "BUY" | "SELL" | "WAIT";
      windows: Record<WindowKey, StrategyWindowCell>;
    }
  >;
};

type UniverseAuditPayload = {
  universe: string;
  universe_count: number;
  audited_count: number;
  active_buy_count: number;
  active_sell_count: number;
  partial?: boolean;
  rows: UniverseSymbolRow[];
};

const WINDOW_LABELS: { key: WindowKey; label: string }[] = [
  { key: "1y", label: "1Y" },
  { key: "2y", label: "2Y" },
  { key: "3y", label: "3Y" },
  { key: "5y", label: "5Y" },
];

const MODEL_OPTIONS: { key: ModelFilterKey; label: string }[] = [
  { key: "ALL_MODELS", label: "All 5 Models Combined" },
  { key: "composite", label: "Composite Engine" },
  { key: "logistic_v1", label: "Swing Logistic v1" },
  { key: "lgbm_v2", label: "LightGBM v2 (OOS)" },
  { key: "order_block", label: "Order Block + Trend" },
  { key: "support_rsi", label: "Support / RSI Turn" },
];

type SortKey = "profit" | "pf" | "models_prof" | "avg_ret" | "1y" | "2y" | "3y" | "5y" | "symbol" | "call";

function accColor(rate?: number | null): string {
  if (rate == null) return "text-muted-foreground";
  if (rate >= 60) return "text-emerald-600 dark:text-emerald-400 font-semibold";
  if (rate >= 50) return "text-sky-600 dark:text-sky-400 font-semibold";
  return "text-rose-600 dark:text-rose-400 font-semibold";
}

function fmtPct(v?: number | null): string {
  if (v == null || Number.isNaN(v)) return "—";
  return `${v > 0 ? "+" : ""}${v.toFixed(1)}%`;
}

function fmtSignedInr(v: number): string {
  const abs = Math.abs(v).toLocaleString("en-IN", { maximumFractionDigits: 0 });
  return `${v > 0 ? "+" : v < 0 ? "-" : ""}₹${abs}`;
}

function getWindowCell(
  row: UniverseSymbolRow,
  modelFilter: ModelFilterKey,
  wk: WindowKey,
): StrategyWindowCell | undefined {
  if (modelFilter === "ALL_MODELS") {
    return row.all_models_windows?.[wk] ?? row.focus_windows?.[wk];
  }
  return row.strategies?.[modelFilter]?.windows?.[wk];
}

function getRowSignal(row: UniverseSymbolRow, modelFilter: ModelFilterKey): "BUY" | "SELL" | "WAIT" {
  if (modelFilter === "ALL_MODELS") return row.today_signal;
  return row.strategies?.[modelFilter]?.today_signal ?? "WAIT";
}

export function UniverseAccuracyScanner({
  universe,
  onUniverseChange,
  horizon,
  mode,
  selectedSymbol,
  onSelectSymbol,
}: {
  universe: string;
  onUniverseChange: (slug: string) => void;
  horizon: 5 | 10 | 20;
  mode: "trades" | "all_bars";
  selectedSymbol: string;
  onSelectSymbol: (sym: string) => void;
}) {
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [data, setData] = useState<UniverseAuditPayload | null>(null);
  const seqRef = useRef(0);
  const [modelFilter, setModelFilter] = useState<ModelFilterKey>("ALL_MODELS");
  const [profitFilter, setProfitFilter] = useState<ProfitFilterKey>("PROFITABLE");
  const [signalFilter, setSignalFilter] = useState<"ALL" | "ACTIVE" | "BUY" | "SELL">("ALL");
  const [buyOnlyPnl, setBuyOnlyPnl] = useState<boolean>(true);
  const [rankWindow, setRankWindow] = useState<WindowKey>("1y");
  const [sortBy, setSortBy] = useState<SortKey>("profit");
  const [sortDesc, setSortDesc] = useState(true);
  const [sharesText, setSharesText] = useState("100");
  const [query, setQuery] = useState("");
  const [limit, setLimit] = useState(60);

  const simShares = useMemo(() => {
    const n = Number(sharesText);
    return Number.isFinite(n) && n > 0 ? Math.round(n) : 1;
  }, [sharesText]);

  const load = useCallback(
    async (forceRefresh = false, silent = false) => {
      const seq = ++seqRef.current;
      if (!silent) {
        if (forceRefresh) setRefreshing(true);
        else setLoading(true);
        setErrorMsg(null);
      }
      try {
        const res = (await getUniverseSignalAudit({
          universe,
          horizon,
          mode,
          forceRefresh,
        })) as UniverseAuditPayload;
        if (seq !== seqRef.current) return;
        setData(res);
        setErrorMsg(null);
      } catch (err) {
        if (seq !== seqRef.current) return;
        if (!silent) {
          const msg = errorMessage(err, "Failed to load universe accuracy scanner");
          setErrorMsg(msg);
          toast.error(msg);
        }
      } finally {
        if (seq === seqRef.current && !silent) {
          setLoading(false);
          setRefreshing(false);
        }
      }
    },
    [universe, horizon, mode],
  );

  useEffect(() => {
    void load(false, false);
  }, [load]);

  useEffect(() => {
    if (!data?.partial) return;
    const t = setTimeout(() => void load(false, true), 25000);
    return () => clearTimeout(t);
  }, [data?.partial, load]);

  const enrichedRows = useMemo(() => {
    if (!data?.rows) return [];
    const q = query.trim().toUpperCase();

    const mapped = data.rows.map((row) => {
      const cell = getWindowCell(row, modelFilter, rankWindow);
      const effSignal = getRowSignal(row, modelFilter);
      const perSharePnl = buyOnlyPnl
        ? cell?.buy_pnl_per_share_inr != null && Number.isFinite(cell.buy_pnl_per_share_inr)
          ? Number(cell.buy_pnl_per_share_inr)
          : null
        : cell?.pnl_per_share_inr != null && Number.isFinite(cell.pnl_per_share_inr)
          ? Number(cell.pnl_per_share_inr)
          : null;
      const estPnlInr = perSharePnl != null ? perSharePnl * simShares : null;
      const winRate = cell?.win_rate_pct ?? null;
      const pf = cell?.profit_factor ?? null;
      const sigs = buyOnlyPnl ? (cell?.buy_signals ?? cell?.signals ?? 0) : (cell?.signals ?? 0);
      const profModels = row.all_models_windows?.[rankWindow]?.profitable_models ?? 0;
      const totModels = row.all_models_windows?.[rankWindow]?.total_models ?? 0;
      return {
        row,
        cell,
        effSignal,
        estPnlInr,
        winRate,
        pf,
        sigs,
        profModels,
        totModels,
      };
    });

    const filtered = mapped.filter(({ row, effSignal, estPnlInr, winRate, pf, sigs, profModels }) => {
      if (signalFilter === "ACTIVE" && effSignal === "WAIT") return false;
      if (signalFilter === "BUY" && effSignal !== "BUY") return false;
      if (signalFilter === "SELL" && effSignal !== "SELL") return false;
      const pnlVal = estPnlInr ?? -1;
      if (profitFilter === "PROFITABLE") {
        if (!(pnlVal > 0 && sigs >= 3 && ((winRate ?? 0) >= 50 || (pf ?? 0) >= 1.15))) return false;
      } else if (profitFilter === "STRONG_PF") {
        if (!(pnlVal > 0 && sigs >= 4 && (pf ?? 0) >= 1.5)) return false;
      } else if (profitFilter === "MULTI_MODEL") {
        if (!(pnlVal > 0 && profModels >= 3)) return false;
      }
      if (q && !row.symbol.includes(q) && !(row.focus_strategy_name || "").toUpperCase().includes(q)) {
        return false;
      }
      return true;
    });

    const cmpOpt = (a: number | null | undefined, b: number | null | undefined, desc: boolean) => {
      const av = a != null && Number.isFinite(a) ? a : null;
      const bv = b != null && Number.isFinite(b) ? b : null;
      if (av === null && bv === null) return 0;
      if (av === null) return 1;
      if (bv === null) return -1;
      return desc ? bv - av : av - bv;
    };

    return filtered.sort((a, b) => {
      let res = 0;
      if (sortBy === "symbol") {
        const c = a.row.symbol.localeCompare(b.row.symbol);
        res = sortDesc ? -c : c;
      } else if (sortBy === "call") {
        const c = a.effSignal.localeCompare(b.effSignal);
        res = sortDesc ? -c : c;
      } else if (sortBy === "profit") {
        res = cmpOpt(a.estPnlInr, b.estPnlInr, sortDesc);
      } else if (sortBy === "pf") {
        res = cmpOpt(a.pf, b.pf, sortDesc);
      } else if (sortBy === "models_prof") {
        const c = a.profModels - b.profModels;
        res = c !== 0 ? (sortDesc ? -c : c) : cmpOpt(a.estPnlInr, b.estPnlInr, true);
      } else if (sortBy === "avg_ret") {
        res = cmpOpt(a.cell?.avg_return_pct, b.cell?.avg_return_pct, sortDesc);
      } else {
        const aw = getWindowCell(a.row, modelFilter, sortBy);
        const bw = getWindowCell(b.row, modelFilter, sortBy);
        const aQual = (aw?.signals || 0) >= 4 ? 1 : 0;
        const bQual = (bw?.signals || 0) >= 4 ? 1 : 0;
        if (sortDesc && aQual !== bQual) {
          res = bQual - aQual;
        } else {
          res = cmpOpt(aw?.win_rate_pct, bw?.win_rate_pct, sortDesc);
          if (res === 0) res = (bw?.signals || 0) - (aw?.signals || 0);
        }
      }
      if (res !== 0) return res;
      return cmpOpt(a.estPnlInr, b.estPnlInr, true);
    });
  }, [data, query, signalFilter, profitFilter, modelFilter, buyOnlyPnl, simShares, sortBy, sortDesc, rankWindow]);

  const toggleSort = (key: SortKey) => {
    if (sortBy === key) {
      setSortDesc((v) => !v);
    } else {
      setSortBy(key);
      setSortDesc(key !== "symbol" && key !== "call");
    }
  };

  return (
    <div className="space-y-4">
      <GlobalUniverseBar
        universe={universe}
        onUniverseChange={onUniverseChange}
        onRefresh={() => void load(true, false)}
        loading={loading || refreshing}
        lastUpdatedLabel={
          data
            ? `${data.audited_count}/${data.universe_count} audited · ${data.active_buy_count} BUY / ${data.active_sell_count} SELL today${data.partial ? " (completing in background...)" : ""}`
            : undefined
        }
      />

      <Card>
        <CardHeader className="pb-2 space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <CardTitle className="text-base">
                Profitable Symbols Across All 5 Models ({horizon}D Horizon · {rankWindow.toUpperCase()} Window)
              </CardTitle>
              <p className="text-xs text-muted-foreground mt-0.5">
                Filter across all 5 causal models combined or any single model, ranked by real simulated ₹ profits &amp; win rate. Click any symbol to inspect all charts &amp; checkpoints.
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <select
                aria-label="Filter by strategy model"
                value={modelFilter}
                onChange={(e) => {
                  setModelFilter(e.target.value as ModelFilterKey);
                  setLimit(60);
                }}
                className="h-8 rounded-md border bg-background px-2.5 text-xs font-medium"
              >
                {MODEL_OPTIONS.map((opt) => (
                  <option key={opt.key} value={opt.key}>
                    {opt.label}
                  </option>
                ))}
              </select>

              <div className="inline-flex items-center gap-1.5 rounded-md border bg-muted/40 px-2 py-0.5 text-xs">
                <label htmlFor="univ-shares-input" className="text-[11px] font-medium text-muted-foreground">
                  Shares:
                </label>
                <Input
                  id="univ-shares-input"
                  type="number"
                  min={1}
                  step={10}
                  value={sharesText}
                  onChange={(e) => setSharesText(e.target.value)}
                  className="h-6 w-20 px-1.5 text-xs font-mono text-right bg-background"
                />
              </div>

              <div className="inline-flex flex-wrap rounded-lg border bg-muted/40 p-0.5 text-xs font-mono">
                {WINDOW_LABELS.map((w) => (
                  <button
                    key={w.key}
                    type="button"
                    onClick={() => {
                      setRankWindow(w.key);
                      setLimit(60);
                    }}
                    className={`px-2 py-1 rounded-md transition-colors ${
                      rankWindow === w.key
                        ? "bg-background font-semibold shadow-xs"
                        : "text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {w.label}
                  </button>
                ))}
              </div>
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-border/60">
            <div className="flex flex-wrap items-center gap-2">
              <div className="inline-flex flex-wrap rounded-lg border bg-muted/40 p-0.5 text-xs">
                {(
                  [
                    ["PROFITABLE", "Good Profits"],
                    ["MULTI_MODEL", "3+ Models Profit"],
                    ["STRONG_PF", "Strong (PF >= 1.5)"],
                    ["ALL", "All Audited"],
                  ] as const
                ).map(([key, label]) => (
                  <button
                    key={key}
                    type="button"
                    onClick={() => {
                      setProfitFilter(key);
                      setLimit(60);
                    }}
                    className={`px-2 py-1 rounded-md transition-colors ${
                      profitFilter === key
                        ? "bg-background font-semibold shadow-xs text-emerald-600 dark:text-emerald-400"
                        : "text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>

              <div className="inline-flex flex-wrap rounded-lg border bg-muted/40 p-0.5 text-xs">
                {(["ALL", "ACTIVE", "BUY", "SELL"] as const).map((f) => (
                  <button
                    key={f}
                    type="button"
                    onClick={() => {
                      setSignalFilter(f);
                      setLimit(60);
                    }}
                    className={`px-2 py-1 rounded-md transition-colors ${
                      signalFilter === f
                        ? "bg-background font-semibold shadow-xs"
                        : "text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {f === "ALL"
                      ? `All (${data?.audited_count || 0})`
                      : f === "ACTIVE"
                        ? `Today Calls`
                        : f}
                  </button>
                ))}
              </div>

              <Button
                type="button"
                size="sm"
                variant={buyOnlyPnl ? "default" : "outline"}
                className="h-7 px-2.5 text-[11px]"
                onClick={() => {
                  setBuyOnlyPnl((v) => !v);
                  setLimit(60);
                }}
                title="When active, ₹ Profit sums cash-equity BUY trades only. Turn off to include BUY+SELL directional calls."
              >
                {buyOnlyPnl ? "BUY Trades P&L (Cash)" : "BUY + SELL P&L"}
              </Button>
            </div>

            <div className="flex items-center gap-2">
              <div className="relative w-44">
                <Search className="h-3.5 w-3.5 text-muted-foreground absolute left-2.5 top-1/2 -translate-y-1/2" />
                <Input
                  value={query}
                  onChange={(e) => {
                    setQuery(e.target.value);
                    setLimit(60);
                  }}
                  placeholder="Filter symbol..."
                  className="h-8 pl-8 text-xs"
                />
              </div>
              <span className="text-xs font-mono text-muted-foreground">
                Showing <strong className="text-foreground">{enrichedRows.length}</strong>
              </span>
            </div>
          </div>
        </CardHeader>

        <CardContent className="space-y-2">
          {data && errorMsg && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-700 dark:text-rose-300">
              <span>{errorMsg} (showing last audit snapshot)</span>
              <Button type="button" size="sm" variant="outline" className="h-6 px-2 text-[11px]" onClick={() => void load(true, false)}>
                Retry
              </Button>
            </div>
          )}
          <div className="overflow-x-auto max-h-[68vh]">
          {loading && !data ? (
            <div className="space-y-2 py-2" aria-busy="true" aria-label="Scanning universe accuracy">
              <div className="flex items-center justify-between text-xs font-mono text-muted-foreground pb-1">
                <span>Evaluating zero-lookahead 1Y/2Y/3Y/5Y signal history…</span>
                <Loader2 className="h-3.5 w-3.5 animate-spin text-primary" />
              </div>
              {[0, 1, 2, 3, 4, 5, 6, 7].map((idx) => (
                <div key={idx} className="grid grid-cols-8 gap-3 py-2 border-b border-border/50 animate-pulse items-center">
                  <div className="col-span-2 h-4 rounded bg-muted" />
                  <div className="h-5 w-12 rounded bg-muted" />
                  <div className="h-4 w-16 rounded bg-muted" />
                  <div className="h-4 w-16 rounded bg-muted ml-auto" />
                  <div className="h-4 w-10 rounded bg-muted ml-auto" />
                  <div className="h-4 w-12 rounded bg-muted ml-auto" />
                  <div className="h-4 w-12 rounded bg-muted ml-auto" />
                </div>
              ))}
            </div>
          ) : !data && errorMsg ? (
            <div className="py-10 text-center space-y-3">
              <p className="text-xs text-rose-500 max-w-md mx-auto">{errorMsg}</p>
              <Button type="button" size="sm" variant="outline" onClick={() => void load(true)}>
                Retry Universe Audit
              </Button>
            </div>
          ) : (
            <>
              <Table className="min-w-[820px]">
                <TableHeader className="sticky top-0 z-10 bg-card">
                  <TableRow>
                    <TableHead>
                      <button type="button" onClick={() => toggleSort("symbol")} className="inline-flex items-center gap-1 hover:text-foreground">
                        Symbol <ArrowDownUp className={`h-3 w-3 ${sortBy === "symbol" ? "text-primary" : "opacity-50"}`} />
                      </button>
                    </TableHead>
                    <TableHead>
                      <button type="button" onClick={() => toggleSort("call")} className="inline-flex items-center gap-1 hover:text-foreground">
                        Today Call <ArrowDownUp className={`h-3 w-3 ${sortBy === "call" ? "text-primary" : "opacity-50"}`} />
                      </button>
                    </TableHead>
                    <TableHead>
                      <button type="button" onClick={() => toggleSort("models_prof")} className="inline-flex items-center gap-1 hover:text-foreground">
                        Models Profitable <ArrowDownUp className={`h-3 w-3 ${sortBy === "models_prof" ? "text-primary" : "opacity-50"}`} />
                      </button>
                    </TableHead>
                    <TableHead className="text-right">
                      <button type="button" onClick={() => toggleSort("profit")} className="inline-flex items-center gap-1 hover:text-foreground">
                        Profit ({simShares} sh) <ArrowDownUp className={`h-3 w-3 ${sortBy === "profit" ? "text-primary" : "opacity-50"}`} />
                      </button>
                    </TableHead>
                    <TableHead className="text-right">
                      <button type="button" onClick={() => toggleSort("pf")} className="inline-flex items-center gap-1 hover:text-foreground">
                        PF <ArrowDownUp className={`h-3 w-3 ${sortBy === "pf" ? "text-primary" : "opacity-50"}`} />
                      </button>
                    </TableHead>
                    {(["1y", "2y", "3y", "5y"] as const).map((wk) => (
                      <TableHead key={wk} className="text-right">
                        <button type="button" onClick={() => toggleSort(wk)} className="inline-flex items-center gap-1 hover:text-foreground">
                          {wk.toUpperCase()} <ArrowDownUp className={`h-3 w-3 ${sortBy === wk ? "text-primary" : "opacity-50"}`} />
                        </button>
                      </TableHead>
                    ))}
                    <TableHead className="text-right">
                      <button type="button" onClick={() => toggleSort("avg_ret")} className="inline-flex items-center gap-1 hover:text-foreground">
                        Avg {rankWindow.toUpperCase()} <ArrowDownUp className={`h-3 w-3 ${sortBy === "avg_ret" ? "text-primary" : "opacity-50"}`} />
                      </button>
                    </TableHead>
                    <TableHead className="text-right">Open</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {enrichedRows.slice(0, limit).map(({ row, cell, effSignal, estPnlInr, pf, profModels, totModels }) => {
                    const isSel = selectedSymbol === row.symbol;
                    const isBuy = effSignal === "BUY";
                    const isSell = effSignal === "SELL";
                    return (
                      <TableRow
                        key={row.symbol}
                        onClick={() => onSelectSymbol(row.symbol)}
                        className={`cursor-pointer hover:bg-muted/50 ${isSel ? "bg-primary/10" : ""}`}
                      >
                        <TableCell>
                          <div className="font-semibold text-xs sm:text-sm">{row.symbol}</div>
                          <div className="text-[11px] font-mono text-muted-foreground">₹{row.current_price}</div>
                        </TableCell>
                        <TableCell>
                          <Badge
                            variant="outline"
                            className={`font-mono text-[10px] ${
                              isBuy
                                ? "border-emerald-500/60 bg-emerald-500/15 text-emerald-500"
                                : isSell
                                  ? "border-rose-500/60 bg-rose-500/15 text-rose-500"
                                  : "text-muted-foreground"
                            }`}
                          >
                            {isBuy && <TrendingUp className="h-3 w-3 mr-1" />}
                            {isSell && <TrendingDown className="h-3 w-3 mr-1" />}
                            {effSignal}
                          </Badge>
                        </TableCell>
                        <TableCell className="text-xs">
                          <div className="flex items-center gap-1.5">
                            <Badge
                              variant="outline"
                              className={`font-mono text-[10px] ${
                                profModels >= 4
                                  ? "border-emerald-500/50 bg-emerald-500/10 text-emerald-600 dark:text-emerald-400"
                                  : profModels >= 3
                                    ? "border-sky-500/40 bg-sky-500/10 text-sky-600 dark:text-sky-400"
                                    : "text-muted-foreground"
                              }`}
                            >
                              {profModels}/{totModels || 5} profit
                            </Badge>
                            {row.focus_strategy_name && (
                              <span className="text-[11px] text-muted-foreground truncate max-w-[115px]">
                                Best: {row.focus_strategy_name}
                              </span>
                            )}
                          </div>
                        </TableCell>
                        <TableCell
                          className={`text-right font-mono text-xs font-bold whitespace-nowrap ${
                            estPnlInr == null
                              ? "text-muted-foreground"
                              : estPnlInr > 0
                                ? "text-emerald-500"
                                : estPnlInr < 0
                                  ? "text-rose-500"
                                  : "text-muted-foreground"
                          }`}
                        >
                          {estPnlInr != null ? fmtSignedInr(estPnlInr) : "—"}
                        </TableCell>
                        <TableCell className="text-right font-mono text-xs whitespace-nowrap">
                          {pf != null ? (
                            <span className={pf >= 1.5 ? "text-emerald-500 font-semibold" : pf >= 1.0 ? "text-foreground" : "text-rose-500"}>
                              {pf.toFixed(2)}
                            </span>
                          ) : (
                            "—"
                          )}
                        </TableCell>
                        {(["1y", "2y", "3y", "5y"] as const).map((wk) => {
                          const c = getWindowCell(row, modelFilter, wk);
                          return (
                            <TableCell key={wk} className="text-right font-mono text-xs whitespace-nowrap">
                              {c?.win_rate_pct != null ? (
                                <>
                                  <span className={accColor(c.win_rate_pct)}>{c.win_rate_pct.toFixed(0)}%</span>{" "}
                                  <span className="text-[10px] text-muted-foreground">({c.wins}/{c.signals})</span>
                                </>
                              ) : (
                                "—"
                              )}
                            </TableCell>
                          );
                        })}
                        <TableCell
                          className={`text-right font-mono text-xs ${
                            (cell?.avg_return_pct ?? 0) > 0
                              ? "text-emerald-500"
                              : (cell?.avg_return_pct ?? 0) < 0
                                ? "text-rose-500"
                                : "text-muted-foreground"
                          }`}
                        >
                          {fmtPct(cell?.avg_return_pct)}
                        </TableCell>
                        <TableCell className="text-right">
                          <Button type="button" variant={isSel ? "default" : "outline"} size="sm" className="h-7 px-2 text-xs">
                            Analyze
                          </Button>
                        </TableCell>
                      </TableRow>
                    );
                  })}
                  {enrichedRows.length === 0 && (
                    <TableRow>
                      <TableCell colSpan={11} className="text-center py-8 text-xs text-muted-foreground">
                        No symbols matched current profit/model filters. Try switching to All Audited or expanding window to 2Y / 5Y.
                      </TableCell>
                    </TableRow>
                  )}
                </TableBody>
              </Table>

              {enrichedRows.length > limit && (
                <div className="pt-3 flex justify-center">
                  <Button type="button" variant="outline" size="sm" onClick={() => setLimit((v) => v + 60)}>
                    Show More ({enrichedRows.length - limit} remaining)
                  </Button>
                </div>
              )}
            </>
          )}
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
