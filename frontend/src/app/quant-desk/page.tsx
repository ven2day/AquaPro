"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import {
  getQuantDeskOverview,
  openPaperTrade,
  type QuantDeskResponse,
  type QuantDeskResult,
  type QuantDeskSignal,
} from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { errorMessage } from "@/lib/utils";
import { toast } from "sonner";
import {
  AlertTriangle,
  ArrowRight,
  BookOpen,
  CheckCircle2,
  Loader2,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Terminal,
  XCircle,
} from "lucide-react";

function OosSpark({ pts, survive }: { pts: number[]; survive: boolean }) {
  if (!pts || pts.length < 2) return <span className="text-muted-foreground text-[10px]">—</span>;
  const minV = Math.min(...pts);
  const maxV = Math.max(...pts);
  const span = Math.max(1e-6, maxV - minV);
  const w = 78;
  const h = 24;
  const poly = pts
    .map((v, i) => {
      const x = (i / Math.max(1, pts.length - 1)) * w;
      const y = h - 2 - ((v - minV) / span) * (h - 4);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
  return (
    <svg viewBox={`0 0 ${w} ${h}`} className="w-[78px] h-[24px]">
      <polyline
        fill="none"
        stroke={survive ? "#10b981" : "#f43f5e"}
        strokeWidth="1.6"
        points={poly}
      />
    </svg>
  );
}

function VerdictBadge({ status }: { status: QuantDeskResult["final_status"] }) {
  if (status === "SURVIVES") {
    return (
      <Badge className="bg-emerald-500/20 text-emerald-300 border-emerald-500/40 font-mono text-[10px]">
        <CheckCircle2 className="h-3 w-3 mr-1" /> SURVIVES
      </Badge>
    );
  }
  if (status === "CAUGHT") {
    return (
      <Badge className="bg-amber-500/20 text-amber-300 border-amber-500/40 font-mono text-[10px]">
        <ShieldCheck className="h-3 w-3 mr-1" /> CAUGHT
      </Badge>
    );
  }
  return (
    <Badge className="bg-rose-500/15 text-rose-300 border-rose-500/35 font-mono text-[10px]">
      <XCircle className="h-3 w-3 mr-1" /> DIES
    </Badge>
  );
}

export default function QuantDeskPage() {
  const [data, setData] = useState<QuantDeskResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [statusFilter, setStatusFilter] = useState<"ALL" | "SURVIVES" | "DIES">("ALL");
  const [buyingKey, setBuyingKey] = useState<string | null>(null);

  const load = useCallback(async (force = false) => {
    if (force) setRefreshing(true);
    else setLoading(true);
    setError(null);
    try {
      const res = await getQuantDeskOverview(undefined, force);
      setData(res);
      if (res.ok === false && res.error) setError(res.error);
    } catch (e) {
      setError(errorMessage(e, "Failed to run Quant Desk audit"));
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    load(false);
  }, [load]);

  const filteredResults = useMemo(() => {
    const list = data?.results || [];
    if (statusFilter === "SURVIVES") return list.filter((r) => r.final_status === "SURVIVES");
    if (statusFilter === "DIES") return list.filter((r) => r.final_status === "DIES");
    return list;
  }, [data, statusFilter]);

  const handlePaperBuy = async (sig: QuantDeskSignal) => {
    const id = `${sig.strategy_key}:${sig.symbol}`;
    setBuyingKey(id);
    try {
      const res = (await openPaperTrade({
        ticker: sig.symbol,
        source: "quant_desk",
        strategy: `Desk: ${sig.strategy_name}`,
        signal: sig.signal === "STRONG BUY" ? "STRONG BUY" : "BUY",
        timeframe: "1d",
        capital_inr: 20000,
        stop_loss: sig.stop_loss,
        target_1: sig.target_1,
        notes: `7-Test Gate ${sig.source_status} · ${sig.reason}`,
      })) as { ok?: boolean; error?: string; entry_price?: number; quantity?: number };
      if (res.ok === false) {
        toast.error(res.error || `Failed to paper buy ${sig.symbol}`);
      } else {
        toast.success(`Desk Paper Order: ${sig.symbol} (${sig.signal})`, {
          description: `${sig.strategy_name} · ${res.quantity ?? sig.suggested_qty} sh @ ₹${res.entry_price ?? sig.price}`,
        });
      }
    } catch (e) {
      toast.error(errorMessage(e, "Paper buy failed"));
    } finally {
      setBuyingKey(null);
    }
  };

  const sum = data?.summary;

  return (
    <div className="min-h-screen bg-[#070b11] text-slate-100 p-4 md:p-6 space-y-6">
      {/* Terminal Top Bar */}
      <div className="rounded-xl border border-sky-500/30 bg-[#0b1220] p-5 shadow-lg shadow-sky-950/20">
        <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
          <div className="space-y-1.5">
            <div className="flex flex-wrap items-center gap-2 font-mono text-[10px]">
              <Badge className="bg-sky-500/20 text-sky-300 border-sky-500/40 font-mono">
                <Terminal className="h-3 w-3 mr-1" /> QUANT DESK 24/7
              </Badge>
              <span className="px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">
                REAL NSE 5Y DATA
              </span>
              <span className="px-2 py-0.5 rounded bg-slate-800 text-slate-300 border border-slate-700">
                NO KEYS · PAPER ONLY · AI ₹0
              </span>
              <span className="px-2 py-0.5 rounded bg-slate-800 text-slate-400 border border-slate-700">
                Inspired by Carm1ne6/quant-desk-24-7
              </span>
            </div>
            <h1 className="text-2xl md:text-3xl font-bold tracking-tight font-mono text-white">
              7-Test Gate &amp; Autonomous Critic Desk
            </h1>
            <p className="text-xs md:text-sm text-slate-400 max-w-3xl">
              Research → <span className="text-sky-300">7-Test Gate</span> (IS/OOS, Walk-Forward, 2× NSE Costs, Deflated Sharpe) →{" "}
              <span className="text-amber-300">Planted Fake Controls</span> →{" "}
              <span className="text-emerald-300">Critic Look-Ahead Check</span> → Morning Memo &amp; Surviving Signals.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2 shrink-0">
            <Button
              variant="outline"
              size="sm"
              onClick={() => load(true)}
              disabled={refreshing}
              className="border-sky-500/40 bg-sky-500/10 hover:bg-sky-500/20 text-sky-200 font-mono text-xs"
            >
              {refreshing ? <Loader2 className="h-3.5 w-3.5 mr-1.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5 mr-1.5" />}
              Run Desk Audit
            </Button>
            <Link href="/quant-playbook">
              <Button size="sm" variant="outline" className="border-emerald-500/40 bg-emerald-500/10 hover:bg-emerald-500/20 text-emerald-200 font-mono text-xs">
                <BookOpen className="h-3.5 w-3.5 mr-1.5" />
                Compare: Quant Playbook
                <ArrowRight className="h-3.5 w-3.5 ml-1.5" />
              </Button>
            </Link>
          </div>
        </div>

        {sum && (
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3 mt-5 font-mono">
            <div className="rounded-lg border border-slate-800 bg-black/40 p-3">
              <div className="text-[10px] text-slate-400">TESTED</div>
              <div className="text-xl font-bold text-white">{sum.tested}</div>
              <div className="text-[10px] text-slate-500">{sum.universe_symbols} stocks</div>
            </div>
            <div className="rounded-lg border border-emerald-500/25 bg-emerald-950/20 p-3">
              <div className="text-[10px] text-emerald-400">SURVIVORS</div>
              <div className="text-xl font-bold text-emerald-300">{sum.survivors}</div>
              <div className="text-[10px] text-emerald-500/80">cleared all 7 tests</div>
            </div>
            <div className="rounded-lg border border-rose-500/25 bg-rose-950/20 p-3">
              <div className="text-[10px] text-rose-400">KILLED</div>
              <div className="text-xl font-bold text-rose-300">{sum.killed}</div>
              <div className="text-[10px] text-rose-500/80">pruned by gate/critic</div>
            </div>
            <div className="rounded-lg border border-amber-500/25 bg-amber-950/20 p-3">
              <div className="text-[10px] text-amber-400">FAKES CAUGHT</div>
              <div className="text-xl font-bold text-amber-300">
                {sum.controls_caught}/{sum.controls_total}
              </div>
              <div className="text-[10px] text-amber-500/80">controls verified</div>
            </div>
            <div className="rounded-lg border border-slate-800 bg-black/40 p-3">
              <div className="text-[10px] text-slate-400">STRONG BUY</div>
              <div className="text-xl font-bold text-emerald-300">{sum.strong_buy_signals}</div>
              <div className="text-[10px] text-slate-500">+{sum.buy_signals} buy</div>
            </div>
            <div className="rounded-lg border border-slate-800 bg-black/40 p-3">
              <div className="text-[10px] text-slate-400">REGIME</div>
              <div className="text-xs font-bold text-sky-300 mt-1 leading-tight">{sum.regime}</div>
            </div>
          </div>
        )}
      </div>

      {loading && (
        <div className="flex flex-col items-center justify-center py-20 gap-3 text-slate-400 font-mono">
          <Loader2 className="h-7 w-7 animate-spin text-sky-400" />
          <p className="text-xs">Running 7-test Gate, 1.5×/2× NSE cost stress, and look-ahead truncation Critic…</p>
        </div>
      )}

      {!loading && error && (
        <Card className="border-rose-500/40 bg-rose-950/30">
          <CardContent className="p-4 text-sm text-rose-200 font-mono">{error}</CardContent>
        </Card>
      )}

      {!loading && data?.ok && (
        <>
          {/* Morning Memo + 7-Test Funnel */}
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
            {/* Funnel */}
            <Card className="lg:col-span-7 border-slate-800 bg-[#0b1220]">
              <CardHeader className="pb-2">
                <CardTitle className="text-sm font-mono uppercase tracking-wider text-sky-300 flex items-center justify-between">
                  <span>THE GATE — {data.summary?.tested} strategies, 7 tests, in order</span>
                  <span className="text-[10px] text-slate-500 font-normal">
                    IS {data.date_range?.is_start}→{data.date_range?.is_end} | OOS → {data.date_range?.oos_end}
                  </span>
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-2.5 font-mono text-xs">
                {data.funnel.map((step, i) => {
                  const barColor =
                    i === data.funnel.length - 1
                      ? "bg-emerald-500"
                      : step.pct >= 50
                      ? "bg-sky-500"
                      : step.pct >= 25
                      ? "bg-amber-500"
                      : "bg-rose-500";
                  return (
                    <div key={step.id} className="grid grid-cols-12 items-center gap-2">
                      <div className="col-span-5 sm:col-span-4 text-slate-300 truncate">{step.label}</div>
                      <div className="col-span-1 text-right font-bold text-white">{step.count}</div>
                      <div className="col-span-5 sm:col-span-6 h-4 rounded bg-slate-900 overflow-hidden border border-slate-800">
                        <div
                          className={`h-full transition-all ${barColor}`}
                          style={{ width: `${Math.max(step.count > 0 ? 4 : 0, step.pct)}%` }}
                        />
                      </div>
                      <div className="col-span-1 text-right text-[10px] text-slate-400">{step.pct.toFixed(0)}%</div>
                    </div>
                  );
                })}
                {data.skipped.length > 0 && (
                  <div className="pt-2 border-t border-slate-800 text-[11px] text-slate-500">
                    Skipped (needs non-CNC inputs): {data.skipped.map((s) => s.name).join(" · ")}
                  </div>
                )}
              </CardContent>
            </Card>

            {/* Morning Memo */}
            <Card className="lg:col-span-5 border-slate-800 bg-[#070d17]">
              <CardHeader className="pb-2">
                <CardTitle className="text-sm font-mono uppercase tracking-wider text-emerald-300 flex items-center gap-2">
                  <Terminal className="h-4 w-4" />
                  MORNING DESK MEMO
                </CardTitle>
              </CardHeader>
              <CardContent className="font-mono text-xs space-y-2 text-slate-300">
                {data.memo.map((line, i) => (
                  <div key={i} className="flex items-start gap-2 leading-relaxed">
                    <span className="text-emerald-500 select-none">&gt;</span>
                    <span>{line}</span>
                  </div>
                ))}
              </CardContent>
            </Card>
          </div>

          {/* Planted Fake Controls Verification */}
          <section className="space-y-2.5">
            <div className="flex items-center gap-2 font-mono text-xs uppercase tracking-wider text-amber-300">
              <ShieldAlert className="h-4 w-4" />
              CONTROLS — Two planted fakes the desk must catch (never traded)
            </div>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              {data.controls.map((c) => (
                <Card key={c.key} className="border-amber-500/30 bg-amber-950/10">
                  <CardContent className="p-4 space-y-1.5 font-mono text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-bold text-white">{c.name}</span>
                      <VerdictBadge status={c.final_status} />
                    </div>
                    <div className="text-slate-400">
                      Raw IS/OOS Sharpe:{" "}
                      <span className="text-white font-semibold">{c.sharpe_is.toFixed(2)} / {c.sharpe_oos.toFixed(2)}</span>
                      {" · "}Max DD {c.max_dd_pct.toFixed(1)}% · DSR {c.dsr.toFixed(2)}
                    </div>
                    <div className="text-amber-300 text-[11px]">
                      CRITIC [{c.critic_verdict}]: {c.critic_note}
                    </div>
                  </CardContent>
                </Card>
              ))}
            </div>
          </section>

          {/* Per-Strategy Gate Verdict Table */}
          <section className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-xs font-mono uppercase tracking-wider text-slate-300">
                THE GATE, PER STRATEGY — IS / OOS / 1.5× / 2× Cost Stress &amp; Critic Verdict
              </h2>
              <div className="flex items-center gap-1.5 font-mono">
                {(["ALL", "SURVIVES", "DIES"] as const).map((f) => (
                  <Button
                    key={f}
                    size="sm"
                    variant={statusFilter === f ? "default" : "outline"}
                    onClick={() => setStatusFilter(f)}
                    className={`h-7 text-[11px] font-mono ${statusFilter === f ? "bg-sky-600 text-white" : "border-slate-700 text-slate-300"}`}
                  >
                    {f}
                  </Button>
                ))}
              </div>
            </div>

            <Card className="border-slate-800 bg-[#0b1220] overflow-hidden">
              <div className="overflow-x-auto">
                <table className="w-full text-xs font-mono">
                  <thead className="bg-black/40 text-slate-400 uppercase text-[10px] tracking-wider">
                    <tr>
                      <th className="px-3 py-2.5 text-left">Strategy</th>
                      <th className="px-3 py-2.5 text-left">Verdict</th>
                      <th className="px-3 py-2.5 text-right">IS / OOS</th>
                      <th className="px-3 py-2.5 text-right">2× Cost</th>
                      <th className="px-3 py-2.5 text-right">Max DD</th>
                      <th className="px-3 py-2.5 text-right">WF %</th>
                      <th className="px-3 py-2.5 text-right">DSR</th>
                      <th className="px-3 py-2.5 text-center">OOS Curve</th>
                      <th className="px-3 py-2.5 text-left">Critic / Failure Reason</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/80">
                    {filteredResults.map((r) => (
                      <tr key={r.key} className="hover:bg-slate-900/60">
                        <td className="px-3 py-2.5">
                          <div className="font-bold text-white">{r.name}</div>
                          <div className="text-[10px] text-slate-500">{r.group} · {r.trades} trades</div>
                        </td>
                        <td className="px-3 py-2.5">
                          <VerdictBadge status={r.final_status} />
                        </td>
                        <td className="px-3 py-2.5 text-right">
                          <span className={r.sharpe_is >= 0.5 ? "text-emerald-400" : "text-rose-400"}>{r.sharpe_is.toFixed(2)}</span>
                          <span className="text-slate-500"> / </span>
                          <span className={r.sharpe_oos >= 0.5 ? "text-emerald-400" : "text-rose-400"}>{r.sharpe_oos.toFixed(2)}</span>
                        </td>
                        <td className={`px-3 py-2.5 text-right ${r.sharpe_2x > 0 ? "text-emerald-400" : "text-rose-400"}`}>
                          {r.sharpe_2x.toFixed(2)}
                        </td>
                        <td className={`px-3 py-2.5 text-right ${r.max_dd_pct <= 35 ? "text-slate-200" : "text-rose-400"}`}>
                          {r.max_dd_pct.toFixed(1)}%
                        </td>
                        <td className={`px-3 py-2.5 text-right ${r.walk_forward_pct >= 60 ? "text-emerald-400" : "text-amber-400"}`}>
                          {r.walk_forward_pct.toFixed(0)}%
                        </td>
                        <td className={`px-3 py-2.5 text-right font-bold ${r.dsr >= 0.9 ? "text-emerald-300" : "text-slate-400"}`}>
                          {r.dsr.toFixed(2)}
                        </td>
                        <td className="px-3 py-2.5 text-center">
                          <div className="flex justify-center">
                            <OosSpark pts={r.oos_spark} survive={r.final_status === "SURVIVES"} />
                          </div>
                        </td>
                        <td className="px-3 py-2.5 text-[11px] text-slate-400 max-w-xs">
                          <span className={r.critic_verdict === "AGREE" ? "text-emerald-400" : "text-amber-300"}>
                            [{r.critic_verdict}]
                          </span>{" "}
                          {r.final_status === "SURVIVES" ? r.critic_note : r.fail_reason}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Card>
          </section>

          {/* Actionable Surviving Signals */}
          <section className="space-y-3">
            <div className="flex flex-wrap items-center gap-2 font-mono text-xs uppercase tracking-wider">
              {data.summary?.is_fallback_picks ? (
                <span className="flex items-center gap-1.5 text-amber-300">
                  <AlertTriangle className="h-4 w-4" />
                  WATCHLIST SIGNALS (No strategy cleared strict DSR ≥ 0.90 — showing top 2 OOS models)
                </span>
              ) : (
                <span className="flex items-center gap-1.5 text-emerald-300">
                  <CheckCircle2 className="h-4 w-4" />
                  SURVIVING STRATEGY SIGNALS (Tagged with exact strategy · ₹20,000 Paper CNC)
                </span>
              )}
            </div>

            <Card className="border-slate-800 bg-[#0b1220] overflow-hidden">
              <div className="overflow-x-auto">
                <table className="w-full text-xs font-mono">
                  <thead className="bg-black/40 text-slate-400 uppercase text-[10px] tracking-wider">
                    <tr>
                      <th className="px-3 py-2.5 text-left">Symbol</th>
                      <th className="px-3 py-2.5 text-left">Signal</th>
                      <th className="px-3 py-2.5 text-left">Strategy</th>
                      <th className="px-3 py-2.5 text-right">Price</th>
                      <th className="px-3 py-2.5 text-right">SL / Target</th>
                      <th className="px-3 py-2.5 text-left">Gate Basis</th>
                      <th className="px-3 py-2.5 text-right">Paper</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/80">
                    {data.signals.map((sig) => {
                      const rk = `${sig.strategy_key}:${sig.symbol}`;
                      return (
                        <tr key={rk} className="hover:bg-slate-900/60">
                          <td className="px-3 py-2.5">
                            <Link href={`/footprint?symbol=${sig.symbol}`} className="font-bold text-white hover:text-sky-300">
                              {sig.symbol}
                            </Link>
                            <div className="text-[10px] text-slate-500">{sig.sector || "NSE"}</div>
                          </td>
                          <td className="px-3 py-2.5">
                            <Badge
                              className={
                                sig.signal === "STRONG BUY"
                                  ? "bg-emerald-500/20 text-emerald-300 border-emerald-500/40 font-mono"
                                  : "bg-sky-500/15 text-sky-300 border-sky-500/35 font-mono"
                              }
                            >
                              {sig.signal}
                            </Badge>
                          </td>
                          <td className="px-3 py-2.5 text-white">{sig.strategy_name}</td>
                          <td className="px-3 py-2.5 text-right">₹{sig.price.toFixed(2)}</td>
                          <td className="px-3 py-2.5 text-right text-[11px]">
                            <span className="text-rose-400">₹{sig.stop_loss}</span>
                            <span className="text-slate-500"> / </span>
                            <span className="text-emerald-400">₹{sig.target_1}</span>
                          </td>
                          <td className="px-3 py-2.5 text-[11px] text-slate-400">{sig.reason}</td>
                          <td className="px-3 py-2.5 text-right">
                            <Button
                              size="sm"
                              className="h-7 px-2.5 text-[11px] bg-emerald-600 hover:bg-emerald-500 text-white font-mono"
                              disabled={buyingKey === rk}
                              onClick={() => handlePaperBuy(sig)}
                            >
                              {buyingKey === rk ? <Loader2 className="h-3 w-3 animate-spin" /> : "Paper Buy"}
                            </Button>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </Card>
          </section>
        </>
      )}
    </div>
  );
}
