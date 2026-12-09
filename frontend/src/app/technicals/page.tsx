"use client";

import { useEffect, useState } from "react";
import dynamic from "next/dynamic";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import {
  evaluateAquaProProtection,
  getAquaProCouncilWeights,
  getAquaProPortfolioProtection,
  getAquaProSavings,
  sweepAquaProSavings,
} from "@/lib/api";
import { toast } from "sonner";
import { ShieldCheck, Cpu, PiggyBank, Activity } from "lucide-react";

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

type TechnicalPayload = {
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
  trade_plan?: { sl_2atr?: number; target_1?: number; rr_ratio?: number };
};

type CouncilWeightRow = {
  model_id: string;
  configured?: boolean;
  weight: number;
  win_rate_pct?: number | null;
};

type PortfolioEvaluationItem = {
  position: { symbol: string; category?: string; pnl_pct: number };
  decision: { layer: string; action: string };
};

type EvalResult = {
  technicals: TechnicalPayload;
  position: Record<string, unknown>;
  market: { regime?: string };
  ai_council: { action?: string; confidence?: number } | null;
  decision: { layer?: string; action?: string; confidence?: number; reason?: string };
};

export default function TechnicalsGuardPage() {
  const [symbol, setSymbol] = useState("RELIANCE");
  const [avgBuy, setAvgBuy] = useState("");
  const [qty, setQty] = useState("");
  const [useCouncil, setUseCouncil] = useState(false);
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<EvalResult | null>(null);
  const [portfolioEval, setPortfolioEval] = useState<{
    holdings_count?: number;
    evaluations?: PortfolioEvaluationItem[];
  } | null>(null);
  const [councilWeights, setCouncilWeights] = useState<{ weights?: Record<string, CouncilWeightRow> } | null>(null);
  const [savings, setSavings] = useState<{ total_saved_inr?: number } | null>(null);
  const [sweepProfit, setSweepProfit] = useState("");

  async function loadSideData() {
    const [cwRes, svRes, pfRes] = await Promise.allSettled([
      getAquaProCouncilWeights(),
      getAquaProSavings(),
      getAquaProPortfolioProtection(),
    ]);
    if (cwRes.status === "fulfilled") {
      setCouncilWeights(cwRes.value as { weights?: Record<string, CouncilWeightRow> });
    }
    if (svRes.status === "fulfilled") {
      setSavings(svRes.value as { total_saved_inr?: number });
    }
    if (pfRes.status === "fulfilled") {
      setPortfolioEval(pfRes.value as { holdings_count?: number; evaluations?: PortfolioEvaluationItem[] });
    }
  }

  useEffect(() => {
    void loadSideData();
    void (async () => {
      setLoading(true);
      try {
        const data = await evaluateAquaProProtection({
          symbol: "RELIANCE",
          avg_buy: 0,
          quantity: 0,
          use_ai_council: false,
        });
        setResult(data as EvalResult);
      } catch {
        // initial load best effort
      } finally {
        setLoading(false);
      }
    })();
  }, []);

  async function handleAnalyze(overrideSym?: string) {
    const target = (overrideSym || symbol).trim().toUpperCase();
    if (!target) return;
    setLoading(true);
    try {
      const data = await evaluateAquaProProtection({
        symbol: target,
        avg_buy: avgBuy ? Number(avgBuy) : 0,
        quantity: qty ? Number(qty) : 0,
        use_ai_council: useCouncil,
      });
      setResult(data as EvalResult);
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to analyze symbol");
    } finally {
      setLoading(false);
    }
  }

  async function handleSweep() {
    const val = Number(sweepProfit);
    if (!val || val <= 0) {
      toast.error("Enter a positive realized profit in ₹");
      return;
    }
    try {
      await sweepAquaProSavings({
        symbol: symbol.trim().toUpperCase() || "PORTFOLIO",
        realized_profit_inr: val,
        notes: "Manual 50/50 savings sweep",
      });
      toast.success("50% swept to savings vault!");
      setSweepProfit("");
      setSavings((await getAquaProSavings()) as { total_saved_inr?: number });
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to record savings sweep");
    }
  }

  const tech = result?.technicals;
  const dec = result?.decision;
  const tp = tech?.trade_plan;
  const chartSymbol = (tech?.symbol || symbol || "RELIANCE").replace(/\.(NS|BO)$/i, "").toUpperCase();

  return (
    <div className="p-4 sm:p-6 space-y-6 max-w-7xl mx-auto">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold flex items-center gap-2">
            <ShieldCheck className="h-6 w-6 text-primary" />
            Technicals & 8-Layer Capital Guard
          </h1>
          <p className="text-sm text-muted-foreground">
            20+ Technical Indicators, reversal detection, ATR targets, AI Council consensus, and 50/50 savings sweep.
          </p>
        </div>
      </div>

      {/* Analyzer Bar */}
      <Card>
        <CardContent className="pt-6">
          <div className="grid grid-cols-1 md:grid-cols-6 gap-3 items-end">
            <div className="md:col-span-2">
              <label className="text-xs text-muted-foreground">NSE Symbol</label>
              <Input
                value={symbol}
                onChange={(e) => setSymbol(e.target.value.toUpperCase())}
                placeholder="RELIANCE, NHPC, TCS..."
              />
            </div>
            <div>
              <label className="text-xs text-muted-foreground">Avg Buy ₹ (optional)</label>
              <Input
                type="number"
                value={avgBuy}
                onChange={(e) => setAvgBuy(e.target.value)}
                placeholder="0.00"
              />
            </div>
            <div>
              <label className="text-xs text-muted-foreground">Quantity (optional)</label>
              <Input
                type="number"
                value={qty}
                onChange={(e) => setQty(e.target.value)}
                placeholder="0"
              />
            </div>
            <label className="flex items-center gap-2 text-sm pb-2 cursor-pointer">
              <input
                type="checkbox"
                checked={useCouncil}
                onChange={(e) => setUseCouncil(e.target.checked)}
              />
              Include AI Council
            </label>
            <Button onClick={() => handleAnalyze()} disabled={loading}>
              {loading ? "Analyzing..." : "Run 20+ Indicators"}
            </Button>
          </div>
        </CardContent>
      </Card>

      {tech && dec && (
        <>
          <InteractiveStockChart
            symbol={chartSymbol}
            height={420}
            supportResistance={tech?.sr ? { support: tech.sr.support, resistance: tech.sr.resistance } : undefined}
          />
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
          {/* Verdict Card */}
          <Card className="lg:col-span-2">
            <CardHeader>
              <CardTitle className="flex items-center justify-between">
                <span>
                  {tech.symbol} — ₹{tech.price}
                </span>
                <div className="flex items-center gap-2">
                  <Badge variant="outline" title={dec.layer}>{formatLayerLabel(dec.layer)}</Badge>
                  <Badge className="text-base px-3 py-1">
                    {dec.action} ({dec.confidence}%)
                  </Badge>
                </div>
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-4">
              <p className="text-sm">{dec.reason}</p>
              <div className="grid grid-cols-2 md:grid-cols-4 gap-3 text-sm">
                <div className="p-3 rounded-lg bg-muted/50">
                  <div className="text-xs text-muted-foreground">Composite Score</div>
                  <div className="text-lg font-bold">{tech.score} / 100</div>
                  <div className="text-xs text-muted-foreground">{tech.signals?.bull_pct}% bullish</div>
                </div>
                <div className="p-3 rounded-lg bg-muted/50">
                  <div className="text-xs text-muted-foreground">Trend & Regime</div>
                  <div className="text-lg font-bold">{tech.trend_bias}</div>
                  <div className="text-xs text-muted-foreground">Market: {result.market?.regime}</div>
                </div>
                <div className="p-3 rounded-lg bg-muted/50">
                  <div className="text-xs text-muted-foreground">Reversal Odds</div>
                  <div className="text-lg font-bold">{tech.reversal_prob}%</div>
                  <div className="text-xs text-muted-foreground">RSI: {tech.rsi?.value}</div>
                </div>
                <div className="p-3 rounded-lg bg-muted/50">
                  <div className="text-xs text-muted-foreground">ATR Trade Plan</div>
                  <div className="text-sm font-semibold">SL ₹{tp?.sl_2atr} | T1 ₹{tp?.target_1}</div>
                  <div className="text-xs text-muted-foreground">R:R 1:{tp?.rr_ratio}</div>
                </div>
              </div>

              {/* Indicator Matrix */}
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs">
                <div className="p-2 border rounded">MACD: <b>{tech.macd?.signal}</b></div>
                <div className="p-2 border rounded">Supertrend: <b>{tech.supertrend?.signal}</b></div>
                <div className="p-2 border rounded">Ichimoku: <b>{tech.ichimoku?.signal}</b></div>
                <div className="p-2 border rounded">Parabolic SAR: <b>{tech.psar?.signal}</b></div>
                <div className="p-2 border rounded">ADX: <b>{tech.adx?.value} ({tech.adx?.signal})</b></div>
                <div className="p-2 border rounded">Stochastic: <b>{tech.stoch?.k} ({tech.stoch?.signal})</b></div>
                <div className="p-2 border rounded">CCI / %R: <b>{tech.cci?.value} / {tech.willr?.value}</b></div>
                <div className="p-2 border rounded">VWAP: <b>₹{tech.vwap?.value}</b></div>
                <div className="p-2 border rounded">BB Pos: <b>{tech.bb?.position}%</b></div>
                <div className="p-2 border rounded">OBV: <b>{tech.obv?.trend}</b></div>
                <div className="p-2 border rounded">Fib 61.8%: <b>₹{tech.fibonacci?.golden_ratio}</b></div>
                <div className="p-2 border rounded">S / R: <b>₹{tech.sr?.support} / ₹{tech.sr?.resistance}</b></div>
              </div>
            </CardContent>
          </Card>

          {/* AI Council & 50/50 Savings */}
          <div className="space-y-4">
            <Card>
              <CardHeader>
                <CardTitle className="text-base flex items-center gap-2">
                  <Cpu className="h-4 w-4 text-purple-500" />
                  Self-Learning AI Council
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-2 text-xs">
                {result.ai_council && (
                  <div className="p-2 rounded bg-muted mb-2">
                    Consensus: <b>{result.ai_council.action}</b> ({result.ai_council.confidence}%)
                  </div>
                )}
                {councilWeights?.weights ? (
                  Object.values(councilWeights.weights).map((w: CouncilWeightRow) => (
                    <div key={w.model_id} className="flex justify-between items-center border-b pb-1">
                      <span>
                        {w.model_id} {w.configured ? "✓" : "(key unset)"}
                      </span>
                      <span className="font-mono">
                        w={w.weight.toFixed(2)} | WR={w.win_rate_pct ?? "—"}%
                      </span>
                    </div>
                  ))
                ) : (
                  <p className="text-muted-foreground">
                    Enable &quot;Include AI Council&quot; above to view multi-model weights and consensus.
                  </p>
                )}
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle className="text-base flex items-center gap-2">
                  <PiggyBank className="h-4 w-4 text-emerald-500" />
                  50/50 Profit-to-Savings Vault
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-3 text-sm">
                <div className="flex justify-between">
                  <span className="text-muted-foreground">Total Protected Savings:</span>
                  <span className="font-bold text-emerald-500">
                    ₹{(savings?.total_saved_inr ?? 0).toLocaleString("en-IN")}
                  </span>
                </div>
                <div className="flex gap-2">
                  <Input
                    type="number"
                    placeholder="Realized profit ₹"
                    value={sweepProfit}
                    onChange={(e) => setSweepProfit(e.target.value)}
                  />
                  <Button variant="secondary" onClick={handleSweep}>
                    Sweep 50%
                  </Button>
                </div>
              </CardContent>
            </Card>
          </div>
        </div>
        </>
      )}

      {/* Portfolio Shield */}
      {portfolioEval && (
        <Card>
          <CardHeader>
            <CardTitle className="text-base flex items-center gap-2">
              <Activity className="h-4 w-4 text-cyan-500" />
              Portfolio 8-Layer Guard ({portfolioEval.holdings_count} active holdings)
            </CardTitle>
          </CardHeader>
          <CardContent>
            {portfolioEval.evaluations?.length === 0 ? (
              <p className="text-sm text-muted-foreground">
                No saved positions yet. Add manual positions or sync DhanHQ v2 holdings in Equity Portfolio Analysis.
              </p>
            ) : (
              <div className="space-y-2 text-sm">
                {portfolioEval.evaluations?.map((item: PortfolioEvaluationItem) => (
                  <div
                    key={item.position.symbol}
                    className="flex flex-wrap justify-between items-center gap-2 p-2 rounded border"
                  >
                    <div>
                      <b>{item.position.symbol}</b> ({item.position.category}) —{" "}
                      <span className={item.position.pnl_pct >= 0 ? "text-emerald-500 font-mono" : "text-rose-500 font-mono"}>
                        {item.position.pnl_pct >= 0 ? "+" : ""}
                        {item.position.pnl_pct}%
                      </span>
                    </div>
                    <div className="flex items-center gap-2">
                      <Badge variant="outline" title={item.decision.layer}>{formatLayerLabel(item.decision.layer)}</Badge>
                      <Badge>{item.decision.action}</Badge>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </CardContent>
        </Card>
      )}
    </div>
  );
}
