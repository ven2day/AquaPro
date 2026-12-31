"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import {
  getQuantPlaybookConsensus,
  openPaperTrade,
  runPlaybookForwardNow,
  type ConsensusSignalEntry,
  type QuantPlaybookConsensusResponse,
} from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { errorMessage } from "@/lib/utils";
import { toast } from "sonner";
import {
  AlertTriangle,
  FlaskConical,
  Loader2,
  Play,
  RefreshCw,
  ShieldCheck,
  TrendingDown,
  TrendingUp,
} from "lucide-react";

type BucketKey = "pb_votes_3" | "pb_votes_4" | "pb_votes_2" | "crowded" | "sell" | "strong_sell";

const BUCKET_META: {
  key: BucketKey;
  label: string;
  sub: string;
  tone: string;
  active: string;
}[] = [
  {
    key: "pb_votes_3",
    label: "STRONG BUY · 3 Votes",
    sub: "Sweet Spot · 62.4% win · PF 3.04",
    tone: "text-emerald-300 border-emerald-500/30",
    active: "bg-emerald-600 text-white border-emerald-500",
  },
  {
    key: "pb_votes_4",
    label: "STRONG BUY · 4 Votes",
    sub: "61.0% win · PF 2.51",
    tone: "text-emerald-400 border-emerald-500/25",
    active: "bg-emerald-700 text-white border-emerald-500",
  },
  {
    key: "pb_votes_2",
    label: "BUY · 2 Votes",
    sub: "56.9% win · PF 2.30",
    tone: "text-sky-300 border-sky-500/30",
    active: "bg-sky-600 text-white border-sky-500",
  },
  {
    key: "crowded",
    label: "Crowded 5+",
    sub: "Warn: late/extended (PF 1.40)",
    tone: "text-amber-300 border-amber-500/30",
    active: "bg-amber-600 text-white border-amber-500",
  },
  {
    key: "sell",
    label: "SELL",
    sub: "0/9 votes · <50DMA · 3M ≤ −5%",
    tone: "text-rose-300 border-rose-500/30",
    active: "bg-rose-600 text-white border-rose-500",
  },
  {
    key: "strong_sell",
    label: "STRONG SELL",
    sub: "0/9 votes · <200DMA breakdown",
    tone: "text-rose-400 border-rose-500/40",
    active: "bg-rose-700 text-white border-rose-500",
  },
];

export function SweetSpotPanel({ universe = "all_csv_sectors" }: { universe?: string }) {
  const [data, setData] = useState<QuantPlaybookConsensusResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [bucket, setBucket] = useState<BucketKey>("pb_votes_3");
  const [buyingSym, setBuyingSym] = useState<string | null>(null);
  const [runningFwd, setRunningFwd] = useState(false);

  const load = useCallback(
    async (force = false) => {
      setLoading(true);
      try {
        const res = await getQuantPlaybookConsensus(universe, force);
        setData(res);
      } catch (e) {
        toast.error(errorMessage(e, "Failed to load Sweet-Spot consensus"));
      } finally {
        setLoading(false);
      }
    },
    [universe],
  );

  useEffect(() => {
    load(false);
  }, [load]);

  const handlePaperBuy = async (row: ConsensusSignalEntry) => {
    setBuyingSym(row.symbol);
    try {
      const res = (await openPaperTrade({
        ticker: row.symbol,
        source: "quant_playbook_consensus",
        strategy: `Forward: Playbook (${row.votes} Votes)`,
        signal: row.signal === "STRONG BUY" ? "STRONG BUY" : "BUY",
        timeframe: "1d",
        capital_inr: 20000,
        stop_loss: row.stop_loss,
        target_1: row.target_1,
        notes: `${row.headline} · Voters: ${row.voters.join(", ")}`,
      })) as { ok?: boolean; error?: string; entry_price?: number; quantity?: number };
      if (res.ok === false) {
        toast.error(res.error || `Failed to paper buy ${row.symbol}`);
      } else {
        toast.success(`Paper Filled: ${row.symbol} (${row.signal})`, {
          description: `${res.quantity ?? 1} sh @ ₹${res.entry_price ?? row.price} · ${row.votes}/9 strategies`,
        });
      }
    } catch (e) {
      toast.error(errorMessage(e, "Paper buy failed"));
    } finally {
      setBuyingSym(null);
    }
  };

  const handleRunForward = async () => {
    setRunningFwd(true);
    try {
      const res = await runPlaybookForwardNow();
      if (res.ok === false) {
        toast.error(res.error || "Forward cycle failed");
      } else {
        toast.success("Forward-testing cycle complete!", {
          description: `Detected ${res.signals_detected ?? 0} signals · Opened ${res.opened_count ?? 0} paper trades in Lab.`,
        });
      }
    } catch (e) {
      toast.error(errorMessage(e, "Forward cycle failed"));
    } finally {
      setRunningFwd(false);
    }
  };

  const counts = data?.counts;
  const rows = data?.buckets?.[bucket] || [];
  const reg = data?.regime;
  const isBull = reg?.label === "BULL";

  const countFor = (k: BucketKey) => {
    if (!counts) return 0;
    if (k === "pb_votes_3") return counts.strong_buy_3;
    if (k === "pb_votes_4") return counts.strong_buy_4;
    if (k === "pb_votes_2") return counts.buy_2;
    if (k === "crowded") return counts.crowded_5plus;
    if (k === "sell") return counts.sell;
    return counts.strong_sell;
  };

  return (
    <Card className="rounded-[10px] border-border bg-card overflow-hidden">
      <CardHeader className="pb-3 space-y-3">
        <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <Badge className="bg-emerald-500/20 text-emerald-300 border-emerald-500/40 text-[10px]">
                <ShieldCheck className="h-3 w-3 mr-1" /> LIVE 4-LEVEL CONSENSUS
              </Badge>
              {reg?.label && (
                <Badge
                  className={`text-[10px] font-mono ${
                    isBull
                      ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/35"
                      : "bg-amber-500/15 text-amber-300 border-amber-500/35"
                  }`}
                >
                  Nifty 200DMA: {reg.label} ({reg.dist_pct && reg.dist_pct >= 0 ? "+" : ""}{reg.dist_pct}%) · {reg.recommended_size}
                </Badge>
              )}
              <Badge variant="outline" className="text-[10px] text-muted-foreground">
                Fed into Main Signals &amp; Lab
              </Badge>
            </div>
            <CardTitle className="text-base md:text-lg tracking-tight">
              Sweet-Spot Signal Board (2 / 3 / 4 Votes · Crowded 5+ Guard · Sell Breakdowns)
            </CardTitle>
            <p className="text-xs text-muted-foreground">
              Calibrated on your 4,838-trade audit: <strong>3/9 votes</strong> earned <strong>62.4% win / PF 3.04</strong>, while <strong>5+</strong> dropped to PF 1.40. Updated as of <span className="font-mono text-foreground">{data?.as_of || "—"}</span>.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2 shrink-0">
            <Button
              size="sm"
              variant="outline"
              onClick={() => load(true)}
              disabled={loading}
              className="h-8 text-xs"
            >
              {loading ? <Loader2 className="h-3.5 w-3.5 mr-1.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5 mr-1.5" />}
              Refresh
            </Button>
            <Button
              size="sm"
              onClick={handleRunForward}
              disabled={runningFwd}
              className="h-8 text-xs bg-emerald-600 hover:bg-emerald-500 text-white"
            >
              {runningFwd ? <Loader2 className="h-3.5 w-3.5 mr-1.5 animate-spin" /> : <Play className="h-3.5 w-3.5 mr-1.5" />}
              Run Lab Forward Cycle
            </Button>
            <Link href="/simulation">
              <Button size="sm" variant="outline" className="h-8 text-xs border-sky-500/40 text-sky-300">
                <FlaskConical className="h-3.5 w-3.5 mr-1.5" /> Open Lab
              </Button>
            </Link>
          </div>
        </div>

        {/* 6 Crisp Bucket Pills */}
        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2">
          {BUCKET_META.map((m) => {
            const active = bucket === m.key;
            return (
              <button
                key={m.key}
                type="button"
                onClick={() => setBucket(m.key)}
                className={`rounded-[6px] border px-3 py-2 text-left cursor-pointer focus-visible:outline-2 focus-visible:outline-ring focus-visible:outline-offset-1 ${
                  active ? m.active : `bg-background/60 hover:bg-secondary/60 ${m.tone}`
                }`}
              >
                <div className="flex items-center justify-between gap-1">
                  <span className="text-[11px] font-bold truncate">{m.label}</span>
                  <span className="font-mono text-sm font-bold tabular-nums">{countFor(m.key)}</span>
                </div>
                <div className={`text-[9px] mt-0.5 truncate ${active ? "text-white/85" : "text-muted-foreground"}`}>
                  {m.sub}
                </div>
              </button>
            );
          })}
        </div>
      </CardHeader>

      <CardContent className="pt-0">
        {loading && (
          <div className="flex items-center justify-center py-8 text-xs text-muted-foreground gap-2">
            <Loader2 className="h-4 w-4 animate-spin text-emerald-400" />
            Computing 4-level Sweet-Spot consensus across all NSE equities…
          </div>
        )}

        {!loading && rows.length === 0 && (
          <div className="rounded-lg border border-dashed border-border/60 py-6 text-center text-xs text-muted-foreground">
            No stocks currently qualify for <strong>{BUCKET_META.find((b) => b.key === bucket)?.label}</strong>.
          </div>
        )}

        {!loading && rows.length > 0 && (
          <div className="overflow-x-auto max-h-[340px] rounded-[6px] border border-border">
            <table className="w-full text-xs">
              <thead className="sticky top-0 z-10 bg-card/95 backdrop-blur border-b border-border text-muted-foreground uppercase text-[10px] tracking-[0.04em]">
                <tr>
                  <th className="px-3 py-2 text-left">Symbol</th>
                  <th className="px-3 py-2 text-left">Signal</th>
                  <th className="px-3 py-2 text-center">Votes</th>
                  <th className="px-3 py-2 text-right">Price</th>
                  <th className="px-3 py-2 text-right">SL / T1</th>
                  <th className="px-3 py-2 text-right">5D</th>
                  <th className="px-3 py-2 text-right">3M</th>
                  <th className="px-3 py-2 text-right">ADV ₹Cr</th>
                  <th className="px-3 py-2 text-left">Strategies / Basis</th>
                  <th className="px-3 py-2 text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border/40 tabular-nums">
                {rows.map((r) => {
                  const isBuy = r.signal === "STRONG BUY" || r.signal === "BUY";
                  return (
                    <tr key={r.symbol} className="hover:bg-muted/25 transition-colors">
                      <td className="px-3 py-2">
                        <Link href={`/footprint?symbol=${r.symbol}`} className="font-bold text-foreground hover:text-emerald-400">
                          {r.symbol}
                        </Link>
                        <div className="text-[10px] text-muted-foreground">{r.sector || "NSE"}</div>
                      </td>
                      <td className="px-3 py-2">
                        <Badge
                          className={`text-[10px] font-semibold ${
                            r.signal === "STRONG BUY"
                              ? "bg-emerald-500/20 text-emerald-300 border-emerald-500/40"
                              : r.signal === "BUY"
                              ? "bg-sky-500/15 text-sky-300 border-sky-500/35"
                              : r.signal === "STRONG SELL"
                              ? "bg-rose-500/25 text-rose-300 border-rose-500/45"
                              : r.signal === "SELL"
                              ? "bg-rose-500/15 text-rose-300 border-rose-500/35"
                              : "bg-amber-500/15 text-amber-300 border-amber-500/35"
                          }`}
                        >
                          {r.signal === "STRONG BUY" || r.signal === "BUY" ? (
                            <TrendingUp className="h-2.5 w-2.5 mr-1" />
                          ) : r.signal === "HOLD" ? (
                            <AlertTriangle className="h-2.5 w-2.5 mr-1" />
                          ) : (
                            <TrendingDown className="h-2.5 w-2.5 mr-1" />
                          )}
                          {r.signal}
                        </Badge>
                      </td>
                      <td className="px-3 py-2 text-center font-mono font-bold">{r.votes}/9</td>
                      <td className="px-3 py-2 text-right font-mono">₹{r.price.toFixed(2)}</td>
                      <td className="px-3 py-2 text-right font-mono text-[11px]">
                        <span className="text-rose-400">₹{r.stop_loss}</span>
                        <span className="text-muted-foreground"> / </span>
                        <span className="text-emerald-400">₹{r.target_1}</span>
                      </td>
                      <td className={`px-3 py-2 text-right font-mono ${r.ret_5d_pct >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                        {r.ret_5d_pct >= 0 ? "+" : ""}{r.ret_5d_pct.toFixed(1)}%
                      </td>
                      <td className={`px-3 py-2 text-right font-mono ${r.ret_3m_pct >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                        {r.ret_3m_pct >= 0 ? "+" : ""}{r.ret_3m_pct.toFixed(1)}%
                      </td>
                      <td className="px-3 py-2 text-right font-mono text-muted-foreground">{r.adv_cr.toFixed(1)}</td>
                      <td className="px-3 py-2 text-[11px] text-muted-foreground max-w-[260px]">
                        {r.voters.length > 0 ? r.voters.join(", ") : r.headline}
                      </td>
                      <td className="px-3 py-2 text-right">
                        {isBuy ? (
                          <Button
                            size="sm"
                            className="h-7 px-2.5 text-[11px] bg-emerald-600 hover:bg-emerald-500 text-white"
                            disabled={buyingSym === r.symbol}
                            onClick={() => handlePaperBuy(r)}
                          >
                            {buyingSym === r.symbol ? <Loader2 className="h-3 w-3 animate-spin" /> : "Paper Buy"}
                          </Button>
                        ) : (
                          <Link href={`/recommendations?symbol=${r.symbol}`}>
                            <Button size="sm" variant="outline" className="h-7 px-2 text-[10px]">
                              Inspect
                            </Button>
                          </Link>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
