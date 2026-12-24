"use client";

import { useCallback, useEffect, useState } from "react";
import { getAIOpsSummary, resetAIOpsLedger, updateAIOpsBudget } from "@/lib/api";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { errorMessage, formatISTDateTime } from "@/lib/utils";
import { toast } from "sonner";
import { AlertCircle, Cpu, Loader2, RefreshCw, RotateCcw, ShieldAlert } from "lucide-react";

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
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [limitInput, setLimitInput] = useState("30");
  const [hardStop, setHardStop] = useState(true);
  const [saving, setSaving] = useState(false);
  const [resetting, setResetting] = useState(false);

  const loadSummary = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const res = (await getAIOpsSummary(100)) as AIOpsSummaryResponse;
      setSummary(res);
      setLimitInput(String(res.budget.limit_usd));
      setHardStop(res.budget.hard_stop_on_limit);
    } catch (e) {
      setLoadError(errorMessage(e, "Failed to load AI Ops summary"));
    } finally {
      setLoading(false);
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
      toast.success(
        parsedLimit === 0 && hardStop
          ? "AI Ops cap set to $0.00 — all paid LLM calls will be blocked"
          : `AI Ops budget updated ($${parsedLimit.toFixed(2)} USD)`,
      );
    } catch (e) {
      toast.error(errorMessage(e, "Failed to save AI Ops budget"));
    } finally {
      setSaving(false);
    }
  };

  const handleReset = async () => {
    if (!window.confirm("Clear all AI Ops call history and monthly cost ledger entries?")) return;
    setResetting(true);
    try {
      await resetAIOpsLedger();
      await loadSummary();
      toast.success("AI Ops ledger cleared");
    } catch (e) {
      toast.error(errorMessage(e, "Failed to reset AI Ops ledger"));
    } finally {
      setResetting(false);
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
      <CardHeader className="pb-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <CardTitle className="text-base flex flex-wrap items-center gap-2">
              <Cpu className="h-4 w-4 text-primary" />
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
                  ${b.remaining_usd.toFixed(2)} / ${b.limit_usd.toFixed(2)} left
                </Badge>
              )}
            </CardTitle>
            <CardDescription className="text-xs">
              Per-call Gemini token &amp; USD spend ledger with automatic spending cap.
            </CardDescription>
          </div>
          <div className="flex items-center gap-1.5">
            <Button type="button" size="sm" variant="outline" className="h-7 gap-1 text-xs" onClick={() => void loadSummary()} disabled={loading}>
              <RefreshCw className={`h-3 w-3 ${loading ? "animate-spin" : ""}`} />
              Refresh
            </Button>
            <Button type="button" size="sm" variant="ghost" className="h-7 gap-1 text-xs text-muted-foreground" onClick={() => void handleReset()} disabled={resetting || loading}>
              {resetting ? <Loader2 className="h-3 w-3 animate-spin" /> : <RotateCcw className="h-3 w-3" />}
              Reset
            </Button>
          </div>
        </div>
      </CardHeader>

      <CardContent className="space-y-3">
        {loading && !summary && (
          <div className="py-6 flex items-center justify-center gap-2 text-xs text-muted-foreground">
            <Loader2 className="h-4 w-4 animate-spin" />
            Loading AI Ops ledger...
          </div>
        )}
        {loadError && !summary && (
          <div className="rounded-md border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-rose-700 dark:text-rose-300 flex flex-wrap items-center justify-between gap-2">
            <span className="flex items-center gap-1.5">
              <AlertCircle className="h-4 w-4 shrink-0" />
              {loadError}
            </span>
            <Button size="sm" variant="outline" className="h-7 text-xs" onClick={() => void loadSummary()}>
              Retry
            </Button>
          </div>
        )}
        {loadError && summary && (
          <div className="rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-700 dark:text-amber-300 flex flex-wrap items-center justify-between gap-2">
            <span>Showing stale ledger — {loadError}</span>
            <Button size="sm" variant="outline" className="h-6 px-2 text-[11px]" onClick={() => void loadSummary()}>
              Retry
            </Button>
          </div>
        )}
        {summary && b && (
          <>
            {/* Budget Cards & Progress Bar */}
            <div className="space-y-2">
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs">
                <div className="rounded-md border border-border px-2.5 py-2">
                  <p className="text-[11px] text-muted-foreground">Remaining</p>
                  <p className={`text-sm font-bold tabular-nums ${b.status === "exhausted" ? "text-red-500" : "text-emerald-500"}`}>
                    ${b.remaining_usd.toFixed(4)}
                  </p>
                  <p className="text-[11px] text-muted-foreground">≈ ₹{b.remaining_inr.toLocaleString("en-IN")}</p>
                </div>
                <div className="rounded-md border border-border px-2.5 py-2">
                  <p className="text-[11px] text-muted-foreground">Spent</p>
                  <p className="text-sm font-bold tabular-nums">${b.spent_usd.toFixed(4)}</p>
                  <p className="text-[11px] text-muted-foreground">≈ ₹{b.spent_inr.toLocaleString("en-IN")} ({b.used_pct}%)</p>
                </div>
                <div className="rounded-md border border-border px-2.5 py-2">
                  <p className="text-[11px] text-muted-foreground">Calls / Avg</p>
                  <p className="text-sm font-bold tabular-nums">
                    {summary.totals.total_calls} {summary.totals.total_calls === 1 ? "call" : "calls"}
                  </p>
                  <p className="text-[11px] text-muted-foreground">
                    ${summary.totals.avg_cost_per_call_usd.toFixed(5)} / call
                  </p>
                </div>
                <div className="rounded-md border border-border px-2.5 py-2">
                  <p className="text-[11px] text-muted-foreground">Tokens (In / Out)</p>
                  <p className="text-sm font-bold tabular-nums">{summary.totals.total_tokens.toLocaleString()}</p>
                  <p className="text-[11px] text-muted-foreground">
                    {summary.totals.tokens_in.toLocaleString()} / {summary.totals.tokens_out.toLocaleString()}
                  </p>
                </div>
              </div>

              <div className="h-1.5 w-full rounded-full bg-secondary overflow-hidden">
                <div
                  className={`h-full transition-all ${barColor}`}
                  style={{ width: `${Math.min(100, b.used_pct)}%` }}
                />
              </div>
            </div>

            {/* Budget Guardrail Controls */}
            <div className="flex flex-wrap items-center gap-3 rounded-md border border-border bg-muted/20 px-3 py-2 text-xs">
              <div className="flex items-center gap-2">
                <label className="text-muted-foreground whitespace-nowrap">Budget Cap ($)</label>
                <Input
                  type="number"
                  min={0}
                  step="1"
                  value={limitInput}
                  onChange={(e) => setLimitInput(e.target.value)}
                  className="h-7 w-24 text-xs"
                />
              </div>
              <label className="inline-flex items-center gap-1.5 cursor-pointer">
                <input
                  type="checkbox"
                  checked={hardStop}
                  onChange={(e) => setHardStop(e.target.checked)}
                />
                <span className="inline-flex items-center gap-1">
                  <ShieldAlert className="h-3.5 w-3.5 text-amber-500" />
                  Hard-stop at limit
                </span>
              </label>
              <Button type="button" size="sm" className="h-7 text-xs ml-auto" onClick={() => void handleSaveBudget()} disabled={saving}>
                {saving ? "Saving…" : "Save Cap"}
              </Button>
            </div>
            {Number(limitInput) === 0 && hardStop && (
              <p className="text-[11px] text-amber-700 dark:text-amber-300">
                Warning: $0.00 cap with hard-stop enabled will block all paid LLM calls.
              </p>
            )}

            {/* Breakdown by Model */}
            {summary.by_model.length > 0 && (
              <div>
                <p className="text-xs font-semibold mb-1">Spend by Model</p>
                <div className="overflow-x-auto rounded-md border border-border">
                  <Table className="min-w-[460px]">
                    <TableHeader className="sticky top-0 z-10 bg-card">
                      <TableRow>
                        <TableHead className="h-8 text-xs">Model</TableHead>
                        <TableHead className="h-8 text-xs text-right">Calls</TableHead>
                        <TableHead className="h-8 text-xs text-right">Input</TableHead>
                        <TableHead className="h-8 text-xs text-right">Output</TableHead>
                        <TableHead className="h-8 text-xs text-right">Cost (USD)</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {summary.by_model.map((m) => (
                        <TableRow key={m.model}>
                          <TableCell className="py-1.5 text-xs font-mono">{m.model}</TableCell>
                          <TableCell className="py-1.5 text-xs text-right tabular-nums">{m.calls}</TableCell>
                          <TableCell className="py-1.5 text-xs text-right tabular-nums">{m.tokens_in.toLocaleString()}</TableCell>
                          <TableCell className="py-1.5 text-xs text-right tabular-nums">{m.tokens_out.toLocaleString()}</TableCell>
                          <TableCell className="py-1.5 text-xs text-right font-semibold tabular-nums">${m.cost_usd.toFixed(6)}</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </div>
              </div>
            )}

            {/* Per-Call Audit Ledger */}
            {summary.recent_calls.length === 0 ? (
              <p className="text-xs text-muted-foreground rounded-md border border-dashed border-border px-3 py-2 text-center">
                No LLM calls logged yet — scanners, Top Picks, Technicals, and Forward Tests run at $0.0000.
              </p>
            ) : (
              <div>
                <p className="text-xs font-semibold mb-1">Recent Calls ({summary.recent_calls.length})</p>
                <div className="max-h-[260px] overflow-auto rounded-md border border-border">
                  <Table className="min-w-[680px]">
                    <TableHeader className="sticky top-0 z-10 bg-card">
                      <TableRow>
                        <TableHead className="h-8 text-xs">Time (IST)</TableHead>
                        <TableHead className="h-8 text-xs">Operation</TableHead>
                        <TableHead className="h-8 text-xs">Ticker</TableHead>
                        <TableHead className="h-8 text-xs">Model</TableHead>
                        <TableHead className="h-8 text-xs text-right">Tokens</TableHead>
                        <TableHead className="h-8 text-xs text-right">Cost</TableHead>
                        <TableHead className="h-8 text-xs text-right">Latency</TableHead>
                        <TableHead className="h-8 text-xs">Status</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {summary.recent_calls.map((c) => (
                        <TableRow key={c.id}>
                          <TableCell className="py-1.5 text-[11px] text-muted-foreground">{formatISTDateTime(c.created_at)}</TableCell>
                          <TableCell className="py-1.5 text-xs">{c.operation}</TableCell>
                          <TableCell className="py-1.5 text-xs font-medium">{c.ticker || "-"}</TableCell>
                          <TableCell className="py-1.5 text-[11px] font-mono">{c.model}</TableCell>
                          <TableCell className="py-1.5 text-xs text-right tabular-nums">
                            {c.tokens_in.toLocaleString()} / {c.tokens_out.toLocaleString()}
                          </TableCell>
                          <TableCell className="py-1.5 text-xs text-right font-semibold tabular-nums">
                            ${c.cost_usd.toFixed(6)}
                          </TableCell>
                          <TableCell className="py-1.5 text-xs text-right tabular-nums">
                            {c.latency_ms != null ? `${Math.round(c.latency_ms)}ms` : "-"}
                          </TableCell>
                          <TableCell className="py-1.5 text-xs">
                            <Badge variant="outline" className="text-[10px]">
                              {c.status}
                            </Badge>
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </div>
              </div>
            )}
          </>
        )}
      </CardContent>
    </Card>
  );
}
