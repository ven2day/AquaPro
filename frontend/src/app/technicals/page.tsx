"use client";

import { useEffect, useState } from "react";
import dynamic from "next/dynamic";
import Link from "next/link";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button, buttonVariants } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { TickerSearch } from "@/components/TickerSearch";
import { evaluateAquaProProtection } from "@/lib/api";
import { toast } from "sonner";
import { ShieldCheck, Radar, Blocks, ArrowRight, Wallet } from "lucide-react";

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

type EvalResult = {
  technicals: TechnicalPayload;
  position: Record<string, unknown>;
  market: { regime?: string };
  ai_council: { action?: string; confidence?: number; reasons?: string[] } | null;
  decision: { layer?: string; action?: string; confidence?: number; reason?: string };
};

export default function TechnicalsGuardPage() {
  const [symbol, setSymbol] = useState("RELIANCE");
  const [avgBuy, setAvgBuy] = useState("");
  const [qty, setQty] = useState("");
  const [useCouncil, setUseCouncil] = useState(false);
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<EvalResult | null>(null);

  useEffect(() => {
    const params = typeof window !== "undefined" ? new URLSearchParams(window.location.search) : null;
    const initialSym = (params?.get("symbol") || params?.get("ticker") || "RELIANCE").trim().toUpperCase() || "RELIANCE";
    setSymbol(initialSym);
    void (async () => {
      setLoading(true);
      try {
        const evalRes = await evaluateAquaProProtection({
          symbol: initialSym,
          avg_buy: 0,
          quantity: 0,
          use_ai_council: false,
        });
        setResult(evalRes as EvalResult);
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
      const evalRes = await evaluateAquaProProtection({
        symbol: target,
        avg_buy: avgBuy ? Number(avgBuy) : 0,
        quantity: qty ? Number(qty) : 0,
        use_ai_council: useCouncil,
      });
      setResult(evalRes as EvalResult);
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to analyze symbol");
    } finally {
      setLoading(false);
    }
  }

  const tech = result?.technicals;
  const dec = result?.decision;
  const tp = tech?.trade_plan;
  const chartSymbol = (tech?.symbol || symbol || "RELIANCE").replace(/\.(NS|BO)$/i, "").toUpperCase();

  return (
    <div className="p-4 sm:p-6 space-y-6 max-w-7xl mx-auto">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold flex items-center gap-2">
            <ShieldCheck className="h-6 w-6 text-primary" />
            20+ Technicals &amp; Single-Stock Capital Guard
          </h1>
          <p className="text-sm text-muted-foreground mt-0.5">
            Deep indicator matrix, reversal odds, ATR trade plan, and 8-layer position guardrail for any NSE stock.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Link
            href={`/predictor?symbol=${encodeURIComponent(chartSymbol)}`}
            className={buttonVariants({ variant: "outline", size: "sm", className: "gap-1.5" })}
          >
            <Radar className="h-3.5 w-3.5 text-primary" />
            Move Predictor
          </Link>
          <Link
            href="/orderblocks"
            className={buttonVariants({ variant: "outline", size: "sm", className: "gap-1.5" })}
          >
            <Blocks className="h-3.5 w-3.5" />
            Order Blocks
          </Link>
          <Link
            href="/equity-portfolio-analysis?tab=guard"
            className={buttonVariants({ variant: "outline", size: "sm", className: "gap-1.5" })}
          >
            <Wallet className="h-3.5 w-3.5" />
            Portfolio Guard &amp; Vault
          </Link>
        </div>
      </div>

      {/* Focused Routing Banner */}
      <div className="rounded-lg border bg-muted/30 px-4 py-2.5 text-xs text-muted-foreground flex flex-wrap items-center justify-between gap-2">
        <span>
          Looking for the <b>5D / 10D / 20D Advance Move Predictor</b>, <b>Portfolio Guard &amp; 50/50 Vault</b>, or <b>AI Council Weights</b>? They now live in their dedicated sections.
        </span>
        <div className="flex flex-wrap items-center gap-3 font-medium text-primary">
          <Link href={`/predictor?symbol=${encodeURIComponent(chartSymbol)}`} className="hover:underline inline-flex items-center gap-1">
            Predictor <ArrowRight className="h-3 w-3" />
          </Link>
          <Link href="/equity-portfolio-analysis?tab=guard" className="hover:underline inline-flex items-center gap-1">
            Portfolio Guard <ArrowRight className="h-3 w-3" />
          </Link>
          <Link href="/signals?tab=council" className="hover:underline inline-flex items-center gap-1">
            AI Council <ArrowRight className="h-3 w-3" />
          </Link>
        </div>
      </div>

      {/* Single-Stock Technicals & 8-Layer Guard Bar */}
      <Card>
        <CardContent className="pt-6">
          <div className="grid grid-cols-1 md:grid-cols-6 gap-3 items-end">
            <div className="md:col-span-2">
              <label className="text-xs text-muted-foreground block mb-1">NSE Symbol</label>
              <TickerSearch
                value={symbol}
                onChange={(val) => setSymbol(val.toUpperCase())}
                placeholder="RELIANCE, NHPC, TCS..."
              />
            </div>
            <div>
              <label className="text-xs text-muted-foreground block mb-1">Avg Buy ₹ (optional)</label>
              <Input
                type="number"
                value={avgBuy}
                onChange={(e) => setAvgBuy(e.target.value)}
                placeholder="0.00"
              />
            </div>
            <div>
              <label className="text-xs text-muted-foreground block mb-1">Quantity (optional)</label>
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
            <Button onClick={() => void handleAnalyze()} disabled={loading}>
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
          <Card>
            <CardHeader>
              <CardTitle className="flex flex-wrap items-center justify-between gap-2">
                <span>
                  {tech.symbol} — ₹{tech.price}
                </span>
                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant="outline" title={dec.layer}>{formatLayerLabel(dec.layer)}</Badge>
                  <Badge className="text-base px-3 py-1">
                    {dec.action} ({dec.confidence}%)
                  </Badge>
                </div>
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-4">
              <p className="text-sm">{dec.reason}</p>

              {result.ai_council && (
                <div className="rounded-lg border border-purple-500/30 bg-purple-500/5 px-3 py-2 text-xs flex flex-wrap items-center justify-between gap-2">
                  <span>
                    AI Council Consensus: <b>{result.ai_council.action}</b> ({result.ai_council.confidence}%)
                  </span>
                  <Link href="/signals?tab=council" className="text-primary hover:underline font-medium">
                    View Model Weights →
                  </Link>
                </div>
              )}

              <div className="grid grid-cols-2 md:grid-cols-4 gap-3 text-sm">
                <div className="p-3 rounded-lg bg-muted/50">
                  <div className="text-xs text-muted-foreground">Composite Score</div>
                  <div className="text-lg font-bold">{tech.score} / 100</div>
                  <div className="text-xs text-muted-foreground">{tech.signals?.bull_pct}% bullish</div>
                </div>
                <div className="p-3 rounded-lg bg-muted/50">
                  <div className="text-xs text-muted-foreground">Trend &amp; Regime</div>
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

              {/* 20+ Indicator Matrix */}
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
        </>
      )}
    </div>
  );
}
