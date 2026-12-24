"use client";

import { useEffect, useRef, useState } from "react";
import dynamic from "next/dynamic";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { SupportResistancePanel } from "@/components/technicals/SupportResistancePanel";
import { PositionSizeCalculator } from "@/components/PositionSizeCalculator";
import { evaluateAquaProProtection, getDhanTechnicals } from "@/lib/api";
import { toast } from "sonner";
import { Calculator, ShieldCheck } from "lucide-react";

const InteractiveStockChart = dynamic(
  () => import("@/components/charts/InteractiveStockChart").then((m) => m.InteractiveStockChart),
  { ssr: false, loading: () => <div className="h-[400px] animate-pulse rounded-md bg-muted" /> },
);

const LAYER_LABELS: Record<string, string> = {
  L1_CIRCUIT_BREAKER: "L1 · Circuit Breaker",
  L1_TRADE_CAP: "L1 · Daily Trade Cap",
  L2_NO_TRADE_ZONE: "L2 · Index No-Trade Zone",
  L3_DEEP_BEAR: "L3 · Deep Bear Caution",
  L3_REVERSAL: "L3 · Bear Reversal Watch",
  L4_SECTOR: "L4 · Sector Divergence Guard",
  L5_REVERSAL: "L5 · Early Reversal Trim",
  L6_TARGET: "L6 · Target Zone Profit-Take",
  L6_PROTECT: "L6 · Profit Protection Trail",
  L6_ACCUMULATE: "L6 · Dip Accumulation",
  L6_HOLD: "L6 · Trend Hold",
  L7_STRONG_BUY: "L7 · Strong Buy Confluence",
  L7_STRONG_SELL: "L7 · Strong Sell Risk",
  L8_DEFAULT: "L8 · Standard Guardrail",
};

function formatLayerLabel(layer?: string): string {
  if (!layer) return "Capital Guard";
  if (LAYER_LABELS[layer]) return LAYER_LABELS[layer];
  return layer
    .replace(/^L(\d+)_/, "L$1 · ")
    .toLowerCase()
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

type EvalResult = {
  technicals: {
    symbol: string;
    price: number;
    score: number;
    trend_bias: string;
    reversal_prob: number;
    signals?: { bull_pct?: number };
    rsi?: { value?: number };
    macd?: { signal?: string };
    supertrend?: { signal?: string };
    ichimoku?: { signal?: string };
    psar?: { signal?: string };
    adx?: { value?: number; signal?: string };
    stoch?: { k?: number; signal?: string };
    cci?: { value?: number };
    willr?: { value?: number };
    vwap?: { value?: number };
    bb?: { position?: number };
    obv?: { trend?: string };
    fibonacci?: { golden_ratio?: number };
    sr?: { support?: number; resistance?: number };
    trade_plan?: { sl_2atr?: number; target_1?: number; target_2?: number; rr_ratio?: number };
  };
  decision: {
    action?: string;
    layer?: string;
    layer_label?: string;
    reason?: string;
    trim_pct?: number;
  };
};

export function TechnicalsGuardPanel({
  symbol,
  initialSubTab = "indicators",
}: {
  symbol: string;
  initialSubTab?: "indicators" | "sr" | "dhan24";
}) {
  const [subTab, setSubTab] = useState(initialSubTab);
  const [avgBuy, setAvgBuy] = useState("");
  const [qty, setQty] = useState("");
  const [evalRes, setEvalRes] = useState<EvalResult | null>(null);
  const [evalBusy, setEvalBusy] = useState(false);
  const [calcOpen, setCalcOpen] = useState(false);

  const [dhanTech, setDhanTech] = useState<Record<string, unknown> | null>(null);
  const [dhanLoading, setDhanLoading] = useState(false);
  const [evalError, setEvalError] = useState<string | null>(null);
  const evalSeqRef = useRef(0);
  const dhanSeqRef = useRef(0);

  const runEval = async (sym = symbol, ab = avgBuy, q = qty) => {
    const s = sym.trim().toUpperCase();
    if (!s) return;
    const seq = ++evalSeqRef.current;
    setEvalBusy(true);
    setEvalError(null);
    try {
      const res = (await evaluateAquaProProtection({
        symbol: s,
        avg_buy: parseFloat(ab) || 0,
        quantity: parseFloat(q) || 0,
        use_ai_council: false,
      })) as EvalResult;
      if (seq !== evalSeqRef.current) return;
      setEvalRes(res);
    } catch (e: unknown) {
      if (seq !== evalSeqRef.current) return;
      const msg = (e as Error).message || "Evaluation failed";
      setEvalError(msg);
      toast.error(msg);
    } finally {
      if (seq === evalSeqRef.current) setEvalBusy(false);
    }
  };

  const loadDhan24 = async (sym = symbol) => {
    const s = sym.trim().toUpperCase();
    if (!s) return;
    const seq = ++dhanSeqRef.current;
    setDhanLoading(true);
    try {
      const res = (await getDhanTechnicals(s)) as Record<string, unknown>;
      if (seq !== dhanSeqRef.current) return;
      setDhanTech(res);
    } catch (e: unknown) {
      if (seq !== dhanSeqRef.current) return;
      toast.error((e as Error).message || "Dhan 24 technicals unavailable");
    } finally {
      if (seq === dhanSeqRef.current) setDhanLoading(false);
    }
  };

  useEffect(() => {
    setAvgBuy("");
    setQty("");
    setDhanTech(null);
    setEvalRes(null);
    setEvalError(null);
    void runEval(symbol, "", "");
    if (subTab === "dhan24") {
      void loadDhan24(symbol);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [symbol]);

  const t = evalRes?.technicals;
  const dec = evalRes?.decision;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <Input
            type="number"
            inputMode="decimal"
            min={0}
            placeholder="Avg Buy (optional)"
            value={avgBuy}
            onChange={(e) => setAvgBuy(e.target.value)}
            className="w-32 h-8 text-xs font-mono"
          />
          <Input
            type="number"
            inputMode="numeric"
            min={0}
            placeholder="Qty (optional)"
            value={qty}
            onChange={(e) => setQty(e.target.value)}
            className="w-28 h-8 text-xs font-mono"
          />
          <Button type="button" size="sm" className="h-8 text-xs" onClick={() => void runEval(symbol)} disabled={evalBusy}>
            <ShieldCheck className="h-3.5 w-3.5 mr-1.5" />
            {evalBusy ? "Checking..." : "Evaluate 8-Layer Guard"}
          </Button>
        </div>

        <Button variant="outline" size="sm" className="h-8 text-xs" onClick={() => setCalcOpen(true)}>
          <Calculator className="h-3.5 w-3.5 mr-1.5" />
          Position Size Calculator
        </Button>
      </div>

      <Tabs value={subTab} onValueChange={(v) => setSubTab(v as "indicators" | "sr" | "dhan24")}>
        <TabsList>
          <TabsTrigger value="indicators">20+ Indicators &amp; Chart</TabsTrigger>
          <TabsTrigger value="sr">Support, Resistance &amp; Pivots</TabsTrigger>
          <TabsTrigger
            value="dhan24"
            onClick={() => {
              if (!dhanTech) void loadDhan24(symbol);
            }}
          >
            Dhan 24 Technicals
          </TabsTrigger>
        </TabsList>

        <TabsContent value="indicators" className="space-y-4 mt-3">
          {evalError && (
            <div className="rounded border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-500 flex flex-wrap items-center justify-between gap-2">
              <span>{evalError}</span>
              <Button size="sm" variant="outline" className="h-6 text-[10px]" onClick={() => void runEval(symbol)}>
                Retry
              </Button>
            </div>
          )}
          {dec && (
            <Card className="border-primary/25">
              <CardHeader className="pb-2">
                <div className="flex items-center justify-between flex-wrap gap-2">
                  <CardTitle className="text-sm flex items-center gap-2">
                    <ShieldCheck className="h-4 w-4 text-primary" />
                    8-Layer Capital Guard: {dec.layer_label || formatLayerLabel(dec.layer)}
                  </CardTitle>
                  <Badge variant="outline" className="font-mono">
                    Action: {dec.action}
                    {dec.trim_pct ? ` (${dec.trim_pct}%)` : ""}
                  </Badge>
                </div>
              </CardHeader>
              <CardContent className="space-y-3 text-xs">
                <p className="text-muted-foreground">{dec.reason}</p>
                {t && (
                  <div className="grid grid-cols-2 sm:grid-cols-4 md:grid-cols-6 gap-2">
                    <div className="rounded border p-2">
                      <div className="text-[10px] text-muted-foreground">Score</div>
                      <div className="font-mono font-bold">{t.score}</div>
                    </div>
                    <div className="rounded border p-2">
                      <div className="text-[10px] text-muted-foreground">Trend</div>
                      <div className="font-mono font-semibold">{t.trend_bias}</div>
                    </div>
                    <div className="rounded border p-2">
                      <div className="text-[10px] text-muted-foreground">RSI</div>
                      <div className="font-mono font-semibold">{t.rsi?.value ?? "—"}</div>
                    </div>
                    <div className="rounded border p-2">
                      <div className="text-[10px] text-muted-foreground">MACD</div>
                      <div className="font-mono font-semibold">{t.macd?.signal ?? "—"}</div>
                    </div>
                    <div className="rounded border p-2">
                      <div className="text-[10px] text-muted-foreground">Supertrend</div>
                      <div className="font-mono font-semibold">{t.supertrend?.signal ?? "—"}</div>
                    </div>
                    <div className="rounded border p-2">
                      <div className="text-[10px] text-muted-foreground">ADX</div>
                      <div className="font-mono font-semibold">{t.adx?.value ?? "—"}</div>
                    </div>
                  </div>
                )}
              </CardContent>
            </Card>
          )}

          <Card>
            <CardContent className="p-3">
              <InteractiveStockChart
                symbol={symbol}
                height={440}
                supportResistance={t?.sr}
                tradePlanLines={
                  t?.trade_plan
                    ? {
                        entry: t.price,
                        stopLoss: t.trade_plan.sl_2atr,
                        target1: t.trade_plan.target_1,
                        target2: t.trade_plan.target_2,
                      }
                    : undefined
                }
              />
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="sr" className="mt-3">
          <SupportResistancePanel initialTicker={symbol} />
        </TabsContent>

        <TabsContent value="dhan24" className="mt-3">
          <Card>
            <CardHeader className="pb-2">
              <CardTitle className="text-sm flex flex-wrap items-center justify-between gap-2">
                <span>DhanHQ 24-Indicator Consensus ({symbol})</span>
                <Button type="button" size="sm" variant="outline" className="h-7 text-xs" onClick={() => void loadDhan24(symbol)} disabled={dhanLoading}>
                  {dhanLoading ? "Loading..." : "Refresh Dhan"}
                </Button>
              </CardTitle>
            </CardHeader>
            <CardContent>
              {dhanTech ? (
                <pre className="text-xs font-mono bg-muted/40 p-3 rounded border overflow-x-auto max-h-96">
                  {JSON.stringify(dhanTech, null, 2)}
                </pre>
              ) : (
                <p className="text-xs text-muted-foreground">
                  {dhanLoading ? "Fetching DhanHQ technical summary..." : "Click Refresh Dhan to fetch live broker indicators."}
                </p>
              )}
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>

      <PositionSizeCalculator
        open={calcOpen}
        onClose={() => setCalcOpen(false)}
        ticker={symbol}
        defaultEntry={t?.price}
        defaultSL={t?.trade_plan?.sl_2atr}
        defaultTarget={t?.trade_plan?.target_1}
      />
    </div>
  );
}
