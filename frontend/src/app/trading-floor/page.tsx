"use client";

import { useEffect, useState } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import {
  floorBuyShares,
  floorResetAccount,
  floorSellShares,
  getFloorAccounts,
  runFloorTick,
} from "@/lib/api";
import { toast } from "sonner";
import { errorMessage } from "@/lib/utils";
import { Bot, Play, RotateCcw, TrendingUp } from "lucide-react";

interface FloorAccountSummary {
  name: string;
  persona: string;
  model_name: string;
  balance: number;
  initial_balance: number;
  portfolio_value: number;
  pnl: number;
  pnl_pct: number;
  strategy: string;
  holdings: Record<string, number>;
  transactions_count: number;
  candles_15min?: unknown[];
}

interface FloorLogEntry {
  id: number;
  account_name: string;
  log_type: string;
  message: string;
}

interface FloorTickResponse {
  market_open?: boolean;
  actions?: unknown[];
}

export default function TradingFloorPage() {
  const [accounts, setAccounts] = useState<FloorAccountSummary[]>([]);
  const [logs, setLogs] = useState<FloorLogEntry[]>([]);
  const [initialLoading, setInitialLoading] = useState(true);
  const [loading, setLoading] = useState(false);
  const [selectedAccount, setSelectedAccount] = useState("warren");
  const [tradeSymbol, setTradeSymbol] = useState("RELIANCE");
  const [tradeQty, setTradeQty] = useState("1");

  async function refresh() {
    try {
      const res = (await getFloorAccounts()) as { accounts: FloorAccountSummary[]; logs: FloorLogEntry[] };
      setAccounts(res.accounts || []);
      setLogs(res.logs || []);
    } catch (err: unknown) {
      toast.error(errorMessage(err, "Could not load Trading Floor"));
    } finally {
      setInitialLoading(false);
    }
  }

  useEffect(() => {
    void refresh();
  }, []);

  async function handleRunTick(forceOpen?: boolean) {
    setLoading(true);
    try {
      const res = (await runFloorTick({ market_open: forceOpen ?? null })) as FloorTickResponse;
      toast.success(
        `Tick complete (${res.market_open ? "Market Open" : "Research Mode"}, ${res.actions?.length || 0} actions)`
      );
      await refresh();
    } catch (err: unknown) {
      toast.error(errorMessage(err, "Floor tick failed"));
    } finally {
      setLoading(false);
    }
  }

  async function handleManualTrade(side: "buy" | "sell") {
    const qty = Number(tradeQty);
    if (!tradeSymbol.trim() || !qty || qty <= 0) {
      toast.error("Enter valid symbol and positive quantity");
      return;
    }
    try {
      const fn = side === "buy" ? floorBuyShares : floorSellShares;
      await fn(selectedAccount, {
        symbol: tradeSymbol.trim().toUpperCase(),
        quantity: qty,
        rationale: `Manual floor simulation ${side.toUpperCase()}`,
      });
      toast.success(`${side.toUpperCase()} executed for ${selectedAccount}`);
      await refresh();
    } catch (err: unknown) {
      toast.error(errorMessage(err, "Order failed"));
    }
  }

  async function handleReset(name: string) {
    try {
      await floorResetAccount(name);
      toast.success(`Reset ${name} to ₹1,00,000`);
      await refresh();
    } catch (err: unknown) {
      toast.error(errorMessage(err, "Reset failed"));
    }
  }

  return (
    <div className="p-6 space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold flex items-center gap-2">
            <Bot className="h-6 w-6 text-primary" />
            Autonomous Trading Floor
          </h1>
          <p className="text-sm text-muted-foreground">
            Four competing AI trader personas (Warren, George, Ray, Cathie) with simulated INR accounts & OHLCV portfolio tracking.
          </p>
        </div>
        <div className="flex gap-2">
          <Button variant="outline" onClick={() => handleRunTick(false)} disabled={loading}>
            Run Research Tick
          </Button>
          <Button onClick={() => handleRunTick(true)} disabled={loading}>
            <Play className="h-4 w-4 mr-1" />
            {loading ? "Running..." : "Run Trading Tick"}
          </Button>
        </div>
      </div>

      {/* Persona Cards */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        {initialLoading && accounts.length === 0
          ? Array.from({ length: 4 }).map((_, idx) => (
              <Card key={idx} className="animate-pulse">
                <CardHeader>
                  <div className="h-5 w-48 rounded bg-muted" />
                </CardHeader>
                <CardContent className="space-y-3">
                  <div className="h-8 w-full rounded bg-muted/60" />
                  <div className="grid grid-cols-3 gap-2">
                    <div className="h-12 rounded bg-muted/50" />
                    <div className="h-12 rounded bg-muted/50" />
                    <div className="h-12 rounded bg-muted/50" />
                  </div>
                </CardContent>
              </Card>
            ))
          : accounts.map((acc) => {
              const pnlNum = Number(acc.pnl || 0);
              const pnlSign = pnlNum > 0 ? "+" : pnlNum < 0 ? "-" : "";
              return (
          <Card key={acc.name}>
            <CardHeader>
              <CardTitle className="flex items-center justify-between text-base">
                <span className="flex items-center gap-2">
                  <TrendingUp className="h-4 w-4 text-primary" />
                  {acc.persona}
                </span>
                <div className="flex items-center gap-2">
                  <Badge variant="outline">{acc.model_name}</Badge>
                  <Button size="icon" variant="ghost" onClick={() => handleReset(acc.name)} title="Reset account">
                    <RotateCcw className="h-4 w-4" />
                  </Button>
                </div>
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-3 text-sm">
              <p className="text-xs text-muted-foreground">{acc.strategy}</p>
              <div className="grid grid-cols-3 gap-2">
                <div className="p-2 rounded bg-muted/50">
                  <div className="text-[11px] text-muted-foreground">Portfolio Value</div>
                  <div className="font-bold">₹{Number(acc.portfolio_value).toLocaleString("en-IN")}</div>
                </div>
                <div className="p-2 rounded bg-muted/50">
                  <div className="text-[11px] text-muted-foreground">Cash</div>
                  <div className="font-bold">₹{Number(acc.balance).toLocaleString("en-IN")}</div>
                </div>
                <div className="p-2 rounded bg-muted/50">
                  <div className="text-[11px] text-muted-foreground">P&amp;L</div>
                  <div className={`font-bold font-mono ${pnlNum >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
                    {pnlSign}₹{Math.abs(pnlNum).toLocaleString("en-IN")} ({acc.pnl_pct}%)
                  </div>
                </div>
              </div>
              <div className="text-xs">
                <span className="text-muted-foreground">Holdings: </span>
                {Object.keys(acc.holdings || {}).length === 0
                  ? "Cash only"
                  : Object.entries(acc.holdings)
                      .map(([sym, q]) => `${sym} (${q})`)
                      .join(", ")}
              </div>
              <div className="text-xs text-muted-foreground">
                OHLCV Snapshots: {acc.candles_15min?.length || 0} bars | Trades: {acc.transactions_count}
              </div>
            </CardContent>
          </Card>
              );
            })}
      </div>

      {/* Manual Paper Trade Simulator */}
      <Card>
        <CardHeader>
          <CardTitle className="text-base">Paper Order Simulator (Trading Floor)</CardTitle>
        </CardHeader>
        <CardContent className="grid grid-cols-1 md:grid-cols-5 gap-3 items-end">
          <div>
            <label className="text-xs text-muted-foreground">Persona</label>
            <select
              className="w-full h-9 rounded-md border bg-background px-3 text-sm disabled:opacity-60"
              value={selectedAccount}
              disabled={initialLoading || accounts.length === 0}
              onChange={(e) => setSelectedAccount(e.target.value)}
            >
              {accounts.length === 0 ? (
                <option value="warren">Loading personas…</option>
              ) : (
                accounts.map((a) => (
                  <option key={a.name} value={a.name}>
                    {a.persona}
                  </option>
                ))
              )}
            </select>
          </div>
          <div>
            <label className="text-xs text-muted-foreground">NSE Symbol</label>
            <Input value={tradeSymbol} onChange={(e) => setTradeSymbol(e.target.value.toUpperCase())} />
          </div>
          <div>
            <label className="text-xs text-muted-foreground">Quantity</label>
            <Input type="number" value={tradeQty} onChange={(e) => setTradeQty(e.target.value)} />
          </div>
          <Button onClick={() => handleManualTrade("buy")}>Buy Paper</Button>
          <Button variant="destructive" onClick={() => handleManualTrade("sell")}>
            Sell Paper
          </Button>
        </CardContent>
      </Card>

      {/* Activity Logs */}
      <Card>
        <CardHeader>
          <CardTitle className="text-base">Recent Floor Activity</CardTitle>
        </CardHeader>
        <CardContent>
          <div className="space-y-1.5 text-xs font-mono max-h-64 overflow-y-auto">
            {initialLoading ? (
              <p className="text-muted-foreground">Loading floor activity…</p>
            ) : logs.length === 0 ? (
              <p className="text-muted-foreground">No activity yet. Trigger a Trading or Research Tick above.</p>
            ) : (
              logs.map((l) => (
                <div key={l.id} className="border-b pb-1 flex gap-2">
                  <span className="text-muted-foreground">[{l.account_name}]</span>
                  <span className="text-cyan-500">{l.log_type}</span>
                  <span>{String(l.message || "").replace(/₹nan/gi, "—")}</span>
                </div>
              ))
            )}
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
