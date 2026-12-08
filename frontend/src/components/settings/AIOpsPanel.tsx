"use client";

import { useCallback, useEffect, useState } from "react";
import { getAIOpsSummary, resetAIOpsLedger, updateAIOpsBudget } from "@/lib/api";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { errorMessage } from "@/lib/utils";
import { toast } from "sonner";
import { Cpu, RefreshCw, RotateCcw, ShieldAlert } from "lucide-react";

interface AIOpsBudget {
  limit_usd: number;
  spent_usd: number;
  remaining_usd: number;
  spent_inr: number;
  remaining_inr: number;
  used_pct: number;
  hard_stop_on_limit: boolean;
  warn_at_pct: number;
  status: "ok" | "warning" | "exhausted";
}

interface AIOpsModelRow {
  model: string;
  calls: number;
  tokens_in: number;
  tokens_out: number;
  total_tokens: number;
  cost_usd: number;
}

interface AIOpsOpRow {
  operation: string;
  calls: number;
  total_tokens: number;
  cost_usd: number;
}

interface AIOpsCallRow {
  id: number;
  provider: string;
  model: string;
  operation: string;
  ticker: string | null;
  tokens_in: number;
  tokens_out: number;
  total_tokens: number;
  cost_usd: number;
  cost_inr: number;
  latency_ms: number | null;
  status: string;
  created_at: string;
}

interface AIOpsSummaryResponse {
  budget: AIOpsBudget;
  totals: {
    total_calls: number;
    tokens_in: number;
    tokens_out: number;
    total_tokens: number;
    avg_cost_per_call_usd: number;
  };
  by_model: AIOpsModelRow[];
  by_operation: AIOpsOpRow[];
  recent_calls: AIOpsCallRow[];
}

export function AIOpsPanel() {
  const [summary, setSummary] = useState<AIOpsSummaryResponse | null>(null);
  const [limitInput, setLimitInput] = useState("30");
  const [hardStop, setHardStop] = useState(true);
  const [saving, setSaving] = useState(false);

  const loadSummary = useCallback(async () => {
    try {
      const res = (await getAIOpsSummary(100)) as AIOpsSummaryResponse;
      setSummary(res);
      setLimitInput(String(res.budget.limit_usd));
      setHardStop(res.budget.hard_stop_on_limit);
    } catch {
      /* ignore transient fetch failures */
    }
  }, []);

  useEffect(() => {
    void loadSummary();
  }, [loadSummary]);

  const handleSaveBudget = async () => {
    const parsedLimit = Number(limitInput);
    if (!Number.isFinite(parsedLimit) || parsedLimit < 0) {
      toast.error("Enter a valid USD budget limit");
      return;
    }
    setSaving(true);
    try {
      await updateAIOpsBudget({
        budget_limit_usd: parsedLimit,
        hard_stop_on_limit: hardStop,
      });
      await loadSummary();
      toast.success(`AI Ops budget updated ($${parsedLimit.toFixed(2)} USD)`);
    } catch (e) {
      toast.error(errorMessage(e, "Failed to save AI Ops budget"));
    } finally {
      setSaving(false);
    }
  };

  const handleReset = async () => {
    try {
      await resetAIOpsLedger();
      await loadSummary();
      toast.success("AI Ops ledger cleared");
    } catch (e) {
      toast.error(errorMessage(e, "Failed to reset AI Ops ledger"));
    }
  };

  const b = summary?.budget;
  const barColor =
    b?.status === "exhausted"
      ? "bg-red-500"
      : b?.status === "warning"
        ? "bg-amber-500"
        : "bg-emerald-500";

  return (
    <Card id="ai-ops" className="border-primary/25">
      <CardHeader className="pb-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <CardTitle className="text-lg flex items-center gap-2">
              <Cpu className="h-5 w-5 text-primary" />
              AI Ops &amp; USD Budget Tracker
              {b && (
                <Badge
                  variant="outline"
                  className={
                    b.status === "exhausted"
                      ? "border-red-500/40 text-red-500"
                      : b.status === "warning"
                        ? "border-amber-500/40 text-amber-500"
                        : "border-emerald-500/40 text-emerald-500"
                  }
                >
                  ${b.remaining_usd.toFixed(4)} left of ${b.limit_usd.toFixed(2)} USD
                </Badge>
              )}
            </CardTitle>
            <CardDescription>
              Tracks exact tokens and USD cost per Gemini call, plus remaining pending balance under your ${b?.limit_usd.toFixed(2) ?? "30.00"} spending cap.
            </CardDescription>
          </div>
          <div className="flex items-center gap-1.5">
            <Button type="button" size="sm" variant="outline" className="h-8 gap-1 text-xs" onClick={() => void loadSummary()}>
              <RefreshCw className="h-3 w-3" />
              Refresh
            </Button>
            <Button type="button" size="sm" variant="ghost" className="h-8 gap-1 text-xs text-muted-foreground" onClick={() => void handleReset()}>
              <RotateCcw className="h-3 w-3" />
              Reset Ledger
            </Button>
          </div>
        </div>
      </CardHeader>

      <CardContent className="space-y-4">
        {summary && b && (
          <>
            {/* Budget Cards & Progress Bar */}
            <div className="space-y-2">
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5 text-xs">
                <div className="rounded-md border border-border p-2.5">
                  <p className="text-muted-foreground">Pending / Remaining</p>
                  <p className={`text-base font-bold tabular-nums ${b.status === "exhausted" ? "text-red-500" : "text-emerald-500"}`}>
                    ${b.remaining_usd.toFixed(4)}
                  </p>
                  <p className="text-[11px] text-muted-foreground">≈ ₹{b.remaining_inr.toLocaleString("en-IN")}</p>
                </div>
                <div className="rounded-md border border-border p-2.5">
                  <p className="text-muted-foreground">Total Spent</p>
                  <p className="text-base font-bold tabular-nums">${b.spent_usd.toFixed(4)}</p>
                  <p className="text-[11px] text-muted-foreground">≈ ₹{b.spent_inr.toLocaleString("en-IN")} ({b.used_pct}%)</p>
                </div>
                <div className="rounded-md border border-border p-2.5">
                  <p className="text-muted-foreground">LLM Calls / Avg Cost</p>
                  <p className="text-base font-bold tabular-nums">{summary.totals.total_calls} calls</p>
                  <p className="text-[11px] text-muted-foreground">
                    ${summary.totals.avg_cost_per_call_usd.toFixed(5)} / call
                  </p>
                </div>
                <div className="rounded-md border border-border p-2.5">
                  <p className="text-muted-foreground">Tokens (In / Out)</p>
                  <p className="text-base font-bold tabular-nums">{summary.totals.total_tokens.toLocaleString()}</p>
                  <p className="text-[11px] text-muted-foreground">
                    {summary.totals.tokens_in.toLocaleString()} in · {summary.totals.tokens_out.toLocaleString()} out
                  </p>
                </div>
              </div>

              <div className="h-2 w-full rounded-full bg-secondary overflow-hidden">
                <div
                  className={`h-full transition-all ${barColor}`}
                  style={{ width: `${Math.min(100, b.used_pct)}%` }}
                />
              </div>
            </div>

            {/* Budget Guardrail Controls */}
            <div className="flex flex-wrap items-end gap-3 rounded-md border border-border bg-muted/20 p-3 text-xs">
              <div>
                <label className="text-muted-foreground block mb-1">USD Spending Limit ($)</label>
                <Input
                  type="number"
                  min={0}
                  step="1"
                  value={limitInput}
                  onChange={(e) => setLimitInput(e.target.value)}
                  className="h-8 w-28 text-xs"
                />
              </div>
              <label className="inline-flex items-center gap-2 h-8 cursor-pointer">
                <input
                  type="checkbox"
                  checked={hardStop}
                  onChange={(e) => setHardStop(e.target.checked)}
                />
                <span className="inline-flex items-center gap-1">
                  <ShieldAlert className="h-3.5 w-3.5 text-amber-500" />
                  Hard-stop Gemini calls once limit is reached
                </span>
              </label>
              <Button type="button" size="sm" className="h-8 text-xs ml-auto" onClick={() => void handleSaveBudget()} disabled={saving}>
                {saving ? "Saving…" : "Save Budget Cap"}
              </Button>
            </div>

            {/* Breakdown by Model */}
            {summary.by_model.length > 0 && (
              <div>
                <p className="text-xs font-semibold mb-1.5">Spend by Model</p>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead className="text-xs">Model</TableHead>
                      <TableHead className="text-xs text-right">Calls</TableHead>
                      <TableHead className="text-xs text-right">Input Tokens</TableHead>
                      <TableHead className="text-xs text-right">Output Tokens</TableHead>
                      <TableHead className="text-xs text-right">Total Cost (USD)</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {summary.by_model.map((m) => (
                      <TableRow key={m.model}>
                        <TableCell className="text-xs font-mono">{m.model}</TableCell>
                        <TableCell className="text-xs text-right tabular-nums">{m.calls}</TableCell>
                        <TableCell className="text-xs text-right tabular-nums">{m.tokens_in.toLocaleString()}</TableCell>
                        <TableCell className="text-xs text-right tabular-nums">{m.tokens_out.toLocaleString()}</TableCell>
                        <TableCell className="text-xs text-right font-semibold tabular-nums">${m.cost_usd.toFixed(6)}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            )}

            {/* Per-Call Audit Ledger */}
            <div>
              <p className="text-xs font-semibold mb-1.5">Per-Call Cost Log (latest {summary.recent_calls.length} calls)</p>
              {summary.recent_calls.length === 0 ? (
                <p className="text-xs text-muted-foreground rounded-md border border-dashed border-border p-4 text-center">
                  No Gemini LLM calls logged yet. Scanners, Top Picks, Technicals, and Forward Tests run at $0.0000 (₹0 AI).
                </p>
              ) : (
                <ScrollArea className="h-[240px] rounded-md border border-border">
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead className="text-xs">Time (UTC)</TableHead>
                        <TableHead className="text-xs">Operation</TableHead>
                        <TableHead className="text-xs">Ticker</TableHead>
                        <TableHead className="text-xs">Model</TableHead>
                        <TableHead className="text-xs text-right">Tokens (In/Out)</TableHead>
                        <TableHead className="text-xs text-right">Cost Used</TableHead>
                        <TableHead className="text-xs text-right">Latency</TableHead>
                        <TableHead className="text-xs">Status</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {summary.recent_calls.map((c) => (
                        <TableRow key={c.id}>
                          <TableCell className="text-[11px] text-muted-foreground">{c.created_at}</TableCell>
                          <TableCell className="text-xs">{c.operation}</TableCell>
                          <TableCell className="text-xs font-medium">{c.ticker || "-"}</TableCell>
                          <TableCell className="text-[11px] font-mono">{c.model}</TableCell>
                          <TableCell className="text-xs text-right tabular-nums">
                            {c.tokens_in.toLocaleString()} / {c.tokens_out.toLocaleString()}
                          </TableCell>
                          <TableCell className="text-xs text-right font-semibold tabular-nums">
                            ${c.cost_usd.toFixed(6)}
                          </TableCell>
                          <TableCell className="text-xs text-right tabular-nums">
                            {c.latency_ms !== null ? `${Math.round(c.latency_ms)}ms` : "-"}
                          </TableCell>
                          <TableCell className="text-xs">
                            <Badge variant="outline" className="text-[10px]">
                              {c.status}
                            </Badge>
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </ScrollArea>
              )}
            </div>
          </>
        )}
      </CardContent>
    </Card>
  );
}
