"use client";

import { useCallback, useEffect, useState } from "react";
import { getMonthlySeasonality, getDayOfWeek, getSectorRotation, backtestSeasonal } from "@/lib/api";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button, buttonVariants } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { TickerSearch } from "@/components/TickerSearch";
import { HelpSection } from "@/components/HelpSection";
import { Loader2, BarChart3, TrendingUp, TrendingDown, Target, ArrowLeft, AlertCircle, Calendar } from "lucide-react";
import Link from "next/link";
import { toast } from "sonner";
import { statusColors, splitStatusColor } from "@/lib/status-colors";
import { errorMessage } from "@/lib/utils";

// Response shapes from backend/cyclical.py. The stock endpoints return
// `{ error }` alone when yfinance has too little history.

/** One month's stats from analyze_monthly_seasonality(). */
interface MonthStats {
  month: number;
  month_name: string;
  avg_return_pct: number;
  win_rate: number;
  best_return: number;
  worst_return: number;
  sample_years: number;
  yearly_returns?: Record<string, number>;
  current_year_return_pct?: number | null;
  current_year_diff_pct?: number | null;
  signal: "BULLISH" | "BEARISH" | "NEUTRAL";
}

interface CurrentYearMonth {
  month: number;
  month_name: string;
  return_pct: number;
  start_price: number;
  end_price: number;
  trading_days: number;
  historical_avg_pct?: number;
  vs_historical_pct?: number | null;
  signal: "BULLISH" | "BEARISH" | "NEUTRAL";
}

interface CurrentYearSummary {
  year: number;
  ytd_return_pct: number;
  start_date: string;
  latest_date: string;
  start_price: number;
  latest_price: number;
  trading_days: number;
  positive_months: number;
  negative_months: number;
  best_month: CurrentYearMonth | null;
  worst_month: CurrentYearMonth | null;
  months: CurrentYearMonth[];
}

/** GET /api/strategies/cyclical/monthly/{ticker} */
interface MonthlySeasonality {
  error?: string;
  ticker: string;
  years_analyzed: number;
  years_list?: number[];
  scope?: string;
  current_year_num?: number;
  data_as_of?: string;
  current_year?: CurrentYearSummary | null;
  months: MonthStats[];
  current_month: MonthStats | null;
  best_months: MonthStats[];
  worst_months: MonthStats[];
}

/** One weekday's stats from analyze_day_of_week(). */
interface DayStats {
  day: number;
  day_name: "Monday" | "Tuesday" | "Wednesday" | "Thursday" | "Friday";
  avg_return_pct: number;
  win_rate: number;
  sample_size: number;
}

/** GET /api/strategies/cyclical/day-of-week/{ticker} */
interface DayOfWeekPattern {
  error?: string;
  ticker: string;
  period_months: number;
  scope?: string;
  current_year?: number;
  start_date?: string;
  end_date?: string;
  days: DayStats[];
}

/** One sector from analyze_sector_rotation(). */
interface SectorPerformance {
  sector: string;
  avg_return_pct: number;
  stocks_analyzed: number;
  top_stocks: string[];
  signal: "STRONG" | "BULLISH" | "BEARISH" | "WEAK";
}

/** GET /api/strategies/cyclical/sector-rotation */
interface SectorRotation {
  period_months: number;
  scope?: string;
  year?: number;
  start_date?: string | null;
  end_date?: string | null;
  sectors: SectorPerformance[];
  top_sectors: SectorPerformance[];
  bottom_sectors: SectorPerformance[];
}

/** One trade from backtest_seasonal_strategy(). */
interface SeasonalTrade {
  entry_date: string;
  exit_date: string;
  entry_price: number;
  exit_price: number;
  pnl_pct: number;
  result: "win" | "loss";
}

/** POST /api/strategies/cyclical/backtest-seasonal */
interface SeasonalBacktest {
  error?: string;
  ticker: string;
  strategy: string;
  years: number;
  total_trades: number;
  winning_trades: number;
  losing_trades: number;
  win_rate: number;
  total_return_pct: number;
  avg_return_per_trade: number;
  trades: SeasonalTrade[];
}

type StockHorizon = "ytd" | "1y" | "3y" | "5y";
type SectorHorizon = "ytd" | "1m" | "3m" | "6m" | "1y";

// "+1.2%" for a gain, "-0.4%" for a loss
function signedPct(n: number): string {
  return `${n >= 0 ? "+" : ""}${n}%`;
}

function generateInsight(data: MonthlySeasonality): string {
  if (!data || !data.months || data.months.length === 0) return "";

  const months = data.months;
  const best = data.best_months || [];
  const worst = data.worst_months || [];
  const current = data.current_month;
  const currentMonthName = current?.month_name || "";

  const bullishMonths = months.filter((m) => m.signal === "BULLISH");
  const bearishMonths = months.filter((m) => m.signal === "BEARISH");

  const lines: string[] = [];

  if (data.scope === "ytd" && data.current_year) {
    const cy = data.current_year;
    lines.push(
      `${cy.year} YTD Performance: ${signedPct(cy.ytd_return_pct)} (₹${cy.start_price} on ${cy.start_date} → ₹${cy.latest_price} on ${cy.latest_date}) with ${cy.positive_months} green month(s) and ${cy.negative_months} red month(s).`
    );
  }

  // Best months
  if (best.length > 0) {
    const bestNames = best.map((m) => `${m.month_name} (${signedPct(m.avg_return_pct)}, ${m.win_rate}% win rate)`).join(", ");
    lines.push(`${data.scope === "ytd" ? "Strongest months this year" : "Historically strongest months"}: ${bestNames}.`);
  }

  // Worst months
  if (worst.length > 0) {
    const worstNames = worst.map((m) => `${m.month_name} (${signedPct(m.avg_return_pct)})`).join(", ");
    lines.push(`Weakest months: ${worstNames}. Avoid fresh entries or consider hedging during these periods.`);
  }

  // Bullish/bearish count
  if (data.scope !== "ytd") {
    if (bullishMonths.length > 0) {
      lines.push(`${bullishMonths.length} out of 12 months show a bullish pattern (avg return >1% and win rate >60%).`);
    }
    if (bearishMonths.length > 0) {
      lines.push(`${bearishMonths.length} months show a bearish pattern — historically negative returns with <40% win rate.`);
    }
  }

  // Current month insight
  if (current) {
    const cyPart =
      current.current_year_return_pct !== undefined && current.current_year_return_pct !== null && data.scope !== "ytd"
        ? ` (${data.current_year_num || new Date().getFullYear()} actual so far: ${signedPct(current.current_year_return_pct)}).`
        : ".";
    if (current.signal === "BULLISH") {
      lines.push(`Current month (${currentMonthName}): BULLISH — averages ${signedPct(current.avg_return_pct)} with ${current.win_rate}% win rate${cyPart}`);
    } else if (current.signal === "BEARISH") {
      lines.push(`Current month (${currentMonthName}): BEARISH — averages ${signedPct(current.avg_return_pct)}${cyPart} Consider tightening stop-losses.`);
    } else {
      lines.push(`Current month (${currentMonthName}): NEUTRAL — avg ${signedPct(current.avg_return_pct)}, ${current.win_rate}% win rate${cyPart}`);
    }
  }

  // Best entry timing
  if (data.scope !== "ytd" && best.length > 0 && worst.length > 0) {
    const bestBuyMonth = worst[worst.length - 1];
    const bestSellMonth = best[0];
    if (bestBuyMonth && bestSellMonth && bestBuyMonth.month !== bestSellMonth.month) {
      lines.push(`Suggested seasonal strategy: Buy in ${bestBuyMonth.month_name} (historically weakest) and sell in ${bestSellMonth.month_name} (historically strongest). Use the backtest below to validate this.`);
    }
  }

  return lines.join("\n\n");
}

function generateDowInsight(data: DayOfWeekPattern): string {
  if (!data || !data.days || data.days.length === 0) return "";

  const days = data.days;
  const bestDay = [...days].sort((a, b) => b.avg_return_pct - a.avg_return_pct)[0];
  const worstDay = [...days].sort((a, b) => a.avg_return_pct - b.avg_return_pct)[0];

  const lines: string[] = [];

  if (bestDay) {
    lines.push(`Best day to buy: ${bestDay.day_name} — avg return ${signedPct(bestDay.avg_return_pct)}, ${bestDay.win_rate}% of ${bestDay.day_name}s are positive.`);
  }
  if (worstDay && worstDay.avg_return_pct < 0) {
    lines.push(`Weakest day: ${worstDay.day_name} — avg return ${worstDay.avg_return_pct}%. Avoid placing new buy orders on ${worstDay.day_name}s if possible.`);
  }

  const mondayData = days.find((d) => d.day_name === "Monday");
  const fridayData = days.find((d) => d.day_name === "Friday");
  if (mondayData && fridayData) {
    if (mondayData.avg_return_pct < 0 && fridayData.avg_return_pct > 0) {
      lines.push("Pattern: Weak Mondays + Strong Fridays — suggests weekend gap-down risk and Friday buying pressure. Consider entering positions on Monday dips and booking profits on Fridays.");
    } else if (mondayData.avg_return_pct > 0 && fridayData.avg_return_pct < 0) {
      lines.push("Pattern: Strong Mondays + Weak Fridays — Monday gap-up momentum fades by Friday. Consider entering early in the week.");
    }
  }

  return lines.join("\n\n");
}

interface EntryExitWindow {
  type: "entry" | "profit" | "avoid";
  title: string;
  months: string[];
  reasoning: string;
  confidence: "High" | "Medium" | "Low";
  expectedReturn: string;
}

function generateEntryExitWindows(data: MonthlySeasonality): { windows: EntryExitWindow[]; summary: string } | null {
  if (!data || !data.months || data.months.length === 0) return null;

  const months = data.months;
  const currentMonth = new Date().getMonth() + 1;
  const currentMonthData = months.find((m) => m.month === currentMonth);

  const strongBull = months.filter((m) => m.signal === "BULLISH");
  const strongBear = months.filter((m) => m.signal === "BEARISH");

  const windows: EntryExitWindow[] = [];

  if (strongBull.length > 0 && data.scope !== "ytd") {
    const entryMonths = strongBull.map((m) => {
      const prevMonth = m.month === 1 ? 12 : m.month - 1;
      const prevData = months.find((x) => x.month === prevMonth);
      return prevData || m;
    });
    const uniqueEntryMonthNames = entryMonths.map((m) => String(m.month_name)).filter((v: string, i: number, a: string[]) => a.indexOf(v) === i);
    const targetMonthNames = strongBull.map((m) => m.month_name).join(", ");

    windows.push({
      type: "entry",
      title: "ENTRY Window",
      months: uniqueEntryMonthNames,
      reasoning: `Enter positions in these months to capture the rally that historically follows in ${targetMonthNames}. Prices tend to be relatively lower before the bullish months begin.`,
      confidence: strongBull.length >= 2 ? "High" : "Medium",
      expectedReturn: `+${strongBull.reduce((s: number, m) => s + m.avg_return_pct, 0).toFixed(1)}% combined from the bullish months`,
    });
  }

  if (strongBull.length > 0) {
    const exitMonthNames = strongBull.map((m) => m.month_name);
    const bullReturns = strongBull.map((m) => m.avg_return_pct);
    const lowReturn = Math.min(...bullReturns);
    const highReturn = Math.max(...bullReturns);
    windows.push({
      type: "profit",
      title: "BOOK PROFITS Window",
      months: exitMonthNames,
      reasoning: data.scope === "ytd"
        ? `Strongest gain months in ${data.current_year_num || new Date().getFullYear()} YTD.`
        : `Book profits during or at the end of these months. Historically the strongest months — prices tend to peak here before pulling back.`,
      confidence: strongBull.length >= 2 ? "High" : "Medium",
      expectedReturn: lowReturn === highReturn
        ? `Capture the +${lowReturn}% seasonal rally`
        : `Capture the +${lowReturn}% to +${highReturn}% seasonal rally`,
    });
  }

  if (strongBear.length > 0) {
    const avoidMonths = strongBear.map((m) => m.month_name);
    const combinedDrawdown = Math.abs(strongBear.reduce((s: number, m) => s + m.avg_return_pct, 0)).toFixed(1);
    windows.push({
      type: "avoid",
      title: "AVOID / HEDGE Window",
      months: avoidMonths,
      reasoning: `Weak months with historically negative returns. Reduce exposure, tighten stop-losses, or hedge positions.`,
      confidence: strongBear.length >= 2 ? "High" : "Medium",
      expectedReturn: `Avoid ~${combinedDrawdown}% combined seasonal drawdown`,
    });
  }

  const accumulate = months.filter((m) => m.avg_return_pct >= -1 && m.avg_return_pct <= 0.5 && m.win_rate >= 45 && m.win_rate <= 55);
  if (data.scope !== "ytd" && accumulate.length > 0 && accumulate.length <= 4) {
    windows.push({
      type: "entry",
      title: "ACCUMULATE Window",
      months: accumulate.map((m) => m.month_name),
      reasoning: `Sideways/consolidation months. Good for gradual accumulation (SIP or staggered buying) as prices are neither strongly up nor down.`,
      confidence: "Low",
      expectedReturn: "Flat to slightly positive — use for building positions cheaply",
    });
  }

  let summary = "";
  if (currentMonthData) {
    const nextMonth = currentMonth === 12 ? 1 : currentMonth + 1;
    const nextMonthData = months.find((m) => m.month === nextMonth);
    const next2Month = nextMonth === 12 ? 1 : nextMonth + 1;
    const next2MonthData = months.find((m) => m.month === next2Month);

    summary = `RIGHT NOW (${currentMonthData.month_name}): `;

    if (currentMonthData.signal === "BULLISH") {
      summary += `Strong month (+${currentMonthData.avg_return_pct}%). Hold existing positions and ride momentum.`;
      if (nextMonthData && nextMonthData.avg_return_pct < 0) {
        summary += ` However, ${nextMonthData.month_name} tends to be weak — consider booking partial profits by end of this month.`;
      }
    } else if (currentMonthData.signal === "BEARISH") {
      summary += `Weak month (${currentMonthData.avg_return_pct}%). Avoid new entries. `;
      if (nextMonthData && nextMonthData.avg_return_pct > 0) {
        summary += `Good news: ${nextMonthData.month_name} tends to recover (+${nextMonthData.avg_return_pct}%). Start building positions towards end of this month.`;
      } else {
        summary += `Wait for a bullish confirmation before entering.`;
      }
    } else {
      summary += `Neutral month — no strong seasonal edge. `;
      if (nextMonthData && nextMonthData.signal === "BULLISH") {
        summary += `But ${nextMonthData.month_name} is historically bullish (+${nextMonthData.avg_return_pct}%).`;
      } else if (nextMonthData && nextMonthData.signal === "BEARISH") {
        summary += `And ${nextMonthData.month_name} tends to be weak.`;
      } else {
        summary += `Focus on technical & live signals rather than seasonality this month.`;
      }
    }

    if (nextMonthData && next2MonthData && data.scope !== "ytd") {
      const outlook3m = currentMonthData.avg_return_pct + nextMonthData.avg_return_pct + next2MonthData.avg_return_pct;
      summary += `\n\n3-Month Outlook (${currentMonthData.month_name} to ${next2MonthData.month_name}): ${outlook3m >= 0 ? "+" : ""}${outlook3m.toFixed(1)}% expected based on seasonal patterns.`;
    }
  }

  return { windows, summary };
}

const signalColors: Record<string, string> = {
  BULLISH: statusColors.bullish,
  BEARISH: statusColors.bearish,
  NEUTRAL: statusColors.neutral,
  STRONG: "bg-green-100 text-green-800 border-green-300 dark:bg-green-950/40 dark:text-green-300 dark:border-green-800",
  WEAK: "bg-red-100 text-red-800 border-red-300 dark:bg-red-950/40 dark:text-red-300 dark:border-red-800",
};

const cyclicalHelp = [
  {
    question: "How do I see Current Year (2026 YTD) vs Last 5 Years?",
    answer: "By default, AquaPro fetches 5 years of daily prices and displays BOTH the 2026 Year-to-Date (YTD) breakdown card AND a '2026 Return' vs '5Y Avg' column in the Monthly Seasonality table.\n\nUse the horizon pills at the top (This Year 2026 YTD · 1Y · 3Y · 5Y) to isolate Monthly Returns and Day-of-Week patterns purely to 2026 YTD or any lookback window. Sector Rotation also defaults to 2026 YTD so you see which NSE sectors led this year.",
  },
  {
    question: "What is monthly seasonality?",
    answer: "Stocks often follow repeating monthly patterns. For example, RELIANCE might historically rally in October-December (festive season, strong demand) and dip in March (financial year-end selling). By analyzing multi-year monthly returns alongside current-year YTD returns, you can spot whether this year matches or diverges from seasonal norms.\n\nBULLISH = avg return >1% AND win rate >60%\nBEARISH = avg return <-1% AND win rate <40%\nNEUTRAL = everything else",
  },
  {
    question: "How to use the seasonal backtest?",
    answer: "If the monthly analysis shows RELIANCE is bullish in Jan and bearish in Mar:\n  1. Set Buy Months = 1 (January)\n  2. Set Sell Months = 3 (March)\n  3. Click Backtest Strategy\n  4. Inspect total return, win rate, and year-by-year trades over the last 5 years.",
  },
];

const QUICK_CYCLICAL_TICKERS = ["RELIANCE", "TCS", "HDFCBANK", "INFY", "ICICIBANK", "SBIN"];

export default function CyclicalPage() {
  const currentYear = new Date().getFullYear();
  const [ticker, setTicker] = useState("RELIANCE");
  const [stockHorizon, setStockHorizon] = useState<StockHorizon>("5y");
  const [sectorHorizon, setSectorHorizon] = useState<SectorHorizon>("ytd");
  const [loading, setLoading] = useState(false);
  const [monthlyData, setMonthlyData] = useState<MonthlySeasonality | null>(null);
  const [monthlyError, setMonthlyError] = useState<string | null>(null);
  const [dowData, setDowData] = useState<DayOfWeekPattern | null>(null);
  const [dowError, setDowError] = useState<string | null>(null);
  const [sectorData, setSectorData] = useState<SectorRotation | null>(null);
  const [sectorError, setSectorError] = useState<string | null>(null);
  const [sectorLoading, setSectorLoading] = useState(false);
  const [backtestResult, setBacktestResult] = useState<SeasonalBacktest | null>(null);
  const [buyMonths, setBuyMonths] = useState("");
  const [sellMonths, setSellMonths] = useState("");

  const runAnalyze = useCallback(async (targetTicker: string, horizon: StockHorizon) => {
    const clean = targetTicker.trim();
    if (!clean) return;
    setLoading(true);
    setMonthlyError(null);
    setDowError(null);
    setBacktestResult(null);

    const isYtd = horizon === "ytd";
    const yearsParam = horizon === "1y" ? 1 : horizon === "3y" ? 3 : 5;
    const dowMonths = horizon === "1y" ? 12 : horizon === "3y" ? 36 : horizon === "5y" ? 60 : 6;

    const [monthlyRes, dowRes] = await Promise.allSettled([
      getMonthlySeasonality(clean, yearsParam, isYtd),
      getDayOfWeek(clean, dowMonths, isYtd),
    ]);

    if (monthlyRes.status === "fulfilled") {
      const monthly = monthlyRes.value as MonthlySeasonality;
      if (monthly?.error) {
        setMonthlyData(null);
        setMonthlyError(monthly.error);
      } else {
        setMonthlyData(monthly);
        if (monthly.worst_months?.length > 0) {
          setBuyMonths(monthly.worst_months.map((m) => m.month).join(","));
        }
        if (monthly.best_months?.length > 0) {
          setSellMonths(monthly.best_months.map((m) => m.month).join(","));
        }
      }
    } else {
      const msg = errorMessage(monthlyRes.reason, "Failed to analyze monthly seasonality");
      setMonthlyData(null);
      setMonthlyError(msg);
      toast.error(msg);
    }

    if (dowRes.status === "fulfilled") {
      const dow = dowRes.value as DayOfWeekPattern;
      if (dow?.error) {
        setDowData(null);
        setDowError(dow.error);
      } else {
        setDowData(dow);
      }
    } else {
      const msg = errorMessage(dowRes.reason, "Failed to analyze day-of-week pattern");
      setDowData(null);
      setDowError(msg);
      toast.error(msg);
    }

    setLoading(false);
  }, []);

  const handleAnalyze = () => void runAnalyze(ticker, stockHorizon);

  const handleHorizonChange = (next: StockHorizon) => {
    setStockHorizon(next);
    if (ticker.trim()) {
      void runAnalyze(ticker, next);
    }
  };

  const handleSectorScan = useCallback(async (horizon: SectorHorizon) => {
    setSectorHorizon(horizon);
    setSectorLoading(true);
    setSectorError(null);
    const isYtd = horizon === "ytd";
    const months = horizon === "1m" ? 1 : horizon === "6m" ? 6 : horizon === "1y" ? 12 : 3;
    try {
      const data = (await getSectorRotation(months, isYtd)) as SectorRotation;
      setSectorData(data);
    } catch (e) {
      const msg = errorMessage(e, "Failed to load sectors");
      setSectorError(msg);
      toast.error(msg);
    } finally {
      setSectorLoading(false);
    }
  }, []);

  useEffect(() => {
    void runAnalyze("RELIANCE", "5y");
    void handleSectorScan("ytd");
  }, [runAnalyze, handleSectorScan]);

  const handleBacktest = async () => {
    if (!ticker.trim() || !buyMonths || !sellMonths) {
      toast.error("Enter ticker, buy months, and sell months");
      return;
    }
    try {
      const result = (await backtestSeasonal(ticker.trim(), buyMonths, sellMonths, 5)) as SeasonalBacktest;
      setBacktestResult(result);
    } catch (e) {
      toast.error(errorMessage(e, "Backtest failed"));
    }
  };

  const cy = monthlyData?.current_year;

  return (
    <div className="p-6 space-y-6">
      <div className="flex items-center gap-3">
        <Link href="/strategies" className={buttonVariants({ variant: "ghost", size: "sm" })}>
          <ArrowLeft className="h-4 w-4 mr-1" /> Strategies
        </Link>
        <div>
          <h1 className="text-2xl font-bold">Cyclical Patterns</h1>
          <p className="text-sm text-muted-foreground">
            {currentYear} YTD performance vs multi-year monthly seasonality, day-of-week patterns, and sector rotation. All FREE.
          </p>
        </div>
      </div>

      <Tabs defaultValue="stock">
        <TabsList>
          <TabsTrigger value="stock">Stock Seasonality</TabsTrigger>
          <TabsTrigger value="sectors">Sector Rotation ({currentYear} YTD)</TabsTrigger>
        </TabsList>

        {/* Stock Seasonality Tab */}
        <TabsContent value="stock" className="space-y-4">
          <Card className="overflow-visible">
            <CardContent className="p-4 overflow-visible space-y-3">
              <div className="flex flex-wrap gap-3 items-end">
                <div className="w-64">
                  <label className="text-xs text-muted-foreground mb-1 block">Ticker Symbol</label>
                  <TickerSearch value={ticker} onChange={setTicker} placeholder="Search stock (e.g., Infosys)" />
                </div>
                <div>
                  <label className="text-xs text-muted-foreground mb-1 block">Lookback Window</label>
                  <div className="inline-flex items-center rounded-lg border border-border bg-muted/40 p-0.5">
                    {(
                      [
                        { id: "ytd", label: `This Year (${currentYear} YTD)` },
                        { id: "1y", label: "1Y" },
                        { id: "3y", label: "3Y" },
                        { id: "5y", label: "5Y + Current Year" },
                      ] as const
                    ).map((opt) => (
                      <button
                        key={opt.id}
                        type="button"
                        disabled={loading}
                        onClick={() => handleHorizonChange(opt.id)}
                        className={`px-2.5 py-1.5 rounded-md text-xs font-medium transition-colors ${
                          stockHorizon === opt.id
                            ? "bg-background text-foreground shadow-xs"
                            : "text-muted-foreground hover:text-foreground"
                        }`}
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>
                </div>
                <Button onClick={handleAnalyze} disabled={loading || !ticker.trim()}>
                  {loading ? <Loader2 className="h-4 w-4 animate-spin mr-2" /> : <BarChart3 className="h-4 w-4 mr-2" />}
                  Analyze Patterns
                </Button>
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[11px] text-muted-foreground mr-1">Quick picks:</span>
                {QUICK_CYCLICAL_TICKERS.map((sym) => (
                  <button
                    key={sym}
                    type="button"
                    disabled={loading}
                    onClick={() => {
                      setTicker(sym);
                      void runAnalyze(sym, stockHorizon);
                    }}
                    className={`px-2 py-0.5 rounded-md text-xs border transition-colors ${
                      ticker.trim().toUpperCase() === sym
                        ? "border-primary bg-primary/10 text-primary font-medium"
                        : "border-border text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {sym}
                  </button>
                ))}
              </div>
            </CardContent>
          </Card>

          {monthlyError && (
            <div className="rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-sm text-red-700 dark:text-red-300 flex items-center gap-2">
              <AlertCircle className="h-4 w-4 shrink-0" />
              <span>Monthly Seasonality: {monthlyError}</span>
            </div>
          )}

          {dowError && (
            <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-sm text-amber-700 dark:text-amber-300 flex items-center gap-2">
              <AlertCircle className="h-4 w-4 shrink-0" />
              <span>Day-of-Week Pattern: {dowError}</span>
            </div>
          )}

          {/* Current Year YTD Snapshot Card */}
          {monthlyData && !monthlyData.error && cy && (
            <Card className="border-emerald-500/30 bg-emerald-500/5">
              <CardHeader className="pb-2">
                <CardTitle className="text-sm flex flex-wrap items-center justify-between gap-2">
                  <span className="flex items-center gap-2">
                    <Calendar className="h-4 w-4 text-emerald-600" />
                    Current Year ({cy.year} YTD) — {monthlyData.ticker}
                  </span>
                  <div className="flex items-center gap-2">
                    <Badge variant="outline" className="text-xs">
                      {cy.start_date} → {cy.latest_date} ({cy.trading_days} days)
                    </Badge>
                    <Badge
                      variant="outline"
                      className={cy.ytd_return_pct >= 0 ? statusColors.bullish : statusColors.bearish}
                    >
                      YTD: {signedPct(cy.ytd_return_pct)}
                    </Badge>
                  </div>
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-3">
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                  <div className="p-2.5 rounded-lg bg-background/80 border border-border">
                    <p className="text-[11px] text-muted-foreground">{cy.year} YTD Return</p>
                    <p className={`text-lg font-bold ${cy.ytd_return_pct >= 0 ? "text-green-600" : "text-red-600"}`}>
                      {signedPct(cy.ytd_return_pct)}
                    </p>
                    <p className="text-[11px] text-muted-foreground">₹{cy.start_price} → ₹{cy.latest_price}</p>
                  </div>
                  <div className="p-2.5 rounded-lg bg-background/80 border border-border">
                    <p className="text-[11px] text-muted-foreground">Green vs Red Months</p>
                    <p className="text-lg font-bold">
                      <span className="text-green-600">{cy.positive_months}</span>
                      <span className="text-muted-foreground mx-1">/</span>
                      <span className="text-red-600">{cy.negative_months}</span>
                    </p>
                    <p className="text-[11px] text-muted-foreground">in {cy.year}</p>
                  </div>
                  <div className="p-2.5 rounded-lg bg-background/80 border border-border">
                    <p className="text-[11px] text-muted-foreground">Best Month ({cy.year})</p>
                    <p className="text-lg font-bold text-green-600">
                      {cy.best_month ? `${cy.best_month.month_name} ${signedPct(cy.best_month.return_pct)}` : "—"}
                    </p>
                    <p className="text-[11px] text-muted-foreground">
                      {cy.best_month ? `${cy.best_month.trading_days} sessions` : ""}
                    </p>
                  </div>
                  <div className="p-2.5 rounded-lg bg-background/80 border border-border">
                    <p className="text-[11px] text-muted-foreground">Worst Month ({cy.year})</p>
                    <p className="text-lg font-bold text-red-600">
                      {cy.worst_month ? `${cy.worst_month.month_name} ${signedPct(cy.worst_month.return_pct)}` : "—"}
                    </p>
                    <p className="text-[11px] text-muted-foreground">
                      {cy.worst_month ? `${cy.worst_month.trading_days} sessions` : ""}
                    </p>
                  </div>
                </div>

                {/* Month-by-month pills for current year */}
                {cy.months?.length > 0 && (
                  <div className="grid grid-cols-3 sm:grid-cols-6 lg:grid-cols-12 gap-1.5">
                    {cy.months.map((cm) => {
                      const pos = cm.return_pct >= 0;
                      const isCurMonth = cm.month === new Date().getMonth() + 1;
                      return (
                        <div
                          key={cm.month}
                          className={`rounded-md border px-2 py-1.5 text-center ${
                            pos
                              ? "border-green-500/30 bg-green-500/10"
                              : "border-red-500/30 bg-red-500/10"
                          } ${isCurMonth ? "ring-1 ring-blue-500" : ""}`}
                          title={`${cm.month_name} ${cy.year}: ₹${cm.start_price} → ₹${cm.end_price} (${cm.trading_days} days)`}
                        >
                          <div className="text-[11px] font-medium flex items-center justify-center gap-1">
                            <span>{cm.month_name}</span>
                            {isCurMonth && <span className="h-1.5 w-1.5 rounded-full bg-blue-500" />}
                          </div>
                          <div className={`text-xs font-bold ${pos ? "text-green-600" : "text-red-600"}`}>
                            {signedPct(cm.return_pct)}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </CardContent>
            </Card>
          )}

          {/* Monthly Seasonality */}
          {monthlyData && !monthlyData.error && (
            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-sm flex flex-wrap items-center justify-between gap-2">
                  <span>
                    Monthly Seasonality — {monthlyData.ticker}
                    {monthlyData.scope === "ytd" ? ` (${cy?.year || currentYear} YTD Only)` : ""}
                  </span>
                  <div className="flex items-center gap-2">
                    {monthlyData.data_as_of && (
                      <Badge variant="outline" className="text-xs">As of {monthlyData.data_as_of}</Badge>
                    )}
                    <Badge variant="outline">
                      {monthlyData.scope === "ytd"
                        ? `${cy?.year || currentYear} YTD`
                        : `${monthlyData.years_analyzed} year${monthlyData.years_analyzed === 1 ? "" : "s"} of data`}
                    </Badge>
                  </div>
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-4">
                {/* Bar chart style visualization */}
                <div className="grid grid-cols-12 gap-1 mb-2">
                  {(monthlyData.months || []).map((m) => {
                    const maxAbs = Math.max(...monthlyData.months.map((x) => Math.abs(x.avg_return_pct)), 1);
                    const height = Math.max(20, (Math.abs(m.avg_return_pct) / maxAbs) * 80);
                    const isPositive = m.avg_return_pct >= 0;
                    return (
                      <div key={m.month} className="flex flex-col items-center">
                        <div className="h-24 flex items-end justify-center w-full">
                          <div
                            className={`w-full rounded-t ${isPositive ? "bg-green-400" : "bg-red-400"}`}
                            style={{ height: `${height}%` }}
                            title={`${m.month_name}: ${signedPct(m.avg_return_pct)} avg, ${m.win_rate}% win rate${
                              m.current_year_return_pct != null ? ` · ${cy?.year || currentYear}: ${signedPct(m.current_year_return_pct)}` : ""
                            }`}
                          />
                        </div>
                        <span className="text-xs mt-1 font-medium">{m.month_name}</span>
                        <span className={`text-xs ${isPositive ? "text-green-600" : "text-red-600"}`}>
                          {signedPct(m.avg_return_pct)}
                        </span>
                      </div>
                    );
                  })}
                </div>

                {/* Insight */}
                {generateInsight(monthlyData) && (
                  <div className={`p-4 rounded-lg border ${statusColors.info} space-y-2`}>
                    <p className="text-sm font-semibold text-sky-900 dark:text-sky-200 flex items-center gap-2">
                      <BarChart3 className="h-4 w-4" /> Pattern Insight
                    </p>
                    {generateInsight(monthlyData).split("\n\n").map((line, i) => (
                      <p key={i} className="text-sm text-sky-800 dark:text-sky-300/90 leading-relaxed">{line}</p>
                    ))}
                  </div>
                )}

                {/* Entry/Exit Windows */}
                {(() => {
                  const analysis = generateEntryExitWindows(monthlyData);
                  if (!analysis) return null;
                  const confColors = {
                    High: "bg-emerald-100 text-emerald-800 border-emerald-300 dark:bg-emerald-950/70 dark:text-emerald-300 dark:border-emerald-700/80",
                    Medium: "bg-amber-100 text-amber-800 border-amber-300 dark:bg-amber-950/70 dark:text-amber-300 dark:border-amber-700/80",
                    Low: "bg-slate-100 text-slate-700 border-slate-300 dark:bg-muted dark:text-muted-foreground dark:border-border",
                  };
                  const windowStyles = {
                    entry: {
                      card: statusColors.bullish,
                      title: "text-emerald-800 dark:text-emerald-300",
                      icon: <TrendingUp className="h-4 w-4 text-emerald-600 dark:text-emerald-400" />,
                      footer: "text-emerald-700 dark:text-emerald-300",
                    },
                    profit: {
                      card: statusColors.info,
                      title: "text-sky-800 dark:text-sky-300",
                      icon: <Target className="h-4 w-4 text-sky-600 dark:text-sky-400" />,
                      footer: "text-sky-700 dark:text-sky-300",
                    },
                    avoid: {
                      card: statusColors.bearish,
                      title: "text-rose-800 dark:text-rose-300",
                      icon: <TrendingDown className="h-4 w-4 text-rose-600 dark:text-rose-400" />,
                      footer: "text-rose-700 dark:text-rose-300",
                    },
                  } as const;
                  const gridColsClass =
                    analysis.windows.length === 3
                      ? "grid-cols-1 md:grid-cols-3"
                      : analysis.windows.length === 1
                        ? "grid-cols-1"
                        : "grid-cols-1 md:grid-cols-2";
                  return (
                    <div className="space-y-3">
                      {analysis.summary && (
                        <div className={`p-4 rounded-lg border ${statusColors.amber}`}>
                          <p className="text-sm font-semibold text-amber-900 dark:text-amber-200 mb-2">What To Do Now</p>
                          {analysis.summary.split("\n\n").map((line, i) => (
                            <p key={i} className="text-sm text-amber-800 dark:text-amber-300/90 leading-relaxed">{line}</p>
                          ))}
                        </div>
                      )}

                      <div className={`grid ${gridColsClass} gap-3`}>
                        {analysis.windows.map((w, i) => {
                          const st = windowStyles[w.type];
                          return (
                            <div key={i} className={`p-4 rounded-lg border ${st.card} flex flex-col justify-between gap-2`}>
                              <div>
                                <div className="flex items-center justify-between gap-2 mb-2">
                                  <div className="flex items-center gap-2">
                                    {st.icon}
                                    <span className={`text-sm font-semibold ${st.title}`}>{w.title}</span>
                                  </div>
                                  <Badge variant="outline" className={confColors[w.confidence]}>
                                    {w.confidence} confidence
                                  </Badge>
                                </div>
                                <div className="flex gap-1 mb-2 flex-wrap">
                                  {w.months.map((m) => (
                                    <Badge key={m} variant="outline" className="text-xs bg-background/40">
                                      {m}
                                    </Badge>
                                  ))}
                                </div>
                                <p className="text-xs text-foreground/80 leading-relaxed">{w.reasoning}</p>
                              </div>
                              <p className={`text-xs font-semibold ${st.footer}`}>{w.expectedReturn}</p>
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  );
                })()}

                {/* Table */}
                {(() => {
                  const cyYear = cy?.year || monthlyData.current_year_num || currentYear;
                  const isYtdScope = monthlyData.scope === "ytd";
                  const tableYears = isYtdScope
                    ? [cyYear]
                    : monthlyData.years_list && monthlyData.years_list.length > 0
                      ? monthlyData.years_list
                      : [cyYear];
                  return (
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Month</TableHead>
                          {tableYears.map((yr) => {
                            const isCurYr = yr === cyYear;
                            return (
                              <TableHead
                                key={yr}
                                className={`text-right tabular-nums ${
                                  isCurYr ? "bg-emerald-500/10 text-emerald-700 dark:text-emerald-300 font-semibold" : ""
                                }`}
                              >
                                {isCurYr ? `${yr} Actual` : yr}
                              </TableHead>
                            );
                          })}
                          {!isYtdScope && (
                            <TableHead className="text-right tabular-nums border-l border-border bg-muted/30 font-semibold">
                              {monthlyData.years_analyzed}Y Avg
                            </TableHead>
                          )}
                          {!isYtdScope && <TableHead className="text-right tabular-nums">vs Avg</TableHead>}
                          <TableHead className="text-right tabular-nums">Win Rate</TableHead>
                          <TableHead className="text-right tabular-nums">Best</TableHead>
                          <TableHead className="text-right tabular-nums">Worst</TableHead>
                          <TableHead>Signal</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {(monthlyData.months || []).map((m) => (
                          <TableRow key={m.month} className={m.month === new Date().getMonth() + 1 ? "bg-blue-50 dark:bg-blue-950/20" : ""}>
                            <TableCell className="font-medium">
                              {m.month_name}
                              {m.month === new Date().getMonth() + 1 && (
                                <Badge className="ml-2 bg-blue-100 text-blue-700 dark:bg-blue-950/40 dark:text-blue-300 text-xs">
                                  Current
                                </Badge>
                              )}
                            </TableCell>
                            {tableYears.map((yr) => {
                              const isCurYr = yr === cyYear;
                              const val =
                                m.yearly_returns?.[String(yr)] ??
                                (isCurYr ? m.current_year_return_pct ?? null : null);
                              return (
                                <TableCell
                                  key={yr}
                                  className={`text-right tabular-nums ${
                                    isCurYr ? "font-semibold bg-emerald-500/5" : ""
                                  } ${
                                    val == null
                                      ? "text-muted-foreground"
                                      : val >= 0
                                        ? "text-green-600"
                                        : "text-red-600"
                                  }`}
                                >
                                  {val != null ? signedPct(val) : "—"}
                                </TableCell>
                              );
                            })}
                            {!isYtdScope && (
                              <TableCell
                                className={`text-right tabular-nums font-semibold border-l border-border bg-muted/20 ${
                                  m.avg_return_pct >= 0 ? "text-green-600" : "text-red-600"
                                }`}
                              >
                                {signedPct(m.avg_return_pct)}
                              </TableCell>
                            )}
                            {!isYtdScope && (
                              <TableCell
                                className={`text-right tabular-nums text-xs ${
                                  m.current_year_diff_pct == null
                                    ? "text-muted-foreground"
                                    : m.current_year_diff_pct >= 0
                                      ? "text-emerald-600"
                                      : "text-amber-600"
                                }`}
                              >
                                {m.current_year_diff_pct != null ? signedPct(m.current_year_diff_pct) : "—"}
                              </TableCell>
                            )}
                            <TableCell className="text-right tabular-nums">{m.win_rate}%</TableCell>
                            <TableCell className="text-right tabular-nums text-green-600">{signedPct(m.best_return)}</TableCell>
                            <TableCell className="text-right tabular-nums text-red-600">{signedPct(m.worst_return)}</TableCell>
                            <TableCell>
                              <Badge variant="outline" className={signalColors[m.signal] || ""}>{m.signal}</Badge>
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  );
                })()}
              </CardContent>
            </Card>
          )}

          {/* Day of Week */}
          {dowData && !dowData.error && (
            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-sm flex items-center justify-between gap-2">
                  <span>Day-of-Week Pattern — {dowData.ticker}</span>
                  <Badge variant="outline" className="text-xs">
                    {dowData.scope === "ytd"
                      ? `${dowData.current_year || currentYear} YTD (${dowData.start_date} → ${dowData.end_date})`
                      : `Last ${dowData.period_months} month${dowData.period_months === 1 ? "" : "s"}`}
                  </Badge>
                </CardTitle>
              </CardHeader>
              <CardContent>
                <div className="grid grid-cols-2 sm:grid-cols-5 gap-3">
                  {(dowData.days || []).map((d) => (
                    <Card key={d.day} className={d.avg_return_pct >= 0 ? "border-green-200 bg-green-50/50 dark:border-green-800 dark:bg-green-950/20" : "border-red-200 bg-red-50/50 dark:border-red-800 dark:bg-red-950/20"}>
                      <CardContent className="p-3 text-center">
                        <p className="font-medium text-sm">{d.day_name}</p>
                        <p className={`text-lg font-bold ${d.avg_return_pct >= 0 ? "text-green-600" : "text-red-600"}`}>
                          {d.avg_return_pct >= 0 ? "+" : ""}{d.avg_return_pct}%
                        </p>
                        <p className="text-xs text-muted-foreground">Win: {d.win_rate}% ({d.sample_size} days)</p>
                      </CardContent>
                    </Card>
                  ))}
                </div>
                {generateDowInsight(dowData) && (
                  <div className={`mt-3 p-4 rounded-lg border ${statusColors.info} space-y-2`}>
                    <p className="text-sm font-semibold text-sky-900 dark:text-sky-200">Day-of-Week Insight</p>
                    {generateDowInsight(dowData).split("\n\n").map((line, i) => (
                      <p key={i} className="text-sm text-sky-800 dark:text-sky-300/90 leading-relaxed">{line}</p>
                    ))}
                  </div>
                )}
              </CardContent>
            </Card>
          )}

          {/* Seasonal Backtest */}
          {monthlyData && !monthlyData.error && (
            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-sm">Seasonal Backtest (5-Year FREE)</CardTitle>
              </CardHeader>
              <CardContent className="space-y-3">
                <div className="flex flex-wrap gap-3 items-end">
                  <div>
                    <label className="text-xs text-muted-foreground mb-1 block">Buy Months (1-12, comma sep)</label>
                    <Input value={buyMonths} onChange={(e) => setBuyMonths(e.target.value)} placeholder="e.g., 1,10" className="w-40" />
                  </div>
                  <div>
                    <label className="text-xs text-muted-foreground mb-1 block">Sell Months</label>
                    <Input value={sellMonths} onChange={(e) => setSellMonths(e.target.value)} placeholder="e.g., 3,12" className="w-40" />
                  </div>
                  <Button onClick={handleBacktest} variant="outline">Backtest Strategy</Button>
                </div>

                {backtestResult && !backtestResult.error && (
                  <div className="space-y-3">
                    <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                      <div className="p-3 rounded-lg bg-muted/50 text-center">
                        <p className="text-xs text-muted-foreground">Total Return</p>
                        <p className={`text-xl font-bold ${backtestResult.total_return_pct >= 0 ? "text-green-600" : "text-red-600"}`}>
                          {backtestResult.total_return_pct >= 0 ? "+" : ""}{backtestResult.total_return_pct}%
                        </p>
                      </div>
                      <div className="p-3 rounded-lg bg-muted/50 text-center">
                        <p className="text-xs text-muted-foreground">Win Rate</p>
                        <p className="text-xl font-bold">{backtestResult.win_rate}%</p>
                      </div>
                      <div className="p-3 rounded-lg bg-muted/50 text-center">
                        <p className="text-xs text-muted-foreground">Trades</p>
                        <p className="text-xl font-bold">{backtestResult.total_trades}</p>
                      </div>
                      <div className="p-3 rounded-lg bg-muted/50 text-center">
                        <p className="text-xs text-muted-foreground">Avg Per Trade</p>
                        <p className={`text-xl font-bold ${backtestResult.avg_return_per_trade >= 0 ? "text-green-600" : "text-red-600"}`}>
                          {backtestResult.avg_return_per_trade >= 0 ? "+" : ""}{backtestResult.avg_return_per_trade}%
                        </p>
                      </div>
                    </div>
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Entry</TableHead>
                          <TableHead>Exit</TableHead>
                          <TableHead className="text-right">Entry Price</TableHead>
                          <TableHead className="text-right">Exit Price</TableHead>
                          <TableHead className="text-right">P&amp;L</TableHead>
                          <TableHead>Result</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {backtestResult.trades.map((t, i: number) => (
                          <TableRow key={i}>
                            <TableCell>{t.entry_date}</TableCell>
                            <TableCell>{t.exit_date}</TableCell>
                            <TableCell className="text-right">₹{t.entry_price}</TableCell>
                            <TableCell className="text-right">₹{t.exit_price}</TableCell>
                            <TableCell className={`text-right ${t.pnl_pct >= 0 ? "text-green-600" : "text-red-600"}`}>
                              {t.pnl_pct >= 0 ? "+" : ""}{t.pnl_pct}%
                            </TableCell>
                            <TableCell>
                              <Badge variant="outline" className={t.result === "win" ? splitStatusColor(statusColors.bullish).bg + " " + splitStatusColor(statusColors.bullish).text : splitStatusColor(statusColors.bearish).bg + " " + splitStatusColor(statusColors.bearish).text}>
                                {t.result}
                              </Badge>
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </div>
                )}
              </CardContent>
            </Card>
          )}
        </TabsContent>

        {/* Sector Rotation Tab */}
        <TabsContent value="sectors" className="space-y-4">
          <Card>
            <CardContent className="p-4 flex flex-wrap items-center justify-between gap-3">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-xs font-medium text-muted-foreground">Period:</span>
                <div className="inline-flex items-center rounded-lg border border-border bg-muted/40 p-0.5">
                  {(
                    [
                      { id: "ytd", label: `This Year (${currentYear} YTD)` },
                      { id: "1m", label: "1M" },
                      { id: "3m", label: "3M" },
                      { id: "6m", label: "6M" },
                      { id: "1y", label: "1Y" },
                    ] as const
                  ).map((opt) => (
                    <button
                      key={opt.id}
                      type="button"
                      disabled={sectorLoading}
                      onClick={() => void handleSectorScan(opt.id)}
                      className={`px-2.5 py-1.5 rounded-md text-xs font-medium transition-colors ${
                        sectorHorizon === opt.id
                          ? "bg-background text-foreground shadow-xs"
                          : "text-muted-foreground hover:text-foreground"
                      }`}
                    >
                      {opt.label}
                    </button>
                  ))}
                </div>
                {sectorData?.start_date && sectorData?.end_date && (
                  <Badge variant="outline" className="text-xs">
                    {sectorData.start_date} → {sectorData.end_date}
                  </Badge>
                )}
              </div>
              <Button onClick={() => void handleSectorScan(sectorHorizon)} disabled={sectorLoading}>
                {sectorLoading ? <Loader2 className="h-4 w-4 animate-spin mr-2" /> : <TrendingUp className="h-4 w-4 mr-2" />}
                {sectorHorizon === "ytd" ? `Scan ${currentYear} YTD Sectors` : `Scan Sectors (${sectorHorizon.toUpperCase()})`}
              </Button>
            </CardContent>
          </Card>

          {sectorError && (
            <div className="rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-sm text-red-700 dark:text-red-300 flex items-center gap-2">
              <AlertCircle className="h-4 w-4 shrink-0" />
              <span>{sectorError}</span>
            </div>
          )}

          {sectorData && (
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
              {(sectorData.sectors || []).map((s, i: number) => (
                <Card key={s.sector} className={i < 3 ? "border-green-200" : i >= sectorData.sectors.length - 3 ? "border-red-200" : ""}>
                  <CardContent className="p-4">
                    <div className="flex items-center justify-between mb-2">
                      <h3 className="font-semibold">{s.sector}</h3>
                      <Badge variant="outline" className={signalColors[s.signal] || ""}>{s.signal}</Badge>
                    </div>
                    <p className={`text-2xl font-bold ${s.avg_return_pct >= 0 ? "text-green-600" : "text-red-600"}`}>
                      {s.avg_return_pct >= 0 ? "+" : ""}{s.avg_return_pct}%
                    </p>
                    <p className="text-xs text-muted-foreground mt-1">
                      Top stocks: {s.top_stocks.join(", ")}
                    </p>
                  </CardContent>
                </Card>
              ))}
            </div>
          )}
        </TabsContent>
      </Tabs>

      <HelpSection title="How to Use Cyclical Patterns" items={cyclicalHelp} />
    </div>
  );
}
