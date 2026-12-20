"use client";

import { useState, useEffect } from "react";
import { computeAquaProPositionSize } from "@/lib/api";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Card, CardContent } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Calculator, AlertTriangle, CheckCircle2, TrendingUp, TrendingDown } from "lucide-react";

interface Props {
  open: boolean;
  onClose: () => void;
  defaultEntry?: number;
  defaultSL?: number;
  defaultTarget?: number;
  ticker?: string;
}

// Persist capital + risk % between sessions
const LS_CAPITAL = "trading_agent_capital";
const LS_RISK_PCT = "trading_agent_risk_pct";

// Read a saved value; the server render has no localStorage, so it gets the
// fallback. That's safe because the dialog's contents only render once it's
// opened on the client.
function readSaved(key: string, fallback: string): string {
  if (typeof window === "undefined") return fallback;
  return localStorage.getItem(key) || fallback;
}

export function PositionSizeCalculator({ open, onClose, defaultEntry, defaultSL, defaultTarget, ticker }: Props) {
  // Load saved values on mount
  const [capital, setCapital] = useState(() => readSaved(LS_CAPITAL, "500000"));
  const [riskPct, setRiskPct] = useState(() => readSaved(LS_RISK_PCT, "1"));
  const [entry, setEntry] = useState(defaultEntry ? String(defaultEntry) : "");
  const [sl, setSl] = useState(defaultSL ? String(defaultSL) : "");
  const [target, setTarget] = useState(defaultTarget ? String(defaultTarget) : "");
  const [direction, setDirection] = useState<"long" | "short">("long");

  // Save when changed
  useEffect(() => {
    localStorage.setItem(LS_CAPITAL, capital);
    localStorage.setItem(LS_RISK_PCT, riskPct);
  }, [capital, riskPct]);

  // Update when props change (adjusting state during render, so there's no
  // extra render from an effect)
  const [prevDefaults, setPrevDefaults] = useState({ defaultEntry, defaultSL, defaultTarget });
  if (
    prevDefaults.defaultEntry !== defaultEntry ||
    prevDefaults.defaultSL !== defaultSL ||
    prevDefaults.defaultTarget !== defaultTarget
  ) {
    setPrevDefaults({ defaultEntry, defaultSL, defaultTarget });
    if (defaultEntry) setEntry(String(defaultEntry));
    if (defaultSL) setSl(String(defaultSL));
    if (defaultTarget) setTarget(String(defaultTarget));
  }

  const capitalNum = parseFloat(capital) || 0;
  const riskPctNum = parseFloat(riskPct) || 0;
  const entryNum = parseFloat(entry) || 0;
  const slNum = parseFloat(sl) || 0;
  const targetNum = parseFloat(target) || 0;

  // Calculations
  const riskAmount = capitalNum * (riskPctNum / 100);
  const slDistance = direction === "long" ? entryNum - slNum : slNum - entryNum;
  const shares = slDistance > 0 && entryNum > 0 ? Math.floor(riskAmount / slDistance) : 0;
  const positionValue = shares * entryNum;
  const portfolioPct = capitalNum > 0 ? (positionValue / capitalNum) * 100 : 0;
  const maxLoss = shares * slDistance;

  const targetDistance = direction === "long" ? targetNum - entryNum : entryNum - targetNum;
  const maxProfit = shares * targetDistance;
  const rrRatio = slDistance > 0 && targetDistance > 0 ? targetDistance / slDistance : 0;

  // Itemized NSE Delivery Cost Estimate (STT 0.2% + Stamp 0.015% + Exch/SEBI/IPFT+GST + CDSL DP Rs 21.83)
  const nseTaxPct = 0.002 + 0.00015 + 0.0000634 * 1.18;
  const estNseCostInr = positionValue > 0 ? Math.round(positionValue * nseTaxPct + 21.83) : 0;
  const estNseCostPct = positionValue > 0 ? (estNseCostInr / positionValue) * 100 : 0;
  const netMaxProfit = maxProfit - estNseCostInr;
  const netRrRatio = maxLoss + estNseCostInr > 0 && netMaxProfit > 0 ? netMaxProfit / (maxLoss + estNseCostInr) : 0;

  const [riskMeta, setRiskMeta] = useState<{
    open_heat_pct?: number;
    projected_heat_pct?: number;
    max_portfolio_heat_pct?: number;
    heat_breached?: boolean;
    nse_costs?: { adv_20d_cr?: number | null; liquidity_flag?: string };
  } | null>(null);

  useEffect(() => {
    if (!open || shares <= 0 || capitalNum <= 0 || entryNum <= 0 || slDistance <= 0) {
      return;
    }
    const timer = window.setTimeout(() => {
      void computeAquaProPositionSize({
        symbol: ticker || undefined,
        capital_inr: capitalNum,
        risk_pct: riskPctNum,
        entry_price: entryNum,
        stop_loss_price: slNum,
        target_price: targetNum > 0 ? targetNum : undefined,
        direction,
      })
        .then((res) => setRiskMeta(res as typeof riskMeta))
        .catch(() => setRiskMeta(null));
    }, 250);
    return () => window.clearTimeout(timer);
  }, [open, ticker, capitalNum, riskPctNum, entryNum, slNum, targetNum, direction, shares, slDistance]);

  // Validation
  const slInvalid = direction === "long" ? slNum >= entryNum : slNum <= entryNum;
  const targetInvalid = targetNum > 0 && (direction === "long" ? targetNum <= entryNum : targetNum >= entryNum);
  const positionTooBig = portfolioPct > 25 || Boolean(riskMeta?.heat_breached);

  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-lg">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Calculator className="h-5 w-5" />
            Position Size Calculator {ticker && <Badge variant="outline">{ticker}</Badge>}
          </DialogTitle>
        </DialogHeader>

        <div className="space-y-4">
          {/* Direction */}
          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => setDirection("long")}
              className={`flex-1 p-2 rounded-lg border text-sm transition-colors ${
                direction === "long"
                  ? "border-green-500 bg-green-50 text-green-700 dark:bg-green-950/40 dark:text-green-300"
                  : "border-border hover:border-green-200"
              }`}
            >
              <TrendingUp className="h-3 w-3 inline mr-1" /> Long (Buy)
            </button>
            <button
              type="button"
              onClick={() => setDirection("short")}
              className={`flex-1 p-2 rounded-lg border text-sm transition-colors ${
                direction === "short"
                  ? "border-red-500 bg-red-50 text-red-700 dark:bg-red-950/40 dark:text-red-300"
                  : "border-border hover:border-red-200"
              }`}
            >
              <TrendingDown className="h-3 w-3 inline mr-1" /> Short (Sell)
            </button>
          </div>

          {/* Capital + Risk */}
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="text-xs font-medium mb-1 block">Portfolio Capital (₹)</label>
              <Input
                type="number"
                value={capital}
                onChange={(e) => setCapital(e.target.value)}
                placeholder="500000"
              />
            </div>
            <div>
              <label className="text-xs font-medium mb-1 block">Risk per trade (%)</label>
              <Input
                type="number"
                step="0.1"
                value={riskPct}
                onChange={(e) => setRiskPct(e.target.value)}
                placeholder="1"
              />
              <p className="text-[10px] text-muted-foreground mt-0.5">Recommended: 1-2%</p>
            </div>
          </div>

          {/* Entry / SL / Target */}
          <div className="grid grid-cols-3 gap-3">
            <div>
              <label className="text-xs font-medium mb-1 block">Entry (₹)</label>
              <Input
                type="number"
                step="0.01"
                value={entry}
                onChange={(e) => setEntry(e.target.value)}
                placeholder="2850"
              />
            </div>
            <div>
              <label className="text-xs font-medium mb-1 block">Stop-Loss (₹)</label>
              <Input
                type="number"
                step="0.01"
                value={sl}
                onChange={(e) => setSl(e.target.value)}
                placeholder={direction === "long" ? "2820" : "2880"}
                className={slInvalid && sl ? "border-red-300" : ""}
              />
            </div>
            <div>
              <label className="text-xs font-medium mb-1 block">Target (optional)</label>
              <Input
                type="number"
                step="0.01"
                value={target}
                onChange={(e) => setTarget(e.target.value)}
                placeholder={direction === "long" ? "2920" : "2780"}
                className={targetInvalid && target ? "border-red-300" : ""}
              />
            </div>
          </div>

          {slInvalid && sl && (
            <div className="text-xs text-red-700 flex items-start gap-1">
              <AlertTriangle className="h-3 w-3 mt-0.5 flex-shrink-0" />
              SL should be {direction === "long" ? "below" : "above"} entry for {direction} trade
            </div>
          )}

          {/* Results */}
          {shares > 0 && !slInvalid && (
            <Card className="border-green-200 bg-green-50/30 dark:border-green-800 dark:bg-green-950/20">
              <CardContent className="p-4 space-y-3">
                <div className="flex items-center justify-between">
                  <span className="text-sm font-medium">Recommended Position</span>
                  {!positionTooBig ? (
                    <Badge variant="outline" className="bg-green-100 text-green-800 border-green-300 dark:bg-green-950/40 dark:text-green-300 dark:border-green-800">
                      <CheckCircle2 className="h-3 w-3 mr-1" /> Safe
                    </Badge>
                  ) : (
                    <Badge variant="outline" className="bg-yellow-100 text-yellow-800 border-yellow-300 dark:bg-yellow-950/40 dark:text-yellow-300 dark:border-yellow-800">
                      <AlertTriangle className="h-3 w-3 mr-1" /> Large
                    </Badge>
                  )}
                </div>

                <div className="grid grid-cols-2 gap-3 text-sm">
                  <div>
                    <p className="text-xs text-muted-foreground">Shares to {direction === "long" ? "buy" : "short"}</p>
                    <p className="text-2xl font-bold">{shares.toLocaleString()}</p>
                  </div>
                  <div>
                    <p className="text-xs text-muted-foreground">Position Value</p>
                    <p className="text-2xl font-bold">₹{positionValue.toLocaleString("en-IN")}</p>
                    <p className="text-xs text-muted-foreground">{portfolioPct.toFixed(1)}% of portfolio</p>
                  </div>
                </div>

                <div className="grid grid-cols-2 gap-3 pt-3 border-t">
                  <div>
                    <p className="text-xs text-muted-foreground">Max Loss (SL hit)</p>
                    <p className="text-lg font-semibold text-red-600">-₹{Math.round(maxLoss).toLocaleString("en-IN")}</p>
                  </div>
                  {targetNum > 0 && !targetInvalid && (
                    <div>
                      <p className="text-xs text-muted-foreground">Max Profit (target hit)</p>
                      <p className="text-lg font-semibold text-green-600">+₹{Math.round(maxProfit).toLocaleString("en-IN")}</p>
                    </div>
                  )}
                </div>

                {rrRatio > 0 && (
                  <div className="pt-3 border-t flex items-center justify-between">
                    <span className="text-xs text-muted-foreground">Risk-Reward Ratio</span>
                    <Badge variant="outline" className={
                      rrRatio >= 2 ? "bg-green-100 text-green-800 border-green-300" :
                      rrRatio >= 1.5 ? "bg-yellow-100 text-yellow-800 border-yellow-300" :
                      "bg-red-100 text-red-800 border-red-300"
                    }>
                      1 : {rrRatio.toFixed(2)} {netRrRatio > 0 ? `(${netRrRatio.toFixed(2)} net)` : ""} {rrRatio >= 2 ? "(Good)" : rrRatio >= 1.5 ? "(Fair)" : "(Poor)"}
                    </Badge>
                  </div>
                )}

                <div className="pt-3 border-t grid grid-cols-2 gap-3 text-xs">
                  <div>
                    <span className="text-muted-foreground block">Est. NSE Taxes &amp; DP (Round-Trip)</span>
                    <span className="font-mono font-semibold">
                      ₹{estNseCostInr.toLocaleString("en-IN")} ({estNseCostPct.toFixed(2)}%)
                    </span>
                  </div>
                  {targetNum > 0 && !targetInvalid && (
                    <div>
                      <span className="text-muted-foreground block">Net Profit After Taxes</span>
                      <span className={`font-mono font-semibold ${netMaxProfit >= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600"}`}>
                        {netMaxProfit >= 0 ? "+" : ""}₹{Math.round(netMaxProfit).toLocaleString("en-IN")}
                      </span>
                    </div>
                  )}
                </div>

                {riskMeta && (
                  <div className="pt-2 border-t flex flex-wrap items-center justify-between gap-2 text-[11px] text-muted-foreground">
                    <span>
                      Portfolio Heat: <strong className={riskMeta.heat_breached ? "text-rose-600" : "text-foreground"}>{riskMeta.open_heat_pct ?? 0}% → {riskMeta.projected_heat_pct ?? 0}%</strong> (cap {riskMeta.max_portfolio_heat_pct ?? 6}%)
                    </span>
                    {riskMeta.nse_costs?.adv_20d_cr != null && (
                      <span>
                        20D ADV: <strong className={riskMeta.nse_costs.adv_20d_cr < 5 ? "text-amber-600" : "text-foreground"}>₹{riskMeta.nse_costs.adv_20d_cr} Cr</strong>
                      </span>
                    )}
                  </div>
                )}

                {positionTooBig && (
                  <div className="text-xs text-yellow-800 bg-yellow-50 border border-yellow-200 dark:text-yellow-300 dark:bg-yellow-950/40 dark:border-yellow-800 rounded p-2 flex items-start gap-1">
                    <AlertTriangle className="h-3 w-3 mt-0.5 flex-shrink-0" />
                    {riskMeta?.heat_breached
                      ? `Projected open portfolio heat (${riskMeta.projected_heat_pct}%) exceeds ${riskMeta.max_portfolio_heat_pct}% cap. Reduce size or close an existing holding.`
                      : `This position is ${portfolioPct.toFixed(0)}% of your portfolio. Consider capping single positions under 20%.`}
                  </div>
                )}
              </CardContent>
            </Card>
          )}

          <div className="flex justify-end">
            <Button variant="outline" onClick={onClose}>Done</Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
