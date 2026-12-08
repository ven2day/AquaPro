"use client";

import { useCallback, useEffect, useState } from "react";
import {
  closeForwardTestTrade,
  getForwardTestStatus,
  getPerformanceAll,
  resetForwardTestLedger,
  runForwardTestNow,
  updateForwardTestConfig,
} from "@/lib/api";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { ScrollArea } from "@/components/ui/scroll-area";
import { HelpSection } from "@/components/HelpSection";
import {
  Loader2,
  TrendingUp,
  Zap,
  ArrowUpRight,
  Volume2,
  Target,
  Award,
  Sparkles,
  Play,
  ShieldCheck,
  RotateCcw,
  type LucideIcon,
} from "lucide-react";
import { toast } from "sonner";
import { NextStep } from "@/components/NextStep";
import { UniversePicker } from "@/components/UniversePicker";
import { iconBadge, cautionSubtle } from "@/lib/status-colors";
import { errorMessage } from "@/lib/utils";

// Shapes returned by measure_all_strategies() in backend/performance.py
// (GET /api/performance/all).

// _summarize_trades(): one entry per hold period that has data, keyed "day_1" / "day_3" / "day_5"
interface HoldPeriodStats {
  hold_days: number;
  total_signals: number;
  wins: number;
  losses: number;
  win_rate: number;
  avg_return: number;
  median_return: number;
  best_trade: number;
  worst_trade: number;
  std_dev: number;
}

// One signal from the measure_*_strategy() helpers. Each strategy also adds its own
// extra fields (gap_pct, volume_ratio, breakout_level, support_level, ...) that this page doesn't read.
interface StrategyTrade {
  ticker: string;
  date: string;
  direction: "LONG" | "SHORT";
  entry_price: number;
  // Only the hold periods that had elapsed are present, keyed "day_1" / "day_3" / "day_5"
  returns: Partial<Record<string, number>>;
}

interface StrategyPerformance {
  strategy: string;
  total_signals: number;
  hold_periods: Record<string, HoldPeriodStats>;
  trades: StrategyTrade[];
}

interface PerformanceAllResponse {
  universe: string;
  lookback_days: number;
  hold_days: number[];
  strategies: Record<"gap" | "volume" | "breakout" | "sr_bounce", StrategyPerformance>;
}

interface BestStrategy {
  key: string;
  name: string;
  score: number;
  stats: HoldPeriodStats;
}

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

const performanceHelp = [
  {
    question: "What does this measure?",
    answer: "Each strategy has a signal (e.g., gap up >2%, volume >2x average, breakout above 20-day high). This tool retroactively checks every signal that fired in the past N days and tracks what happened to the price 1, 3, and 5 days later.\n\nIt answers: \"If I had blindly followed this strategy's signals, what would my win rate and average return be?\"",
  },
  {
    question: "How to read the results?",
    answer: "Win Rate: % of signals that made money\n  \u2022 >55% = worth considering\n  \u2022 50-55% = marginal, needs to be combined with other confirmations\n  \u2022 <50% = probably fade the signal (do opposite)\n\nAverage Return: expected return per trade (across wins and losses)\n  \u2022 Positive = strategy profitable\n  \u2022 Negative = strategy loses money overall\n\nBest to combine: look at both win rate AND avg return. A strategy can have 60% win rate but lose money if the losers are bigger than winners.",
  },
  {
    question: "Why does this take time?",
    answer: "It has to fetch 60+ days of history for stocks in your universe, then analyze every day to find signals. For NIFTY 50 (60 days), expect under 5 seconds when cached or DhanHQ is warm.\n\nAll computation is FREE \u2014 just math on market data, no AI API calls.",
  },
  {
    question: "What's the best hold period?",
    answer: "Most short-term strategies are designed for 1-5 day holds:\n  \u2022 Day 1 = intraday / overnight hold (gap trades)\n  \u2022 Day 3 = short swing trades\n  \u2022 Day 5 = weekly swing trades\n\nCompare all three columns. If a strategy has 40% win rate on day 1 but 60% on day 5, it needs more time to play out. Adjust your holding period accordingly.",
  },
  {
    question: "How to use this with the AI Analysis?",
    answer: "Use this to identify which signals are WORTH running AI analysis on:\n\n1. See which strategy has best win rate in current market\n2. Run Scanner to find stocks triggering that strategy today\n3. Run AI Analysis on top candidates (~₹12-20 each on Gemini Flash+Pro, ₹0 on Free Tier)\n4. Take only the trades where both the strategy AND the AI agree\n\nThis lets you spend API budget only on high-probability setups.",
  },
];

const strategyIcons: Record<string, LucideIcon> = {
  gap: ArrowUpRight,
  volume: Volume2,
  breakout: TrendingUp,
  sr_bounce: Target,
};

const strategyColors: Record<string, string> = {
  gap: iconBadge("orange") + " border border-orange-200 dark:border-orange-800",
  volume: iconBadge("info") + " border border-blue-200 dark:border-blue-800",
  breakout: iconBadge("bullish") + " border border-green-200 dark:border-green-800",
  sr_bounce: iconBadge("purple") + " border border-purple-200 dark:border-purple-800",
};

const strategyNames: Record<string, string> = {
  gap: "Gap Up/Down",
  volume: "Volume Spike",
  breakout: "Breakout (20-day)",
  sr_bounce: "Support Bounce",
};

function getRatingLabel(winRate: number, avgReturn: number): { label: string; color: string } {
  if (winRate >= 60 && avgReturn > 1) return { label: "EXCELLENT", color: "bg-green-100 text-green-800 border-green-300 dark:bg-green-950/40 dark:text-green-300 dark:border-green-800" };
  if (winRate >= 55 && avgReturn > 0.5) return { label: "GOOD", color: "bg-green-50 text-green-700 border-green-200 dark:bg-green-950/40 dark:text-green-300 dark:border-green-800" };
  if (winRate >= 50 && avgReturn > 0) return { label: "MARGINAL", color: "bg-yellow-50 text-yellow-700 border-yellow-200 dark:bg-yellow-950/40 dark:text-yellow-300 dark:border-yellow-800" };
  if (winRate < 45 || avgReturn < -0.5) return { label: "AVOID", color: "bg-red-50 text-red-700 border-red-200 dark:bg-red-950/40 dark:text-red-300 dark:border-red-800" };
  return { label: "WEAK", color: "bg-gray-50 text-gray-600 border-gray-200 dark:bg-muted dark:text-muted-foreground dark:border-border" };
}

export default function PerformancePage() {
  const [universe, setUniverse] = useState("nifty50");
  const [lookbackDays, setLookbackDays] = useState(60);
  const [status, setStatus] = useState<"idle" | "running" | "done">("idle");
  const [results, setResults] = useState<PerformanceAllResponse | null>(null);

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
      const res = (await runForwardTestNow(ftDraft?.universe || universe, false)) as {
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

  const handleRun = async () => {
    setStatus("running");
    setResults(null);

    try {
      const data = (await getPerformanceAll(universe, lookbackDays)) as PerformanceAllResponse;
      setResults(data);
      setStatus("done");
    } catch (e) {
      toast.error(errorMessage(e, "Failed to measure performance"));
      setStatus("idle");
    }
  };

  // Find best strategy
  const bestStrategy = results
    ? Object.entries(results.strategies).reduce<BestStrategy | null>((best, [key, val]) => {
        const day3 = val.hold_periods?.day_3;
        if (!day3) return best;
        const score = day3.win_rate + day3.avg_return * 10; // Combined metric
        if (!best || score > best.score) return { key, name: strategyNames[key], score, stats: day3 };
        return best;
      }, null)
    : null;

  return (
    <div className="p-6 space-y-6">
      <div>
        <h1 className="text-2xl font-bold">Strategy Performance</h1>
        <p className="text-sm text-muted-foreground">
          Measure historical success rate of each strategy. Completely FREE — no AI API cost.
        </p>
      </div>

      {/* Config */}
      <Card>
        <CardContent className="p-4">
          <div className="flex gap-3 items-end flex-wrap">
            <div>
              <label className="text-xs text-muted-foreground mb-1 block">Universe</label>
              <UniversePicker
                variant="buttons"
                value={universe}
                onChange={(slug) => setUniverse(slug)}
                disabled={status === "running"}
              />
            </div>
            <div>
              <label className="text-xs text-muted-foreground mb-1 block">Lookback Period</label>
              <div className="flex gap-1">
                {[30, 60, 90].map((d) => (
                  <Button
                    key={d}
                    variant={lookbackDays === d ? "default" : "outline"}
                    size="sm"
                    onClick={() => setLookbackDays(d)}
                    disabled={status === "running"}
                  >
                    {d} days
                  </Button>
                ))}
              </div>
            </div>
            <Button onClick={handleRun} disabled={status === "running"}>
              {status === "running" ? (
                <><Loader2 className="h-4 w-4 animate-spin mr-2" />Measuring...</>
              ) : (
                <><Zap className="h-4 w-4 mr-2" />Measure All Strategies</>
              )}
            </Button>
          </div>
          {status === "running" && (
            <p className="text-xs text-muted-foreground mt-3">
              Analyzing {universe.toUpperCase()} over {lookbackDays} days across 4 strategies... (30-120 seconds)
            </p>
          )}
        </CardContent>
      </Card>

      {/* Best Strategy Highlight */}
      {bestStrategy && (
        <Card className={cautionSubtle()}>
          <CardContent className="p-4">
            <div className="flex items-center gap-3">
              <Award className="h-6 w-6 text-yellow-600" />
              <div>
                <p className="text-xs text-muted-foreground">Best performing strategy (3-day hold)</p>
                <p className="text-lg font-bold">{bestStrategy.name}</p>
                <p className="text-sm text-muted-foreground">
                  {bestStrategy.stats.win_rate}% win rate • {bestStrategy.stats.avg_return >= 0 ? "+" : ""}{bestStrategy.stats.avg_return}% avg return • {bestStrategy.stats.total_signals} signals analyzed
                </p>
              </div>
            </div>
          </CardContent>
        </Card>
      )}

      {/* Strategy Cards */}
      {results && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          {Object.entries(results.strategies).map(([key, data]) => {
            const Icon = strategyIcons[key] || Zap;
            const colorClass = strategyColors[key];
            const day3 = data.hold_periods?.day_3;
            const rating = day3 ? getRatingLabel(day3.win_rate, day3.avg_return) : null;

            return (
              <Card key={key} className={colorClass.split(" ")[2]}>
                <CardHeader className="pb-3">
                  <CardTitle className="text-lg flex items-center justify-between">
                    <div className="flex items-center gap-2">
                      <Icon className={`h-5 w-5 ${colorClass.split(" ")[0]}`} />
                      {strategyNames[key]}
                    </div>
                    {rating && <Badge variant="outline" className={rating.color}>{rating.label}</Badge>}
                  </CardTitle>
                  <p className="text-xs text-muted-foreground">
                    {data.total_signals} signals detected over {lookbackDays} days
                  </p>
                </CardHeader>
                <CardContent>
                  {data.total_signals === 0 ? (
                    <p className="text-sm text-muted-foreground text-center py-4">No signals found in this period</p>
                  ) : (
                    <div className="space-y-3">
                      <Table>
                        <TableHeader>
                          <TableRow>
                            <TableHead className="text-xs">Hold</TableHead>
                            <TableHead className="text-xs text-right">Win Rate</TableHead>
                            <TableHead className="text-xs text-right">Avg Return</TableHead>
                            <TableHead className="text-xs text-right">Best</TableHead>
                            <TableHead className="text-xs text-right">Worst</TableHead>
                          </TableRow>
                        </TableHeader>
                        <TableBody>
                          {Object.entries(data.hold_periods).map(([periodKey, stats]) => (
                            <TableRow key={periodKey}>
                              <TableCell className="text-sm font-medium">{stats.hold_days} day{stats.hold_days > 1 ? "s" : ""}</TableCell>
                              <TableCell className={`text-right font-semibold ${stats.win_rate >= 55 ? "text-green-600" : stats.win_rate < 45 ? "text-red-600" : ""}`}>
                                {stats.win_rate}%
                              </TableCell>
                              <TableCell className={`text-right ${stats.avg_return > 0 ? "text-green-600" : "text-red-600"}`}>
                                {stats.avg_return >= 0 ? "+" : ""}{stats.avg_return}%
                              </TableCell>
                              <TableCell className="text-right text-green-600 text-xs">+{stats.best_trade}%</TableCell>
                              <TableCell className="text-right text-red-600 text-xs">{stats.worst_trade}%</TableCell>
                            </TableRow>
                          ))}
                        </TableBody>
                      </Table>
                    </div>
                  )}
                </CardContent>
              </Card>
            );
          })}
        </div>
      )}

      {/* Detailed trades */}
      {results && (
        <Tabs defaultValue="gap">
          <TabsList>
            {Object.keys(results.strategies).map((key) => (
              <TabsTrigger key={key} value={key}>
                {strategyNames[key]}
              </TabsTrigger>
            ))}
          </TabsList>
          {Object.entries(results.strategies).map(([key, data]) => (
            <TabsContent key={key} value={key}>
              <Card>
                <CardHeader className="pb-2">
                  <CardTitle className="text-sm">Top Trades — {strategyNames[key]}</CardTitle>
                </CardHeader>
                <CardContent className="p-0">
                  <ScrollArea className="h-[350px]">
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Ticker</TableHead>
                          <TableHead>Date</TableHead>
                          <TableHead>Direction</TableHead>
                          <TableHead className="text-right">Entry</TableHead>
                          <TableHead className="text-right">+1 day</TableHead>
                          <TableHead className="text-right">+3 days</TableHead>
                          <TableHead className="text-right">+5 days</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {(data.trades || []).slice(0, 50).map((t, i) => (
                          <TableRow key={i}>
                            <TableCell className="font-medium">{t.ticker}</TableCell>
                            <TableCell className="text-sm text-muted-foreground">{t.date}</TableCell>
                            <TableCell>
                              <Badge variant="outline" className={t.direction === "LONG" ? iconBadge("bullish") : iconBadge("bearish")}>
                                {t.direction}
                              </Badge>
                            </TableCell>
                            <TableCell className="text-right">₹{t.entry_price}</TableCell>
                            {[1, 3, 5].map((d) => {
                              const r = t.returns?.[`day_${d}`];
                              if (r === undefined) return <TableCell key={d} className="text-right text-muted-foreground">-</TableCell>;
                              return (
                                <TableCell key={d} className={`text-right ${r > 0 ? "text-green-600" : "text-red-600"}`}>
                                  {r >= 0 ? "+" : ""}{r}%
                                </TableCell>
                              );
                            })}
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </ScrollArea>
                </CardContent>
              </Card>
            </TabsContent>
          ))}
        </Tabs>
      )}

      {/* Idle */}
      {status === "idle" && !results && (
        <Card className="h-[200px] flex items-center justify-center">
          <CardContent className="text-center">
            <p className="text-muted-foreground">Click &quot;Measure All Strategies&quot; to see historical success rates.</p>
            <p className="text-xs text-muted-foreground mt-2">
              Tests Gap, Volume, Breakout, and Support Bounce strategies on {universe.toUpperCase()} over {lookbackDays} days.
            </p>
          </CardContent>
        </Card>
      )}

      {/* Next Step */}
      {results && (
        <NextStep
          title="Apply these insights to today's trades"
          description="Now that you know which strategies work, use Recommendations to find stocks triggering those signals today"
          href="/recommendations"
          buttonText="See Top Picks"
          icon={Sparkles}
        />
      )}

      {/* Live Forward Testing & Auto-Paper Mode */}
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
                        {strategyNames[k]}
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

          {/* Overall Forward Summary */}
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

              {/* Backtest vs Forward Scorecard */}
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
                      const btStats = results?.strategies?.[k]?.hold_periods?.[btKey] || results?.strategies?.[k]?.hold_periods?.day_3;
                      return (
                        <TableRow key={k}>
                          <TableCell className="font-medium text-xs sm:text-sm">{strategyNames[k]}</TableCell>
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

              {/* Forward Trades Ledger */}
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
                            <TableCell className="text-xs font-medium">{strategyNames[tr.strategy] || tr.strategy}</TableCell>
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

      <HelpSection title="How to Use Performance Tracker" items={performanceHelp} />
    </div>
  );
}
