"use client";

import { useState } from "react";
import dynamic from "next/dynamic";
import Link from "next/link";
import { openPaperTrade } from "@/lib/api";
import {
  DecisionVerdictBadge,
  type DecisionItem,
} from "@/components/decision/DecisionVerdictBadge";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button, buttonVariants } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { toast } from "sonner";
import { errorMessage } from "@/lib/utils";
import {
  AlertTriangle,
  CheckCircle2,
  ExternalLink,
  FlaskConical,
  Loader2,
  MinusCircle,
  XCircle,
} from "lucide-react";

const InteractiveStockChart = dynamic(
  () => import("@/components/charts/InteractiveStockChart").then((m) => m.InteractiveStockChart),
  { ssr: false, loading: () => <div className="h-[340px] animate-pulse rounded bg-muted/30" /> },
);

function fmtInr(v: number | null | undefined, digits = 0): string {
  if (v == null || !Number.isFinite(v)) return "—";
  return `₹${v.toLocaleString("en-IN", { maximumFractionDigits: digits })}`;
}

export function DecisionSheetModal({
  item,
  budget,
  onClose,
}: {
  item: DecisionItem | null;
  budget: number;
  onClose: () => void;
}) {
  const [busyPaper, setBusyPaper] = useState(false);

  const handlePaperTrade = async () => {
    if (!item) return;
    const isBuy = item.action === "STRONG_BUY" || item.action === "BUY" || item.action === "WAIT_PULLBACK";
    const isSell = item.action === "SELL";
    if (!isBuy && !isSell) {
      toast.info(`Skipped ${item.ticker}: Desk verdict is ${item.action_label}`);
      return;
    }
    setBusyPaper(true);
    try {
      const tp = item.trade_plan;
      await openPaperTrade({
        ticker: item.ticker,
        source: "decision_desk",
        strategy: `Decision Desk (${item.action_label})`,
        signal: item.action === "STRONG_BUY" ? "STRONG BUY" : isBuy ? "BUY" : "SELL",
        timeframe: "1d",
        quantity: tp.qty_for_budget > 0 ? tp.qty_for_budget : undefined,
        capital_inr: tp.qty_for_budget > 0 ? undefined : budget,
        stop_loss: tp.stop_loss ?? undefined,
        target_1: tp.target_1 ?? undefined,
        target_2: tp.target_2 ?? undefined,
        success_probability: item.conviction_pct,
        notes: item.summary,
      });
      toast.success(`Opened Paper Trade: ${item.ticker} (${item.action_label})`);
    } catch (e) {
      toast.error(errorMessage(e, "Failed to open paper trade"));
    } finally {
      setBusyPaper(false);
    }
  };

  return (
    <Dialog open={item !== null} onOpenChange={(open) => { if (!open) onClose(); }}>
      <DialogContent className="w-[95vw] max-w-4xl max-h-[92vh] overflow-y-auto">
        {item && (
          <>
            <DialogHeader>
              <div className="flex flex-wrap items-center justify-between gap-2 pr-6">
                <DialogTitle className="flex flex-wrap items-center gap-2 font-mono text-base sm:text-lg">
                  <span>{item.ticker}</span>
                  <span className="text-sm font-normal text-foreground tabular-nums">
                    {fmtInr(item.price, 2)}
                  </span>
                  {item.change_pct != null && (
                    <span
                      className={`text-xs tabular-nums ${
                        item.change_pct >= 0
                          ? "text-emerald-600 dark:text-emerald-400"
                          : "text-rose-600 dark:text-rose-400"
                      }`}
                    >
                      {item.change_pct >= 0 ? "+" : ""}
                      {item.change_pct.toFixed(2)}%
                    </span>
                  )}
                  <DecisionVerdictBadge
                    action={item.action}
                    label={item.action_label}
                    conviction={item.conviction_pct}
                  />
                  {item.holding && (
                    <DecisionVerdictBadge
                      action={item.holding.holding_action}
                      label={`YOU OWN · ${item.holding.holding_action}`}
                    />
                  )}
                </DialogTitle>
                <Badge variant="outline" className="font-mono text-[10px]">
                  {item.gates_passed}/{item.gates_total} GATES
                </Badge>
              </div>
              <DialogDescription className="text-xs leading-relaxed">
                {item.sector ? `${item.sector} · ` : ""}
                {item.summary}
              </DialogDescription>
            </DialogHeader>

            <div className="space-y-3.5 text-xs">
              {/* 4-Gate Checklist */}
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2">
                {item.gates.map((g) => (
                  <div
                    key={g.id}
                    className={`rounded-md border p-2.5 ${
                      g.passed
                        ? "border-emerald-500/35 bg-emerald-500/5"
                        : "border-rose-500/35 bg-rose-500/5"
                    }`}
                  >
                    <div className="flex items-center gap-1.5 font-semibold">
                      {g.passed ? (
                        <CheckCircle2 className="h-3.5 w-3.5 text-emerald-500 shrink-0" />
                      ) : (
                        <XCircle className="h-3.5 w-3.5 text-rose-500 shrink-0" />
                      )}
                      <span>{g.label}</span>
                    </div>
                    <p className="text-[11px] text-muted-foreground mt-1 leading-snug">
                      {g.detail}
                    </p>
                  </div>
                ))}
              </div>

              {/* 3 Independent Family Votes */}
              <div className="rounded-md border border-border overflow-hidden">
                <div className="px-3 py-1.5 bg-muted/40 border-b border-border font-mono text-[10px] uppercase tracking-wider text-muted-foreground">
                  Why the Verdict Is {item.action_label} — 3 Independent Families
                </div>
                <div className="divide-y divide-border/60">
                  {item.families.map((f) => (
                    <div
                      key={f.id}
                      className="px-3 py-2 flex flex-wrap items-center justify-between gap-2"
                    >
                      <div className="flex items-center gap-2 min-w-[180px]">
                        {f.vote === "BULL" ? (
                          <CheckCircle2 className="h-3.5 w-3.5 text-emerald-500 shrink-0" />
                        ) : f.vote === "BEAR" ? (
                          <AlertTriangle className="h-3.5 w-3.5 text-rose-500 shrink-0" />
                        ) : (
                          <MinusCircle className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
                        )}
                        <span className="font-semibold">{f.name}</span>
                      </div>
                      <span className="text-[11px] text-muted-foreground flex-1 min-w-[180px]">
                        {f.reason}
                      </span>
                      <DecisionVerdictBadge
                        action={f.vote === "BULL" ? "BUY" : f.vote === "BEAR" ? "SELL" : "WAIT"}
                        label={f.vote}
                      />
                    </div>
                  ))}
                </div>
              </div>

              {/* Single Execution Plan */}
              <div className="rounded-[6px] border border-border bg-background/50 p-3">
                <div className="grid grid-cols-2 sm:grid-cols-4 md:grid-cols-7 gap-x-3 gap-y-2.5 tabular-nums">
                  <div className="min-w-0">
                    <p className="text-[10.5px] text-muted-foreground uppercase">Entry</p>
                    <p className="text-[13px] font-bold whitespace-nowrap">{fmtInr(item.trade_plan.entry, 2)}</p>
                  </div>
                  <div className="min-w-0">
                    <p className="text-[10.5px] text-muted-foreground uppercase">Hard SL</p>
                    <p className="text-[13px] font-bold text-rose-500 whitespace-nowrap">
                      {fmtInr(item.trade_plan.stop_loss, 2)}
                    </p>
                  </div>
                  <div className="min-w-0">
                    <p className="text-[10.5px] text-muted-foreground uppercase">Target 1</p>
                    <p className="text-[13px] font-bold text-emerald-500 whitespace-nowrap">
                      {fmtInr(item.trade_plan.target_1, 2)}
                    </p>
                  </div>
                  <div className="min-w-0">
                    <p className="text-[10.5px] text-muted-foreground uppercase">Target 2</p>
                    <p className="text-[13px] font-bold text-emerald-500 whitespace-nowrap">
                      {fmtInr(item.trade_plan.target_2, 2)}
                    </p>
                  </div>
                  <div className="min-w-0">
                    <p className="text-[10.5px] text-muted-foreground uppercase">R : R</p>
                    <p className="text-[13px] font-bold whitespace-nowrap">
                      {item.trade_plan.rr_ratio != null ? `1:${item.trade_plan.rr_ratio.toFixed(2)}` : "—"}
                    </p>
                  </div>
                  <div className="min-w-0">
                    <p className="text-[10.5px] text-muted-foreground uppercase truncate">Qty ({fmtInr(budget)})</p>
                    <p className="text-[13px] font-bold whitespace-nowrap">{item.trade_plan.qty_for_budget || "—"}</p>
                  </div>
                  <div className="min-w-0">
                    <p className="text-[10.5px] text-muted-foreground uppercase">Max Risk</p>
                    <p className="text-[13px] font-bold text-rose-500 whitespace-nowrap">
                      {fmtInr(item.trade_plan.max_risk_inr)}
                    </p>
                  </div>
                </div>
                {item.holding && (
                  <p className="mt-2 pt-2 border-t border-border/60 text-[11px]">
                    <strong>Your Holding ({item.holding.source}):</strong> {item.holding.quantity} sh @{" "}
                    {fmtInr(item.holding.average_price, 2)} · P&amp;L{" "}
                    <span
                      className={
                        (item.holding.pnl ?? 0) >= 0
                          ? "text-emerald-600 dark:text-emerald-400 font-semibold"
                          : "text-rose-600 dark:text-rose-400 font-semibold"
                      }
                    >
                      {fmtInr(item.holding.pnl)}{" "}
                      {item.holding.pnl_pct != null ? `(${item.holding.pnl_pct.toFixed(1)}%)` : ""}
                    </span>{" "}
                    — {item.holding.holding_reason}
                  </p>
                )}
              </div>

              {/* Action Buttons */}
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    size="sm"
                    onClick={() => void handlePaperTrade()}
                    disabled={busyPaper || !["STRONG_BUY", "BUY", "WAIT_PULLBACK", "SELL"].includes(item.action)}
                    className="h-8 text-xs gap-1.5"
                  >
                    {busyPaper ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <FlaskConical className="h-3.5 w-3.5" />}
                    Paper Trade Plan
                  </Button>
                  <Link
                    href={`/predictor?symbol=${encodeURIComponent(item.ticker)}`}
                    className={buttonVariants({ variant: "outline", size: "sm", className: "h-8 text-xs gap-1" })}
                  >
                    6-Model Proof <ExternalLink className="h-3 w-3" />
                  </Link>
                  <Link
                    href={`/analysis?ticker=${encodeURIComponent(item.ticker)}`}
                    className={buttonVariants({ variant: "outline", size: "sm", className: "h-8 text-xs gap-1" })}
                  >
                    Deep AI Debate <ExternalLink className="h-3 w-3" />
                  </Link>
                </div>
                {item.holding && (
                  <Link
                    href="/equity-portfolio-analysis"
                    className={buttonVariants({ variant: "ghost", size: "sm", className: "h-8 text-xs" })}
                  >
                    Manage Holding →
                  </Link>
                )}
              </div>

              {/* Embedded Live Chart with Canonical Entry / SL / T1 / T2 Lines */}
              <div className="rounded-md border border-border overflow-hidden">
                <InteractiveStockChart
                  symbol={item.ticker}
                  defaultInterval="1d"
                  embedded
                  tradePlanLines={{
                    entry: item.trade_plan.entry,
                    stopLoss: item.trade_plan.stop_loss,
                    target1: item.trade_plan.target_1,
                    target2: item.trade_plan.target_2,
                  }}
                />
              </div>
            </div>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}
