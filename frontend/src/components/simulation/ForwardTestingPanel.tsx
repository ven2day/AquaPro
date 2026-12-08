"use client";

import { useCallback, useEffect, useState } from "react";
import {
  closeForwardTestTrade,
  getForwardTestStatus,
  resetForwardTestLedger,
  runForwardTestNow,
  updateForwardTestConfig,
} from "@/lib/api";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { ScrollArea } from "@/components/ui/scroll-area";
import { UniversePicker } from "@/components/UniversePicker";
import { STRATEGY_NAMES, type PerformanceAllResponse } from "@/components/simulation/StrategyPerformancePanel";
import { Loader2, Play, RotateCcw, ShieldCheck } from "lucide-react";
import { toast } from "sonner";
import { errorMessage } from "@/lib/utils";

interface ForwardTestConfig {
  enabled: boolean;
  universe: string;
  strategies: string[];
  hold_days: number;
  stop_loss_pct: number;
  target_pct: number;
  slippage_pct: number;
  max_open_trades: number;
  capital_per_trade: number;
  mirror_to_paper_trades: boolean;
  strict_paper_only: boolean;
}

interface ForwardScorecardEntry {
  strategy: string;
  label: string;
  total_trades: number;
  open_trades: number;
  closed_trades: number;
  wins: number;
  losses: number;
  win_rate: number;
  avg_net_return: number;
  avg_gross_return: number;
  net_pnl_inr: number;
  unrealized_pnl_inr: number;
  profit_factor: number;
  max_drawdown_pct: number;
}

interface ForwardTradeRow {
  id: number;
  strategy: string;
  universe: string;
  ticker: string;
  direction: "LONG" | "SHORT";
  signal_date: string;
  entry_price: number;
  current_price: number | null;
  exit_price: number | null;
  stop_loss_price: number;
  target_price: number;
  quantity: number;
  hold_days_target: number;
  trading_days_held: number;
  net_pnl_pct: number;
  net_pnl_inr: number;
  regime_at_entry: string | null;
  exit_reason: string | null;
  status: "open" | "closed";
}

interface ForwardTestStatusResponse {
  config: ForwardTestConfig;
  runtime: {
    last_run_at_ist?: string;
    signals_detected?: number;
    opened_count?: number;
    closed_count?: number;
  };
  overall: {
    total_trades: number;
    open_trades: number;
    closed_trades: number;
    win_rate: number;
    realized_pnl_inr: number;
    unrealized_pnl_inr: number;
    max_drawdown_pct: number;
  };
  scorecard: Record<string, ForwardScorecardEntry>;
  trades: ForwardTradeRow[];
}

interface ForwardTestingPanelProps {
  backtestResults?: PerformanceAllResponse | null;
  fallbackUniverse?: string;
}

export function ForwardTestingPanel({ backtestResults, fallbackUniverse = "nifty50" }: ForwardTestingPanelProps) {
  const [forwardData, setForwardData] = useState<ForwardTestStatusResponse | null>(null);
  const [ftDraft, setFtDraft] = useState<ForwardTestConfig | null>(null);
  const [ftRunning, setFtRunning] = useState(false);
  const [ftSaving, setFtSaving] = useState(false);

  const loadForwardStatus = useCallback(async () => {
    try {
      const res = (await getForwardTestStatus(100)) as ForwardTestStatusResponse;
      setForwardData(res);
      setFtDraft(res.config);
    } catch {
      /* ignore initial offline errors */
    }
  }, []);

  useEffect(() => {
    void loadForwardStatus();
  }, [loadForwardStatus]);

  const handleToggleAutoForward = async () => {
    if (!ftDraft) return;
    const nextEnabled = !ftDraft.enabled;
    setFtSaving(true);
    try {
      const res = (await updateForwardTestConfig({ ...ftDraft, enabled: nextEnabled })) as {
        config: ForwardTestConfig;
      };
      setFtDraft(res.config);
      await loadForwardStatus();
      toast.success(
        nextEnabled
          ? "Forward Auto-Paper ON (runs automatically during live NSE hours, ₹0 AI)"
          : "Forward Auto-Paper paused",
      );
    } catch (e) {
      toast.error(errorMessage(e, "Failed to update forward test config"));
    } finally {
      setFtSaving(false);
    }
  };

  const handleSaveForwardConfig = async () => {
    if (!ftDraft) return;
    setFtSaving(true);
    try {
      const res = (await updateForwardTestConfig(ftDraft as unknown as Record<string, unknown>)) as {
        config: ForwardTestConfig;
      };
      setFtDraft(res.config);
      await loadForwardStatus();
      toast.success("Forward-testing rules saved");
    } catch (e) {
      toast.error(errorMessage(e, "Failed to save forward config"));
    } finally {
      setFtSaving(false);
    }
  };

  const handleRunForwardCycle = async () => {
    setFtRunning(true);
    try {
      if (ftDraft) {
        await updateForwardTestConfig(ftDraft as unknown as Record<string, unknown>);
      }
      const res = (await runForwardTestNow(ftDraft?.universe || fallbackUniverse, false)) as {
        opened_count: number;
        closed_count: number;
        signals_detected: number;
      };
      await loadForwardStatus();
      toast.success(
        `Forward cycle complete: ${res.opened_count} opened, ${res.closed_count} closed (${res.signals_detected} signals checked)`,
      );
    } catch (e) {
      toast.error(errorMessage(e, "Failed to run forward test cycle"));
    } finally {
      setFtRunning(false);
    }
  };

  const handleCloseForwardTrade = async (id: number, ticker: string) => {
    try {
      await closeForwardTestTrade(id);
      await loadForwardStatus();
      toast.success(`Closed virtual position ${ticker}`);
    } catch (e) {
      toast.error(errorMessage(e, "Failed to close trade"));
    }
  };

  const handleResetForward = async () => {
    if (!confirm("Clear the forward-test paper ledger?")) return;
    try {
      await resetForwardTestLedger();
      await loadForwardStatus();
      toast.success("Forward-test paper ledger cleared");
    } catch (e) {
      toast.error(errorMessage(e, "Failed to reset ledger"));
    }
  };

  const toggleStrategyInDraft = (key: string) => {
    if (!ftDraft) return;
    const exists = ftDraft.strategies.includes(key);
    const next = exists
      ? ftDraft.strategies.filter((s) => s !== key)
      : [...ftDraft.strategies, key];
    if (next.length === 0) return;
    setFtDraft({ ...ftDraft, strategies: next });
  };

  return (
    <Card className="border-emerald-500/30">
      <CardHeader className="pb-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <CardTitle className="text-lg flex items-center gap-2">
              <ShieldCheck className="h-5 w-5 text-emerald-500" />
              Live Forward Testing & Auto-Paper Mode
              <Badge variant="outline" className="text-[11px] border-emerald-500/40 text-emerald-500">
                Paper Only · ₹0 AI
              </Badge>
            </CardTitle>
            <p className="text-xs text-muted-foreground mt-1">
              Tests past rules out-of-sample on live DhanHQ bars with realistic 0.15% round-trip slippage, SL/Target caps, and max concurrent positions.
            </p>
          </div>
          <div className="flex items-center gap-2">
            {ftDraft && (
              <Button
                type="button"
                size="sm"
                variant={ftDraft.enabled ? "default" : "outline"}
                onClick={() => void handleToggleAutoForward()}
                disabled={ftSaving}
              >
                {ftDraft.enabled ? "Auto-Loop: ON" : "Auto-Loop: OFF"}
              </Button>
            )}
            <Button
              type="button"
              size="sm"
              onClick={() => void handleRunForwardCycle()}
              disabled={ftRunning}
              className="gap-1.5"
            >
              {ftRunning ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
              Run Forward Cycle (₹0)
            </Button>
          </div>
        </div>
      </CardHeader>

      <CardContent className="space-y-4">
        {ftDraft && (
          <div className="rounded-lg border border-border bg-muted/20 p-3 space-y-3">
            <div className="grid grid-cols-2 sm:grid-cols-6 gap-2.5 items-end">
              <div className="col-span-2">
                <label className="text-[11px] text-muted-foreground block mb-1">Forward Universe</label>
                <UniversePicker
                  variant="select"
                  value={ftDraft.universe}
                  onChange={(slug) => setFtDraft({ ...ftDraft, universe: slug })}
                />
              </div>
              <div>
                <label className="text-[11px] text-muted-foreground block mb-1">Max Hold (Days)</label>
                <Input
                  type="number"
                  min={1}
                  max={10}
                  value={ftDraft.hold_days}
                  onChange={(e) => setFtDraft({ ...ftDraft, hold_days: Math.max(1, Number(e.target.value) || 3) })}
                  className="h-8 text-xs"
                />
              </div>
              <div>
                <label className="text-[11px] text-muted-foreground block mb-1">Stop Loss %</label>
                <Input
                  type="number"
                  step="0.5"
                  min={0.5}
                  max={20}
                  value={ftDraft.stop_loss_pct}
                  onChange={(e) => setFtDraft({ ...ftDraft, stop_loss_pct: Math.max(0.5, Number(e.target.value) || 3) })}
                  className="h-8 text-xs"
                />
              </div>
              <div>
                <label className="text-[11px] text-muted-foreground block mb-1">Target %</label>
                <Input
                  type="number"
                  step="0.5"
                  min={0.5}
                  max={30}
                  value={ftDraft.target_pct}
                  onChange={(e) => setFtDraft({ ...ftDraft, target_pct: Math.max(0.5, Number(e.target.value) || 5) })}
                  className="h-8 text-xs"
                />
              </div>
              <div>
                <label className="text-[11px] text-muted-foreground block mb-1">Max Open / Cap ₹</label>
                <div className="flex gap-1">
                  <Input
                    type="number"
                    min={1}
                    max={25}
                    value={ftDraft.max_open_trades}
                    onChange={(e) => setFtDraft({ ...ftDraft, max_open_trades: Math.max(1, Number(e.target.value) || 5) })}
                    className="h-8 text-xs w-14"
                    title="Max simultaneous open paper trades"
                  />
                  <Input
                    type="number"
                    step={5000}
                    min={1000}
                    value={ftDraft.capital_per_trade}
                    onChange={(e) => setFtDraft({ ...ftDraft, capital_per_trade: Math.max(1000, Number(e.target.value) || 20000) })}
                    className="h-8 text-xs"
                    title="Virtual capital allocated per trade (INR)"
                  />
                </div>
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[11px] text-muted-foreground mr-1">Active Strategies:</span>
                {(["gap", "volume", "breakout", "sr_bounce"] as const).map((k) => {
                  const active = ftDraft.strategies.includes(k);
                  return (
                    <Button
                      key={k}
                      type="button"
                      size="sm"
                      variant={active ? "default" : "outline"}
                      className="h-6 px-2 text-[11px]"
                      onClick={() => toggleStrategyInDraft(k)}
                    >
                      {STRATEGY_NAMES[k]}
                    </Button>
                  );
                })}
              </div>
              <div className="flex items-center gap-1.5">
                <Button type="button" size="sm" variant="outline" className="h-7 text-xs" onClick={() => void handleSaveForwardConfig()} disabled={ftSaving}>
                  Save Rules
                </Button>
                <Button type="button" size="sm" variant="ghost" className="h-7 text-xs text-muted-foreground gap-1" onClick={() => void handleResetForward()}>
                  <RotateCcw className="h-3 w-3" />
                  Reset
                </Button>
              </div>
            </div>
          </div>
        )}

        {forwardData && (
          <>
            <div className="grid grid-cols-2 sm:grid-cols-5 gap-2.5 text-xs">
              <div className="rounded-md border border-border p-2.5">
                <p className="text-muted-foreground">Open / Closed</p>
                <p className="text-base font-bold tabular-nums">
                  {forwardData.overall.open_trades} / {forwardData.overall.closed_trades}
                </p>
              </div>
              <div className="rounded-md border border-border p-2.5">
                <p className="text-muted-foreground">Forward Win Rate</p>
                <p className={`text-base font-bold tabular-nums ${forwardData.overall.win_rate >= 55 ? "text-emerald-500" : ""}`}>
                  {forwardData.overall.win_rate}%
                </p>
              </div>
              <div className="rounded-md border border-border p-2.5">
                <p className="text-muted-foreground">Realized P&L (Net)</p>
                <p className={`text-base font-bold tabular-nums ${forwardData.overall.realized_pnl_inr >= 0 ? "text-emerald-500" : "text-red-500"}`}>
                  {forwardData.overall.realized_pnl_inr >= 0 ? "+" : ""}₹{forwardData.overall.realized_pnl_inr.toLocaleString("en-IN")}
                </p>
              </div>
              <div className="rounded-md border border-border p-2.5">
                <p className="text-muted-foreground">Unrealized P&L</p>
                <p className={`text-base font-bold tabular-nums ${forwardData.overall.unrealized_pnl_inr >= 0 ? "text-emerald-500" : "text-red-500"}`}>
                  {forwardData.overall.unrealized_pnl_inr >= 0 ? "+" : ""}₹{forwardData.overall.unrealized_pnl_inr.toLocaleString("en-IN")}
                </p>
              </div>
              <div className="rounded-md border border-border p-2.5">
                <p className="text-muted-foreground">Max Drawdown</p>
                <p className="text-base font-bold tabular-nums text-amber-500">
                  {forwardData.overall.max_drawdown_pct}%
                </p>
              </div>
            </div>

            <div>
              <div className="flex items-center justify-between mb-1.5">
                <p className="text-xs font-semibold">Backtest vs. Live Forward Scorecard (Net after slippage)</p>
                {forwardData.runtime?.last_run_at_ist && (
                  <span className="text-[11px] text-muted-foreground">
                    Last cycle: {forwardData.runtime.last_run_at_ist}
                  </span>
                )}
              </div>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead className="text-xs">Strategy</TableHead>
                    <TableHead className="text-xs text-right">Backtest Win%</TableHead>
                    <TableHead className="text-xs text-right">Forward Win%</TableHead>
                    <TableHead className="text-xs text-right">Net Avg%</TableHead>
                    <TableHead className="text-xs text-right">Profit Factor</TableHead>
                    <TableHead className="text-xs text-right">Open / Closed</TableHead>
                    <TableHead className="text-xs text-right">Net P&L</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {(["gap", "volume", "breakout", "sr_bounce"] as const).map((k) => {
                    const fwd = forwardData.scorecard[k];
                    const btKey = `day_${ftDraft?.hold_days || 3}`;
                    const btStats = backtestResults?.strategies?.[k]?.hold_periods?.[btKey] || backtestResults?.strategies?.[k]?.hold_periods?.day_3;
                    return (
                      <TableRow key={k}>
                        <TableCell className="font-medium text-xs sm:text-sm">{STRATEGY_NAMES[k]}</TableCell>
                        <TableCell className="text-right text-xs tabular-nums">
                          {btStats ? `${btStats.win_rate}% (${btStats.avg_return >= 0 ? "+" : ""}${btStats.avg_return}%)` : "-"}
                        </TableCell>
                        <TableCell className={`text-right font-semibold text-xs tabular-nums ${fwd?.closed_trades && fwd.win_rate >= 55 ? "text-emerald-500" : ""}`}>
                          {fwd?.closed_trades ? `${fwd.win_rate}%` : "-"}
                        </TableCell>
                        <TableCell className={`text-right text-xs tabular-nums ${fwd?.closed_trades ? (fwd.avg_net_return >= 0 ? "text-emerald-500" : "text-red-500") : ""}`}>
                          {fwd?.closed_trades ? `${fwd.avg_net_return >= 0 ? "+" : ""}${fwd.avg_net_return}%` : "-"}
                        </TableCell>
                        <TableCell className="text-right text-xs tabular-nums">{fwd?.closed_trades ? fwd.profit_factor : "-"}</TableCell>
                        <TableCell className="text-right text-xs tabular-nums">
                          {fwd ? `${fwd.open_trades} / ${fwd.closed_trades}` : "0 / 0"}
                        </TableCell>
                        <TableCell className={`text-right text-xs tabular-nums ${(fwd?.net_pnl_inr || 0) >= 0 ? "text-emerald-500" : "text-red-500"}`}>
                          ₹{(fwd?.net_pnl_inr || 0).toLocaleString("en-IN")}
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </div>

            {forwardData.trades.length > 0 && (
              <div>
                <p className="text-xs font-semibold mb-1.5">Forward Paper Trades Ledger</p>
                <ScrollArea className="h-[280px] rounded-md border border-border">
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead className="text-xs">Strategy</TableHead>
                        <TableHead className="text-xs">Ticker</TableHead>
                        <TableHead className="text-xs">Date</TableHead>
                        <TableHead className="text-xs text-right">Entry</TableHead>
                        <TableHead className="text-xs text-right">Mark / Exit</TableHead>
                        <TableHead className="text-xs text-right">Held</TableHead>
                        <TableHead className="text-xs text-right">Net P&L</TableHead>
                        <TableHead className="text-xs">Status</TableHead>
                        <TableHead className="text-xs w-16"></TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {forwardData.trades.map((tr) => (
                        <TableRow key={tr.id}>
                          <TableCell className="text-xs font-medium">{STRATEGY_NAMES[tr.strategy] || tr.strategy}</TableCell>
                          <TableCell className="text-xs">
                            <span className="font-semibold">{tr.ticker}</span>{" "}
                            <span className="text-[10px] text-muted-foreground">({tr.direction})</span>
                          </TableCell>
                          <TableCell className="text-xs text-muted-foreground">{tr.signal_date}</TableCell>
                          <TableCell className="text-xs text-right tabular-nums">₹{tr.entry_price}</TableCell>
                          <TableCell className="text-xs text-right tabular-nums">
                            ₹{tr.exit_price ?? tr.current_price ?? tr.entry_price}
                          </TableCell>
                          <TableCell className="text-xs text-right tabular-nums">
                            {tr.trading_days_held}/{tr.hold_days_target}d
                          </TableCell>
                          <TableCell className={`text-xs text-right tabular-nums ${tr.net_pnl_pct >= 0 ? "text-emerald-500" : "text-red-500"}`}>
                            {tr.net_pnl_pct >= 0 ? "+" : ""}{tr.net_pnl_pct}% (₹{tr.net_pnl_inr})
                          </TableCell>
                          <TableCell className="text-xs">
                            <Badge variant="outline" className="text-[10px]">
                              {tr.status === "open" ? "OPEN" : tr.exit_reason || "CLOSED"}
                            </Badge>
                          </TableCell>
                          <TableCell>
                            {tr.status === "open" && (
                              <Button
                                type="button"
                                size="sm"
                                variant="ghost"
                                className="h-6 px-2 text-[11px]"
                                onClick={() => void handleCloseForwardTrade(tr.id, tr.ticker)}
                              >
                                Close
                              </Button>
                            )}
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </ScrollArea>
              </div>
            )}
          </>
        )}
      </CardContent>
    </Card>
  );
}
