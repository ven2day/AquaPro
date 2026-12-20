"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import dynamic from "next/dynamic";
import { getSupportResistance } from "@/lib/api";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { TickerSearch } from "@/components/TickerSearch";
import { Badge } from "@/components/ui/badge";
import { Separator } from "@/components/ui/separator";
import { ArrowDown, ArrowUp, Target, Loader2, Minus, RefreshCw, Layers } from "lucide-react";
import { HelpSection } from "@/components/HelpSection";
import { strategiesHelp } from "@/lib/help-content";
import { toast } from "sonner";
import { errorMessage } from "@/lib/utils";

const InteractiveStockChart = dynamic(
  () => import("@/components/charts/InteractiveStockChart").then((m) => m.InteractiveStockChart),
  { ssr: false, loading: () => <div className="h-[380px] animate-pulse rounded-md bg-muted" /> },
);

interface SRLevel {
  level: number;
  strength: number;
  zone_low?: number;
  zone_high?: number;
  score?: number;
  distance_pct?: number;
  last_touch_date?: string | null;
  volume_confirmed?: boolean;
  role_flipped?: boolean;
  confluence?: string[];
}

interface PivotLevels {
  pivot: number;
  r1: number;
  r2: number;
  r3: number;
  s1: number;
  s2: number;
  s3: number;
}

interface SupportResistanceResponse {
  error?: string;
  ticker: string;
  period: string;
  data_points: number;
  current_price: number;
  period_high: number;
  period_low: number;
  data_source?: string | null;
  latest_bar?: string | null;
  support_resistance: {
    current_price: number;
    atr_14?: number;
    zone_width?: number;
    resistances: SRLevel[];
    supports: SRLevel[];
  };
  pivot_points: PivotLevels;
  pivot_based_on?: {
    date: string;
    high: number;
    low: number;
    close: number;
  };
  volume_profile?: {
    poc?: number | null;
    vah?: number | null;
    val?: number | null;
    vwap?: number | null;
  };
  trade_setup?: {
    bias: string;
    bounce_sl: number;
    target_r1: number;
    rr_to_r1: number;
  } | null;
  analysis: {
    nearest_support: number | null;
    nearest_resistance: number | null;
    distance_to_support_pct: number | null;
    distance_to_resistance_pct: number | null;
  };
}

const periods = [
  { value: "1mo", label: "1 Month" },
  { value: "3mo", label: "3 Months" },
  { value: "6mo", label: "6 Months" },
  { value: "1y", label: "1 Year" },
];

const formatInr = (val: number | null | undefined) =>
  val == null || !Number.isFinite(val)
    ? "—"
    : `₹${val.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

export function SupportResistancePanel({ initialTicker = "RELIANCE" }: { initialTicker?: string }) {
  const cleanInitial = (initialTicker || "RELIANCE").replace(/\.(NS|BO)$/i, "").toUpperCase();
  const [ticker, setTicker] = useState(cleanInitial);
  const [activeSymbol, setActiveSymbol] = useState(cleanInitial);
  const [period, setPeriod] = useState("3mo");
  const [loading, setLoading] = useState(false);
  const [srData, setSrData] = useState<SupportResistanceResponse | null>(null);

  const loadLevels = useCallback(async (sym: string, activePeriod: string, forceRefresh = false) => {
    const clean = sym.trim().replace(/\.(NS|BO)$/i, "").toUpperCase();
    if (!clean) return;
    setLoading(true);
    try {
      const sr = (await getSupportResistance(clean, activePeriod, 3, forceRefresh)) as SupportResistanceResponse;
      setSrData(sr);
      setActiveSymbol(clean);
    } catch (e) {
      toast.error(errorMessage(e, "Failed to calculate levels"));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (cleanInitial) {
      setTicker(cleanInitial);
      void loadLevels(cleanInitial, period, false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cleanInitial]);

  const handleCalculate = (e?: React.FormEvent, overridePeriod?: string, forceRefresh = false) => {
    if (e) e.preventDefault();
    const activePeriod = overridePeriod ?? period;
    void loadLevels(ticker, activePeriod, forceRefresh);
  };

  const chartSR = useMemo(() => {
    if (!srData || srData.error) return undefined;
    return {
      supports: srData.support_resistance.supports.map((s, idx) => ({ level: s.level, label: `S${idx + 1}` })),
      resistances: srData.support_resistance.resistances.map((r, idx) => ({ level: r.level, label: `R${idx + 1}` })),
      pivot: srData.pivot_points?.pivot,
    };
  }, [srData]);

  const chartTradePlan = useMemo(() => {
    if (!srData?.trade_setup) return undefined;
    return {
      entry: srData.current_price,
      stopLoss: srData.trade_setup.bounce_sl,
      target1: srData.trade_setup.target_r1,
    };
  }, [srData]);

  const ladderPct = useMemo(() => {
    if (!srData || srData.period_high <= srData.period_low) return 50;
    const raw = ((srData.current_price - srData.period_low) / (srData.period_high - srData.period_low)) * 100;
    return Math.max(0, Math.min(100, raw));
  }, [srData]);

  const pivots = srData?.pivot_points;
  const basedOn = srData?.pivot_based_on;

  return (
    <div className="space-y-6">
      <Card className="overflow-visible">
        <CardContent className="p-4 overflow-visible">
          <form onSubmit={(e) => handleCalculate(e)} className="flex flex-wrap gap-3 items-end">
            <div className="w-64">
              <label className="text-xs text-muted-foreground mb-1 block">Ticker Symbol</label>
              <TickerSearch
                value={ticker}
                onChange={(v) => setTicker(v.toUpperCase())}
                placeholder="Search stock (e.g., RELIANCE, INFOSYS)"
              />
            </div>
            <div className="flex flex-wrap gap-1">
              {periods.map((p) => (
                <Button
                  key={p.value}
                  type="button"
                  variant={period === p.value ? "default" : "outline"}
                  size="sm"
                  disabled={loading}
                  onClick={() => {
                    setPeriod(p.value);
                    void loadLevels(ticker, p.value, false);
                  }}
                >
                  {p.label}
                </Button>
              ))}
            </div>
            <Button type="submit" disabled={loading || !ticker.trim()}>
              {loading ? <Loader2 className="h-4 w-4 animate-spin mr-2" /> : <Target className="h-4 w-4 mr-2" />}
              Calculate Zones
            </Button>
            <Button
              type="button"
              variant="outline"
              size="icon"
              disabled={loading || !ticker.trim()}
              title="Force live OHLCV refresh"
              onClick={() => handleCalculate(undefined, period, true)}
            >
              <RefreshCw className={`h-4 w-4 ${loading ? "animate-spin" : ""}`} />
            </Button>
          </form>
        </CardContent>
      </Card>

      <InteractiveStockChart
        symbol={activeSymbol}
        height={380}
        defaultPeriod={period}
        supportResistance={chartSR}
        tradePlanLines={chartTradePlan}
      />

      {srData && !srData.error && (
        <>
          <Card>
            <CardContent className="p-4 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-3 text-sm">
                <div className="flex flex-wrap items-center gap-3">
                  <span className="font-bold text-base">{srData.ticker.replace(/\.(NS|BO)$/, "")}</span>
                  <span className="font-bold text-lg text-primary">{formatInr(srData.current_price)}</span>
                  {srData.support_resistance.atr_14 ? (
                    <Badge variant="outline" className="text-xs">
                      ATR(14): {formatInr(srData.support_resistance.atr_14)}
                    </Badge>
                  ) : null}
                  {srData.volume_profile?.poc ? (
                    <Badge variant="outline" className="text-xs">
                      POC: {formatInr(srData.volume_profile.poc)}
                    </Badge>
                  ) : null}
                  {srData.volume_profile?.vwap ? (
                    <Badge variant="outline" className="text-xs">
                      VWAP: {formatInr(srData.volume_profile.vwap)}
                    </Badge>
                  ) : null}
                </div>
                <div className="text-xs text-muted-foreground">
                  {srData.latest_bar ? `Bar: ${srData.latest_bar}` : ""}
                  {srData.data_source ? ` · Source: ${srData.data_source}` : ""}
                </div>
              </div>

              <div className="space-y-1">
                <div className="flex justify-between text-xs text-muted-foreground">
                  <span>{period.toUpperCase()} Low: {formatInr(srData.period_low)}</span>
                  <span>Position in Range: {ladderPct.toFixed(0)}%</span>
                  <span>{period.toUpperCase()} High: {formatInr(srData.period_high)}</span>
                </div>
                <div className="relative h-2.5 w-full rounded-full bg-gradient-to-r from-emerald-500/30 via-amber-500/20 to-rose-500/30 border">
                  <div
                    className="absolute top-1/2 -translate-y-1/2 -translate-x-1/2 h-4 w-2 rounded-sm bg-primary shadow"
                    style={{ left: `${ladderPct}%` }}
                    title={`CMP ${formatInr(srData.current_price)}`}
                  />
                </div>
              </div>
            </CardContent>
          </Card>

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
            <Card>
              <CardHeader className="pb-3">
                <CardTitle className="text-lg flex items-center justify-between gap-2">
                  <span className="flex items-center gap-2">
                    <Layers className="h-4 w-4 text-primary" />
                    ATR Support &amp; Resistance Zones
                  </span>
                  <Badge variant="outline" className="bg-primary/10 text-primary border-primary/30 whitespace-nowrap">
                    {periods.find((p) => p.value === srData.period)?.label || srData.period}
                  </Badge>
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-4">
                <div>
                  <h3 className="text-sm font-semibold text-red-600 mb-2 flex items-center gap-1">
                    <ArrowUp className="h-4 w-4" /> Resistance Zones
                  </h3>
                  <div className="space-y-2">
                    {srData.support_resistance.resistances.length > 0 ? (
                      srData.support_resistance.resistances.map((r, i: number) => (
                        <div key={i} className="p-3 rounded-lg bg-red-50 border border-red-100 dark:bg-red-950/40 dark:border-red-800 space-y-1.5">
                          <div className="flex items-center justify-between">
                            <div className="flex items-center gap-3">
                              <Badge variant="outline" className="bg-red-100 text-red-700 border-red-200 dark:bg-red-950/40 dark:text-red-300 dark:border-red-800">
                                R{i + 1}
                              </Badge>
                              <div>
                                <span className="font-sans font-semibold text-lg">{formatInr(r.level)}</span>
                                {r.zone_low != null && r.zone_high != null && (
                                  <span className="text-xs text-muted-foreground block">
                                    Zone: {formatInr(r.zone_low)} – {formatInr(r.zone_high)}
                                  </span>
                                )}
                              </div>
                            </div>
                            <div className="text-right">
                              <span className="text-sm font-medium text-red-600">
                                +{((r.level - srData.current_price) / srData.current_price * 100).toFixed(2)}% away
                              </span>
                              <span className="text-xs text-muted-foreground block">
                                {r.strength}x touched{r.last_touch_date ? ` · ${r.last_touch_date}` : ""}
                              </span>
                            </div>
                          </div>
                          {(r.volume_confirmed || r.role_flipped || (r.confluence && r.confluence.length > 0)) && (
                            <div className="flex flex-wrap gap-1 pt-0.5">
                              {r.volume_confirmed && <Badge variant="secondary" className="text-[10px]">Vol Confirmed</Badge>}
                              {r.confluence?.map((tag) => (
                                <Badge key={tag} variant="outline" className="text-[10px]">{tag}</Badge>
                              ))}
                            </div>
                          )}
                        </div>
                      ))
                    ) : (
                      <p className="text-sm text-muted-foreground">No resistance zones above CMP (near period high)</p>
                    )}
                  </div>
                </div>

                <div className="flex items-center gap-2 py-1">
                  <Minus className="h-4 w-4 text-muted-foreground" />
                  <Separator className="flex-1" />
                  <span className="font-sans font-bold text-sm bg-muted px-3 py-1 rounded">
                    CMP {formatInr(srData.current_price)}
                  </span>
                  <Separator className="flex-1" />
                  <Minus className="h-4 w-4 text-muted-foreground" />
                </div>

                <div>
                  <h3 className="text-sm font-semibold text-green-600 mb-2 flex items-center gap-1">
                    <ArrowDown className="h-4 w-4" /> Support Zones
                  </h3>
                  <div className="space-y-2">
                    {srData.support_resistance.supports.length > 0 ? (
                      srData.support_resistance.supports.map((s, i: number) => (
                        <div key={i} className="p-3 rounded-lg bg-green-50 border border-green-100 dark:bg-green-950/40 dark:border-green-800 space-y-1.5">
                          <div className="flex items-center justify-between">
                            <div className="flex items-center gap-3">
                              <Badge variant="outline" className="bg-green-100 text-green-700 border-green-200 dark:bg-green-950/40 dark:text-green-300 dark:border-green-800">
                                S{i + 1}
                              </Badge>
                              <div>
                                <span className="font-sans font-semibold text-lg">{formatInr(s.level)}</span>
                                {s.zone_low != null && s.zone_high != null && (
                                  <span className="text-xs text-muted-foreground block">
                                    Zone: {formatInr(s.zone_low)} – {formatInr(s.zone_high)}
                                  </span>
                                )}
                              </div>
                            </div>
                            <div className="text-right">
                              <span className="text-sm font-medium text-green-600">
                                -{((srData.current_price - s.level) / srData.current_price * 100).toFixed(2)}% away
                              </span>
                              <span className="text-xs text-muted-foreground block">
                                {s.strength}x touched{s.last_touch_date ? ` · ${s.last_touch_date}` : ""}
                              </span>
                            </div>
                          </div>
                          {(s.volume_confirmed || s.role_flipped || (s.confluence && s.confluence.length > 0)) && (
                            <div className="flex flex-wrap gap-1 pt-0.5">
                              {s.volume_confirmed && <Badge variant="secondary" className="text-[10px]">Vol Confirmed</Badge>}
                              {s.confluence?.map((tag) => (
                                <Badge key={tag} variant="outline" className="text-[10px]">{tag}</Badge>
                              ))}
                            </div>
                          )}
                        </div>
                      ))
                    ) : (
                      <p className="text-sm text-muted-foreground">No support zones below CMP (near period low)</p>
                    )}
                  </div>
                </div>

                {srData.analysis.nearest_support && srData.analysis.nearest_resistance && (
                  <div className="mt-2 p-3 rounded-lg bg-muted/50 text-sm space-y-1">
                    <p className="font-medium">Actionable Setup Summary:</p>
                    <p>
                      Price is <span className="font-semibold">{srData.analysis.distance_to_support_pct}%</span> above S1 ({formatInr(srData.analysis.nearest_support)}) and{" "}
                      <span className="font-semibold">{srData.analysis.distance_to_resistance_pct}%</span> below R1 ({formatInr(srData.analysis.nearest_resistance)}).
                      {srData.trade_setup ? (
                        <>
                          {" "}Bounce SL: <span className="font-semibold">{formatInr(srData.trade_setup.bounce_sl)}</span> · Target R1: <span className="font-semibold">{formatInr(srData.trade_setup.target_r1)}</span> (R:R 1:{srData.trade_setup.rr_to_r1}).
                        </>
                      ) : null}
                    </p>
                  </div>
                )}
              </CardContent>
            </Card>

            {pivots && (
              <Card>
                <CardHeader className="pb-3">
                  <CardTitle className="text-lg flex items-center justify-between gap-2">
                    <span>
                      Daily Pivot Points
                      <span className="ml-2 text-sm font-normal text-amber-700">· Floor Pivots</span>
                    </span>
                    {basedOn?.date && <Badge variant="outline" className="whitespace-nowrap">Based on {basedOn.date}</Badge>}
                  </CardTitle>
                  {basedOn && (
                    <p className="text-xs text-muted-foreground">
                      Completed session: H {formatInr(basedOn.high)} | L {formatInr(basedOn.low)} | C {formatInr(basedOn.close)}
                    </p>
                  )}
                </CardHeader>
                <CardContent>
                  <div className="space-y-2">
                    {[
                      { label: "PR3", value: pivots.r3, color: "bg-red-100 text-red-700 border-red-200 dark:bg-red-950/40 dark:text-red-300 dark:border-red-800" },
                      { label: "PR2", value: pivots.r2, color: "bg-red-50 text-red-600 border-red-100 dark:bg-red-950/40 dark:text-red-300 dark:border-red-800" },
                      { label: "PR1", value: pivots.r1, color: "bg-red-50/50 text-red-500 border-red-100/50 dark:bg-red-950/20 dark:text-red-400 dark:border-red-800/50" },
                      { label: "PP", value: pivots.pivot, color: "bg-blue-100 text-blue-700 border-blue-200 dark:bg-blue-950/40 dark:text-blue-300 dark:border-blue-800" },
                      { label: "PS1", value: pivots.s1, color: "bg-green-50/50 text-green-500 border-green-100/50 dark:bg-green-950/20 dark:text-green-400 dark:border-green-800/50" },
                      { label: "PS2", value: pivots.s2, color: "bg-green-50 text-green-600 border-green-100 dark:bg-green-950/40 dark:text-green-300 dark:border-green-800" },
                      { label: "PS3", value: pivots.s3, color: "bg-green-100 text-green-700 border-green-200 dark:bg-green-950/40 dark:text-green-300 dark:border-green-800" },
                    ].map((item) => {
                      const diff = ((item.value - srData.current_price) / srData.current_price) * 100;
                      const isCurrentNear = Math.abs(diff) < 0.5;
                      return (
                        <div
                          key={item.label}
                          className={`flex items-center justify-between p-2.5 rounded-lg border ${isCurrentNear ? "ring-2 ring-blue-400" : ""}`}
                        >
                          <div className="flex items-center gap-3">
                            <Badge variant="outline" className={item.color}>
                              {item.label}
                            </Badge>
                            <span className="font-sans font-semibold">{formatInr(item.value)}</span>
                          </div>
                          <span className={`text-sm ${diff >= 0 ? "text-red-500" : "text-green-500"}`}>
                            {diff >= 0 ? "+" : ""}{diff.toFixed(2)}%
                          </span>
                        </div>
                      );
                    })}
                  </div>

                  <div className="mt-4 p-3 rounded-lg bg-muted/50 text-sm">
                    <p className="font-medium mb-1">Pivot Point Strategy:</p>
                    <ul className="space-y-1 text-muted-foreground">
                      <li>Price above PP ({formatInr(pivots.pivot)}): Bullish intraday bias, target PR1/PR2</li>
                      <li>Price below PP: Bearish intraday bias, target PS1/PS2</li>
                      <li>PR1/PS1: Primary target / trailing stop level</li>
                      <li>PR3/PS3: Statistical extreme — watch for mean-reversion</li>
                    </ul>
                  </div>
                </CardContent>
              </Card>
            )}
          </div>
        </>
      )}

      {srData?.error && (
        <Card className="border-red-200">
          <CardContent className="p-4 text-red-600">{srData.error}</CardContent>
        </Card>
      )}

      <HelpSection title="How to Use Support & Resistance" items={strategiesHelp} />
    </div>
  );
}
