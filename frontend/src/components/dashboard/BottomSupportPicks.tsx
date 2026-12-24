"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { ArrowRight, Target } from "lucide-react";
import { getSupportResistanceScan } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";

interface BottomPickItem {
  ticker: string;
  name: string;
  sector: string;
  price: number;
  chg_pct: number;
  bottom_score: number;
  bottom_support: number | null;
  dist_bottom_pct: number | null;
  range_pos_1y_pct: number;
  trade_plan?: {
    rr_ratio?: number;
    stop_loss?: number;
    target_1?: number;
  };
  metrics?: {
    rsi14?: number | null;
  };
}

interface BottomScanResponse {
  counts?: { true_bottom?: number };
  items?: BottomPickItem[];
}

export function BottomSupportPicks({ universe = "nifty100_plus_csv" }: { universe?: string }) {
  const [items, setItems] = useState<BottomPickItem[]>([]);
  const [totalCount, setTotalCount] = useState<number>(0);
  const [loaded, setLoaded] = useState<boolean>(false);

  useEffect(() => {
    let active = true;
    const ctrl = new AbortController();
    getSupportResistanceScan(
      {
        universe,
        period: "2y",
        verdict: "BOTTOM_BUY",
        sort_by: "bottom_score",
        order: "desc",
      },
      ctrl.signal,
    )
      .then((res) => {
        if (!active) return;
        const data = res as BottomScanResponse;
        setItems((data?.items || []).slice(0, 5));
        setTotalCount(data?.counts?.true_bottom ?? (data?.items || []).length);
        setLoaded(true);
      })
      .catch(() => {
        if (active) setLoaded(true);
      });
    return () => {
      active = false;
      ctrl.abort();
    };
  }, [universe]);

  return (
    <Card className="border-emerald-500/25 bg-card/90">
      <CardContent className="p-3 sm:p-4 space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 flex-wrap">
            <Target className="h-4 w-4 text-emerald-500" aria-hidden="true" />
            <h3 className="text-sm font-semibold">True Bottom Support Candidates</h3>
            <Badge variant="outline" className="text-[10px] border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300">
              {totalCount} at 1Y bottom · no mid-range/sideways
            </Badge>
          </div>
          <Link href="/recommendations?tab=sr&verdict=BOTTOM_BUY">
            <Button type="button" variant="outline" size="sm" className="h-7 text-xs gap-1">
              Full Screener <ArrowRight className="h-3 w-3" />
            </Button>
          </Link>
        </div>

        {!loaded ? (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-2" aria-busy="true">
            {[0, 1, 2, 3, 4].map((idx) => (
              <div
                key={idx}
                className="rounded-lg border border-border bg-muted/20 p-2.5 space-y-2 animate-pulse"
              >
                <div className="flex items-center justify-between">
                  <div className="h-3.5 w-16 rounded bg-muted" />
                  <div className="h-4 w-8 rounded bg-muted" />
                </div>
                <div className="flex items-center justify-between">
                  <div className="h-3.5 w-14 rounded bg-muted" />
                  <div className="h-3.5 w-10 rounded bg-muted" />
                </div>
                <div className="h-3 w-24 rounded bg-muted/80" />
              </div>
            ))}
          </div>
        ) : items.length === 0 ? (
          <p className="text-xs text-muted-foreground">
            No stocks in {universe.toUpperCase()} currently sit on a verified 1Y bottom floor without mid-range/sideways noise.
          </p>
        ) : (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-2">
            {items.map((it) => (
              <Link
                key={it.ticker}
                href={`/predictor?symbol=${encodeURIComponent(it.ticker)}`}
                className="rounded-lg border border-border bg-background/70 hover:border-emerald-500/50 hover:bg-emerald-500/[0.04] p-2.5 transition-colors space-y-1"
              >
                <div className="flex items-center justify-between gap-1">
                  <span className="font-bold text-xs">{it.ticker}</span>
                  <Badge variant="outline" className="text-[10px] px-1.5 py-0 border-emerald-500/40 text-emerald-600 dark:text-emerald-400 font-mono">
                    {Math.round(it.bottom_score)}
                  </Badge>
                </div>
                <div className="flex items-baseline justify-between font-mono text-xs tabular-nums">
                  <span className="font-semibold">₹{it.price.toLocaleString("en-IN", { maximumFractionDigits: 2 })}</span>
                  <span className={it.chg_pct >= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600 dark:text-rose-400"}>
                    {it.chg_pct >= 0 ? "+" : ""}{it.chg_pct.toFixed(1)}%
                  </span>
                </div>
                <div className="text-[10px] text-muted-foreground font-mono">
                  Floor {it.bottom_support != null ? `₹${it.bottom_support.toLocaleString("en-IN", { maximumFractionDigits: 0 })}` : "—"} (
                  {it.dist_bottom_pct != null ? `+${it.dist_bottom_pct.toFixed(1)}%` : "—"})
                </div>
                <div className="text-[10px] text-muted-foreground flex items-center justify-between">
                  <span>{it.range_pos_1y_pct.toFixed(0)}% of 1Y</span>
                  {it.trade_plan?.rr_ratio != null && <span>1:{it.trade_plan.rr_ratio.toFixed(1)} R:R</span>}
                </div>
              </Link>
            ))}
          </div>
        )}
      </CardContent>
    </Card>
  );
}
