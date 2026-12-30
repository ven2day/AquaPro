"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { toast } from "sonner";
import {
  ArrowLeftRight,
  Info,
  Layers,
  Loader2,
  RefreshCw,
  Search,
  ShieldAlert,
  TrendingUp,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  compareEtfs,
  getEtfsOverview,
  openPaperTrade,
  type EtfCompareResponse,
  type EtfOverviewResponse,
  type EtfRowDTO,
} from "@/lib/api";
import { errorMessage } from "@/lib/utils";

type CategoryFilter = "all" | "broad" | "sector" | "factor" | "defensive";
type SignalFilter = "ALL" | "STRONG BUY" | "BUY" | "HOLD" | "SELL" | "STRONG SELL";
type SortKey = "avg_value_cr" | "ret_1d" | "ret_1w" | "ret_1m" | "ret_3m" | "ret_1y" | "rsi" | "max_dd_1y_pct" | "score";

function fmtPct(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return "—";
  return `${v > 0 ? "+" : ""}${v.toFixed(2)}%`;
}

function pctCls(v: number | null | undefined): string {
  if (v == null || v === 0) return "text-muted-foreground";
  return v > 0 ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600 dark:text-rose-400";
}

function sigBadgeCls(sig: string): string {
  switch (sig) {
    case "STRONG BUY":
      return "border-emerald-500/50 bg-emerald-500/20 text-emerald-700 dark:text-emerald-300 font-semibold";
    case "BUY":
      return "border-emerald-500/35 bg-emerald-500/10 text-emerald-600 dark:text-emerald-400";
    case "STRONG SELL":
      return "border-rose-500/50 bg-rose-500/20 text-rose-700 dark:text-rose-300 font-semibold";
    case "SELL":
      return "border-rose-500/35 bg-rose-500/10 text-rose-600 dark:text-rose-400";
    default:
      return "border-border text-muted-foreground";
  }
}

function liqBadgeCls(liq: string): string {
  if (liq === "HIGH") return "border-emerald-500/40 bg-emerald-500/10 text-emerald-600 dark:text-emerald-400";
  if (liq === "MEDIUM") return "border-amber-500/40 bg-amber-500/10 text-amber-600 dark:text-amber-400";
  return "border-rose-500/35 bg-rose-500/10 text-rose-500";
}

export default function EtfsPage() {
  const [overview, setOverview] = useState<EtfOverviewResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);

  const [category, setCategory] = useState<CategoryFilter>("all");
  const [sigFilter, setSigFilter] = useState<SignalFilter>("ALL");
  const [search, setSearch] = useState("");
  const [sortKey, setSortKey] = useState<SortKey>("avg_value_cr");
  const [sortAsc, setSortAsc] = useState(false);

  // Side-by-side comparator state (defaults to AUTOBEES vs AUTOIETF)
  const [cmpA, setCmpA] = useState("AUTOBEES");
  const [cmpB, setCmpB] = useState("AUTOIETF");
  const [cmpRes, setCmpRes] = useState<EtfCompareResponse | null>(null);
  const [cmpLoading, setCmpLoading] = useState(false);
  const [buyingSym, setBuyingSym] = useState<string | null>(null);

  const loadOverview = useCallback(async (force = false) => {
    if (force) setRefreshing(true);
    else setLoading(true);
    try {
      const res = await getEtfsOverview(force);
      setOverview(res);
    } catch (e) {
      toast.error(errorMessage(e, "Failed to load ETF data"));
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  const runCompare = useCallback(async (a: string, b: string) => {
    setCmpLoading(true);
    try {
      const res = await compareEtfs(a, b);
      setCmpRes(res);
    } catch (e) {
      toast.error(errorMessage(e, "ETF comparison failed"));
    } finally {
      setCmpLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadOverview(false);
    void runCompare("AUTOBEES", "AUTOIETF");
  }, [loadOverview, runCompare]);

  const filtered = useMemo(() => {
    const rows = overview?.etfs ?? [];
    const q = search.trim().toUpperCase();
    const out = rows.filter((r) => {
      if (category !== "all" && r.category !== category) return false;
      if (sigFilter !== "ALL" && r.signal !== sigFilter) return false;
      if (q && !r.symbol.includes(q) && !r.index.toUpperCase().includes(q) && !r.fund.toUpperCase().includes(q)) {
        return false;
      }
      return true;
    });
    out.sort((x, y) => {
      const vx = x[sortKey] ?? -Infinity;
      const vy = y[sortKey] ?? -Infinity;
      return sortAsc ? Number(vx) - Number(vy) : Number(vy) - Number(vx);
    });
    return out;
  }, [overview, category, sigFilter, search, sortKey, sortAsc]);

  const toggleSort = (k: SortKey) => {
    if (sortKey === k) setSortAsc((p) => !p);
    else {
      setSortKey(k);
      setSortAsc(false);
    }
  };

  const handlePaperBuy = async (etf: EtfRowDTO) => {
    setBuyingSym(etf.symbol);
    try {
      const res = (await openPaperTrade({
        ticker: etf.symbol,
        source: "manual",
        strategy: `ETF Research (${etf.index})`,
        signal: etf.signal === "STRONG BUY" ? "STRONG BUY" : "BUY",
        timeframe: "1d",
        capital_inr: 20000,
        notes: `CNC ETF paper buy · ${etf.index} · Liquidity: ${etf.liquidity}`,
      })) as { ok?: boolean; error?: string; quantity?: number; entry_price?: number };
      if (res.ok === false) {
        toast.error(res.error || `Failed to paper buy ${etf.symbol}`);
      } else {
        toast.success(`Paper BUY filled: ${etf.symbol}`, {
          description: `${res.quantity ?? 1} units @ ₹${res.entry_price ?? etf.price} (CNC · ₹20,000 allocation)`,
        });
      }
    } catch (e) {
      toast.error(errorMessage(e, "Paper buy failed"));
    } finally {
      setBuyingSym(null);
    }
  };

  const counts = overview?.counts;
  const symbolOptions = (overview?.etfs ?? []).map((e) => e.symbol);

  return (
    <div className="space-y-4">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <Layers className="h-5 w-5 text-primary" />
          <div>
            <h1 className="text-lg font-semibold tracking-tight leading-tight">
              ETFs &amp; Indices Research
            </h1>
            <p className="text-xs text-muted-foreground">
              CNC delivery swing universe — Nifty 50, Nifty 100, Sector, Factor &amp; Hedge ETFs (always check iNAV &amp; use LIMIT orders)
            </p>
          </div>
        </div>

        <Button
          size="sm"
          variant="outline"
          onClick={() => void loadOverview(true)}
          disabled={refreshing || loading}
          className="h-8 text-xs gap-1.5"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
          Refresh Data
        </Button>
      </div>

      {/* KPI Strip */}
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-2.5">
        <Card className="py-0">
          <CardContent className="p-3">
            <div className="text-[10px] font-mono text-muted-foreground uppercase">Tracked ETFs</div>
            <div className="text-xl font-bold font-mono tabular-nums mt-0.5">{counts?.total ?? 25}</div>
            <div className="text-[10px] text-muted-foreground font-mono">
              {counts?.broad ?? 0} broad · {counts?.sector ?? 0} sector · {counts?.defensive ?? 0} hedge
            </div>
          </CardContent>
        </Card>
        <Card className="py-0">
          <CardContent className="p-3">
            <div className="text-[10px] font-mono text-muted-foreground uppercase">High Liquidity</div>
            <div className="text-xl font-bold font-mono tabular-nums mt-0.5 text-emerald-500">
              {counts?.high_liquidity ?? 0}
            </div>
            <div className="text-[10px] text-muted-foreground font-mono">≥ ₹5 Cr / day (20D avg)</div>
          </CardContent>
        </Card>
        <Card className="py-0">
          <CardContent className="p-3">
            <div className="text-[10px] font-mono text-muted-foreground uppercase">BUY / Strong Buy</div>
            <div className="text-xl font-bold font-mono tabular-nums mt-0.5 text-emerald-500">
              {(counts?.strong_buy ?? 0) + (counts?.buy ?? 0)}
            </div>
            <div className="text-[10px] text-muted-foreground font-mono">
              {counts?.strong_buy ?? 0} strong · {counts?.buy ?? 0} buy
            </div>
          </CardContent>
        </Card>
        <Card className="py-0">
          <CardContent className="p-3">
            <div className="text-[10px] font-mono text-muted-foreground uppercase">HOLD / Neutral</div>
            <div className="text-xl font-bold font-mono tabular-nums mt-0.5">{counts?.hold ?? 0}</div>
            <div className="text-[10px] text-muted-foreground font-mono">Wait for clear trend</div>
          </CardContent>
        </Card>
        <Card className="py-0">
          <CardContent className="p-3">
            <div className="text-[10px] font-mono text-muted-foreground uppercase">SELL / Strong Sell</div>
            <div className="text-xl font-bold font-mono tabular-nums mt-0.5 text-rose-500">
              {(counts?.strong_sell ?? 0) + (counts?.sell ?? 0)}
            </div>
            <div className="text-[10px] text-muted-foreground font-mono">Exit/avoid (no CNC short)</div>
          </CardContent>
        </Card>
      </div>

      {/* Honest Reminder Banner */}
      <div className="flex items-start gap-2.5 rounded-lg border border-sky-500/35 bg-sky-500/10 px-3.5 py-2.5 text-xs text-sky-900 dark:text-sky-200">
        <Info className="h-4 w-4 shrink-0 mt-0.5" />
        <div>
          <strong>CNC Swing Rule:</strong> Equity ETFs eliminate single-company blowup risk, <strong>not</strong> market-wide crashes (and cannot guarantee monthly profits). Compare <strong>live price vs iNAV</strong> and place <strong>LIMIT orders</strong> only. Prefer higher daily traded value over saving 0.02% expense ratio.
        </div>
      </div>

      {/* Screener Table */}
      <Card className="py-0 overflow-hidden">
        <CardHeader className="px-4 py-3 border-b border-border/70 space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 flex-wrap">
              <CardTitle className="text-sm font-mono">NSE ETF Screener</CardTitle>
              <div className="inline-flex rounded-md border border-border bg-muted/40 p-0.5 text-[11px] font-mono">
                {(["all", "broad", "sector", "factor", "defensive"] as const).map((c) => (
                  <button
                    key={c}
                    type="button"
                    onClick={() => setCategory(c)}
                    className={`px-2 py-0.5 rounded capitalize transition-colors ${
                      category === c
                        ? "bg-background text-foreground font-semibold shadow-xs"
                        : "text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {c}
                  </button>
                ))}
              </div>
              <div className="inline-flex rounded-md border border-border bg-muted/40 p-0.5 text-[10px] font-mono">
                {(["ALL", "STRONG BUY", "BUY", "HOLD", "SELL", "STRONG SELL"] as const).map((s) => (
                  <button
                    key={s}
                    type="button"
                    onClick={() => setSigFilter(s)}
                    className={`px-2 py-0.5 rounded transition-colors ${
                      sigFilter === s
                        ? "bg-background text-foreground font-semibold shadow-xs"
                        : "text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {s}
                  </button>
                ))}
              </div>
            </div>

            <div className="relative w-full sm:w-48">
              <Search className="h-3.5 w-3.5 text-muted-foreground absolute left-2.5 top-1/2 -translate-y-1/2" />
              <Input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Filter ETF / index..."
                className="h-7 pl-8 text-xs"
              />
            </div>
          </div>
        </CardHeader>

        <CardContent className="p-0 overflow-x-auto">
          {loading ? (
            <div className="p-10 flex items-center justify-center gap-2 text-xs font-mono text-muted-foreground">
              <Loader2 className="h-4 w-4 animate-spin" /> Loading 25 NSE ETFs…
            </div>
          ) : (
            <table className="w-full text-xs font-mono tabular-nums">
              <thead className="bg-muted/30 border-b border-border/70 text-[10px] text-muted-foreground uppercase">
                <tr>
                  <th className="px-3 py-2 text-left">ETF / Index</th>
                  <th className="px-2 py-2 text-left">Risk</th>
                  <th className="px-2 py-2 text-right">Price</th>
                  <th className="px-2 py-2 text-right cursor-pointer hover:text-foreground" onClick={() => toggleSort("ret_1d")}>1D</th>
                  <th className="px-2 py-2 text-right cursor-pointer hover:text-foreground" onClick={() => toggleSort("ret_1w")}>1W</th>
                  <th className="px-2 py-2 text-right cursor-pointer hover:text-foreground" onClick={() => toggleSort("ret_1m")}>1M</th>
                  <th className="px-2 py-2 text-right cursor-pointer hover:text-foreground" onClick={() => toggleSort("ret_3m")}>3M</th>
                  <th className="px-2 py-2 text-right cursor-pointer hover:text-foreground" onClick={() => toggleSort("ret_1y")}>1Y</th>
                  <th className="px-2 py-2 text-right cursor-pointer hover:text-foreground" onClick={() => toggleSort("rsi")}>RSI</th>
                  <th className="px-2 py-2 text-right cursor-pointer hover:text-foreground" onClick={() => toggleSort("max_dd_1y_pct")}>Max DD</th>
                  <th className="px-2 py-2 text-right cursor-pointer hover:text-foreground" onClick={() => toggleSort("avg_value_cr")}>Liq (₹Cr/d)</th>
                  <th className="px-2 py-2 text-center cursor-pointer hover:text-foreground" onClick={() => toggleSort("score")}>Signal</th>
                  <th className="px-3 py-2 text-right">Actions</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((r) => (
                  <tr key={r.symbol} className="border-b border-border/40 hover:bg-muted/25 transition-colors">
                    <td className="px-3 py-2">
                      <div className="flex items-center gap-1.5">
                        <span className="font-semibold text-foreground">{r.symbol}</span>
                        <Badge variant="outline" className="text-[9px] uppercase px-1 py-0 text-muted-foreground">
                          {r.category}
                        </Badge>
                      </div>
                      <div className="text-[10px] text-muted-foreground font-sans">
                        {r.index} · {r.fund} {r.expense_ratio != null ? `· ER ${r.expense_ratio}%` : ""}
                      </div>
                    </td>
                    <td className="px-2 py-2 text-[10px] text-muted-foreground whitespace-nowrap">{r.risk}</td>
                    <td className="px-2 py-2 text-right whitespace-nowrap">
                      {r.price != null ? `₹${r.price.toFixed(2)}` : "—"}
                    </td>
                    <td className={`px-2 py-2 text-right whitespace-nowrap ${pctCls(r.ret_1d)}`}>{fmtPct(r.ret_1d)}</td>
                    <td className={`px-2 py-2 text-right whitespace-nowrap ${pctCls(r.ret_1w)}`}>{fmtPct(r.ret_1w)}</td>
                    <td className={`px-2 py-2 text-right whitespace-nowrap ${pctCls(r.ret_1m)}`}>{fmtPct(r.ret_1m)}</td>
                    <td className={`px-2 py-2 text-right whitespace-nowrap ${pctCls(r.ret_3m)}`}>{fmtPct(r.ret_3m)}</td>
                    <td className={`px-2 py-2 text-right whitespace-nowrap ${pctCls(r.ret_1y)}`}>{fmtPct(r.ret_1y)}</td>
                    <td className="px-2 py-2 text-right">{r.rsi != null ? r.rsi.toFixed(1) : "—"}</td>
                    <td className="px-2 py-2 text-right text-rose-500/90">
                      {r.max_dd_1y_pct != null ? `${r.max_dd_1y_pct.toFixed(1)}%` : "—"}
                    </td>
                    <td className="px-2 py-2 text-right whitespace-nowrap">
                      <Badge variant="outline" className={`text-[10px] px-1.5 py-0 ${liqBadgeCls(r.liquidity)}`}>
                        {r.avg_value_cr != null ? `₹${r.avg_value_cr.toFixed(1)}` : "—"}
                      </Badge>
                    </td>
                    <td className="px-2 py-2 text-center whitespace-nowrap">
                      <Badge variant="outline" className={`text-[10px] ${sigBadgeCls(r.signal)}`} title={r.reason}>
                        {r.signal}
                      </Badge>
                    </td>
                    <td className="px-3 py-2 text-right whitespace-nowrap">
                      <div className="inline-flex items-center gap-1">
                        <Button
                          size="sm"
                          variant="ghost"
                          className="h-6 px-1.5 text-[10px]"
                          title="Compare in side-by-side panel"
                          onClick={() => {
                            setCmpB(r.symbol);
                            void runCompare(cmpA, r.symbol);
                          }}
                        >
                          <ArrowLeftRight className="h-3 w-3" />
                        </Button>
                        <Link
                          href={`/footprint`}
                          className="inline-flex items-center h-6 px-1.5 rounded text-[10px] text-muted-foreground hover:text-foreground hover:bg-muted"
                        >
                          Flow
                        </Link>
                        {r.symbol !== "LIQUIDBEES" && (
                          <Button
                            size="sm"
                            variant="outline"
                            className="h-6 px-2 text-[10px]"
                            disabled={buyingSym === r.symbol}
                            onClick={() => void handlePaperBuy(r)}
                          >
                            {buyingSym === r.symbol ? <Loader2 className="h-3 w-3 animate-spin" /> : "Paper Buy"}
                          </Button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </CardContent>
      </Card>

      {/* Side-by-Side Comparator */}
      <Card className="py-0">
        <CardHeader className="px-4 py-3 border-b border-border/70 flex flex-row flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <ArrowLeftRight className="h-4 w-4 text-primary" />
            <CardTitle className="text-sm font-mono">Side-by-Side ETF Comparator</CardTitle>
          </div>
          <div className="flex items-center gap-2 flex-wrap">
            <select
              value={cmpA}
              onChange={(e) => setCmpA(e.target.value)}
              className="h-7 rounded border border-input bg-background px-2 text-xs font-mono"
            >
              {symbolOptions.map((s) => (
                <option key={s} value={s}>{s}</option>
              ))}
            </select>
            <span className="text-xs text-muted-foreground">vs</span>
            <select
              value={cmpB}
              onChange={(e) => setCmpB(e.target.value)}
              className="h-7 rounded border border-input bg-background px-2 text-xs font-mono"
            >
              {symbolOptions.map((s) => (
                <option key={s} value={s}>{s}</option>
              ))}
            </select>
            <Button size="sm" className="h-7 text-xs" disabled={cmpLoading} onClick={() => void runCompare(cmpA, cmpB)}>
              {cmpLoading ? <Loader2 className="h-3 w-3 animate-spin" /> : "Compare"}
            </Button>
          </div>
        </CardHeader>
        <CardContent className="p-4 space-y-3 text-xs">
          {cmpRes && (
            <>
              {cmpRes.same_index && (
                <div className="rounded border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-[11px] text-amber-800 dark:text-amber-200">
                  <strong>Same Index Warning:</strong> Both <strong>{cmpRes.a.symbol}</strong> and{" "}
                  <strong>{cmpRes.b.symbol}</strong> track <strong>{cmpRes.a.index}</strong>. Holding both does not add diversification.
                </div>
              )}
              <div className="overflow-x-auto">
                <table className="w-full font-mono text-xs tabular-nums">
                  <thead>
                    <tr className="border-b border-border/70 text-[11px] text-muted-foreground">
                      <th className="py-1.5 text-left">Metric</th>
                      <th className="py-1.5 text-right">{cmpRes.a.symbol}</th>
                      <th className="py-1.5 text-right">{cmpRes.b.symbol}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {[
                      ["Underlying Index", cmpRes.a.index, cmpRes.b.index],
                      ["Fund House", cmpRes.a.fund, cmpRes.b.fund],
                      ["Unit Price", cmpRes.a.price != null ? `₹${cmpRes.a.price.toFixed(2)}` : "—", cmpRes.b.price != null ? `₹${cmpRes.b.price.toFixed(2)}` : "—"],
                      ["Expense Ratio", cmpRes.a.expense_ratio != null ? `${cmpRes.a.expense_ratio}%` : "—", cmpRes.b.expense_ratio != null ? `${cmpRes.b.expense_ratio}%` : "—"],
                      ["20D Avg Traded Value", cmpRes.a.avg_value_cr != null ? `₹${cmpRes.a.avg_value_cr.toFixed(2)} Cr` : "—", cmpRes.b.avg_value_cr != null ? `₹${cmpRes.b.avg_value_cr.toFixed(2)} Cr` : "—"],
                      ["1M Return", fmtPct(cmpRes.a.ret_1m), fmtPct(cmpRes.b.ret_1m)],
                      ["1Y Return", fmtPct(cmpRes.a.ret_1y), fmtPct(cmpRes.b.ret_1y)],
                      ["20D Volatility (Ann.)", cmpRes.a.vol_20d_pct != null ? `${cmpRes.a.vol_20d_pct}%` : "—", cmpRes.b.vol_20d_pct != null ? `${cmpRes.b.vol_20d_pct}%` : "—"],
                      ["1Y Max Drawdown", cmpRes.a.max_dd_1y_pct != null ? `${cmpRes.a.max_dd_1y_pct}%` : "—", cmpRes.b.max_dd_1y_pct != null ? `${cmpRes.b.max_dd_1y_pct}%` : "—"],
                      ["Signal", cmpRes.a.signal, cmpRes.b.signal],
                    ].map(([lbl, va, vb]) => (
                      <tr key={lbl} className="border-b border-border/30">
                        <td className="py-1.5 text-muted-foreground font-sans">{lbl}</td>
                        <td className="py-1.5 text-right">{va}</td>
                        <td className="py-1.5 text-right">{vb}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="text-[11px] text-muted-foreground pt-1">
                <strong className="text-foreground">Verdict:</strong> {cmpRes.verdict.replace(/\*\*/g, "")}
              </div>
            </>
          )}
        </CardContent>
      </Card>

      {/* Risk Ladder + Nifty 50 vs Nifty 100 Guide */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-3.5">
        <Card className="xl:col-span-6 py-0">
          <CardHeader className="px-4 py-2.5 border-b border-border/70 flex flex-row items-center gap-2">
            <ShieldAlert className="h-4 w-4 text-primary" />
            <CardTitle className="text-xs font-mono uppercase tracking-wider">
              Risk Ladder (Lowest → Highest)
            </CardTitle>
          </CardHeader>
          <CardContent className="p-0">
            <table className="w-full text-[11px]">
              <tbody>
                {(overview?.risk_ladder ?? []).map((row) => (
                  <tr key={row.tier} className="border-b border-border/40">
                    <td className="px-3 py-2 font-mono text-muted-foreground w-8">#{row.tier}</td>
                    <td className="px-2 py-2">
                      <div className="font-semibold text-foreground">{row.bucket}</div>
                      <div className="text-[10px] text-muted-foreground">{row.note}</div>
                    </td>
                    <td className="px-3 py-2 text-right font-mono text-[10px] whitespace-nowrap">{row.risk}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </CardContent>
        </Card>

        <Card className="xl:col-span-6 py-0">
          <CardHeader className="px-4 py-2.5 border-b border-border/70 flex flex-row items-center gap-2">
            <TrendingUp className="h-4 w-4 text-primary" />
            <CardTitle className="text-xs font-mono uppercase tracking-wider">
              Nifty 50 / 100: Cash Shares vs ETFs
            </CardTitle>
          </CardHeader>
          <CardContent className="p-0 overflow-x-auto">
            <table className="w-full text-[11px]">
              <thead className="bg-muted/30 border-b border-border/60 text-[10px] text-muted-foreground uppercase">
                <tr>
                  <th className="px-3 py-2 text-left">Factor</th>
                  <th className="px-2 py-2 text-left">Single Cash Shares</th>
                  <th className="px-3 py-2 text-left">Nifty 50 / 100 ETFs</th>
                </tr>
              </thead>
              <tbody>
                {(overview?.nifty50_vs_100 ?? []).map((row) => (
                  <tr key={row.factor} className="border-b border-border/40">
                    <td className="px-3 py-2 font-semibold text-foreground whitespace-nowrap">{row.factor}</td>
                    <td className="px-2 py-2 text-muted-foreground">{row.shares}</td>
                    <td className="px-3 py-2 text-emerald-700 dark:text-emerald-300">{row.etf}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
