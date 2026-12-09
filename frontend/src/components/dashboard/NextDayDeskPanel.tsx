"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { TickerSearch } from "@/components/TickerSearch";
import { UniversePicker } from "@/components/UniversePicker";
import {
  cancelStagedPaperOrder,
  getAutoScanAlerts,
  getAutoScannerStatus,
  getStagedPaperOrders,
  processStagedPaperOrders,
  runAutoScannerNow,
  saveAutoScannerConfig,
  stagePaperOrder,
} from "@/lib/api";
import { toast } from "sonner";
import { errorMessage, formatISTDateTime, formatISTTime } from "@/lib/utils";
import { useVisibleInterval } from "@/hooks/useVisibleInterval";
import {
  useRecommendationWorkflowStore,
} from "@/lib/store";
import {
  CanonicalSignalBadge,
  StrategyTagPills,
  inferStrategyTags,
} from "@/components/signals/UnifiedSignalView";
import {
  ArrowRight,
  CandlestickChart,
  Clock,
  Play,
  RefreshCw,
  ShieldCheck,
  TrendingUp,
  Layers,
  Trash2,
  CheckCircle2,
} from "lucide-react";

interface ScanConfig {
  enabled: boolean;
  universe: string;
  interval_minutes: number;
  min_signals: number;
  telegram_alerts: boolean;
  auto_stage_short_term_n: number;
  auto_stage_long_term_n: number;
  default_quantity: number;
}

interface ScannerStatusPayload {
  config: ScanConfig;
  active_universe?: string;
  runtime: {
    running: boolean;
    last_scan_at: string | null;
    last_scan_at_ist?: string | null;
    last_scan_id: string | null;
    last_error: string | null;
    cycles_completed: number;
    last_data_freshness?: {
      refreshed_at_ist?: string;
      expected_trading_date?: string;
      analyzed_ok?: number;
      total_symbols?: number;
      failed_count?: number;
      stale_count?: number;
      oldest_bar_date?: string | null;
      newest_bar_date?: string | null;
      sources?: Record<string, number>;
    } | null;
  };
  cache_coverage?: {
    fresh_symbols: number;
    total_symbols: number;
    stale_symbols: number;
    missing_symbols: number;
    newest_fetched_at?: string | null;
    newest_bar_date?: string | null;
  };
  expected_trading_date?: string;
  server_time_ist?: string;
  market_open: boolean;
  queued_orders_count: number;
  recent_alerts_count: number;
  ai_credits_used: number;
}

interface AlertRow {
  id: number;
  ticker: string;
  horizon: "SHORT_TERM" | "LONG_TERM" | "BOTH";
  setup_type: string;
  direction: string;
  score: number;
  confidence: string;
  success_probability: number;
  ltp: number;
  entry_limit: number;
  stop_loss: number;
  target_1: number;
  reasons?: string[];
  created_at: string;
}

interface StagedOrderRow {
  id: number;
  ticker: string;
  horizon: "SHORT_TERM" | "LONG_TERM";
  order_type: "LIMIT" | "MARKET_OPEN";
  limit_price: number;
  quantity: number;
  stop_loss: number | null;
  target_price: number | null;
  status: string;
  filled_price: number | null;
  filled_trade_id: number | null;
  created_at: string;
}

export function NextDayDeskPanel() {
  const workflow = useRecommendationWorkflowStore();
  const activeUniverse = workflow.universe || "nifty100_plus_csv";

  const [status, setStatus] = useState<ScannerStatusPayload | null>(null);
  const [stAlerts, setStAlerts] = useState<AlertRow[]>([]);
  const [ltAlerts, setLtAlerts] = useState<AlertRow[]>([]);
  const [orders, setOrders] = useState<StagedOrderRow[]>([]);
  const [scanning, setScanning] = useState(false);
  const [savingCfg, setSavingCfg] = useState(false);

  // Manual queue form
  const [orderTicker, setOrderTicker] = useState("");
  const [orderHorizon, setOrderHorizon] = useState<"SHORT_TERM" | "LONG_TERM">("SHORT_TERM");
  const [orderType, setOrderType] = useState<"LIMIT" | "MARKET_OPEN">("LIMIT");
  const [limitPrice, setLimitPrice] = useState("");
  const [quantity, setQuantity] = useState("10");
  const [stopLoss, setStopLoss] = useState("");
  const [targetPrice, setTargetPrice] = useState("");

  const loadAll = useCallback(async () => {
    try {
      const [st, alertsSt, alertsLt, ord] = (await Promise.all([
        getAutoScannerStatus(activeUniverse),
        getAutoScanAlerts("SHORT_TERM", 12, activeUniverse),
        getAutoScanAlerts("LONG_TERM", 12, activeUniverse),
        getStagedPaperOrders(),
      ])) as [
        ScannerStatusPayload,
        { alerts?: AlertRow[] },
        { alerts?: AlertRow[] },
        { orders?: StagedOrderRow[] },
      ];
      setStatus(st);
      setStAlerts(alertsSt.alerts || []);
      setLtAlerts(alertsLt.alerts || []);
      setOrders(ord.orders || []);
    } catch {
      // ignore initial failure cleanly
    }
  }, [activeUniverse]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const marketOpenFlag = Boolean(status?.market_open);
  useVisibleInterval(() => {
    void loadAll();
  }, marketOpenFlag ? 20000 : 60000);

  const handleScanNow = async () => {
    setScanning(true);
    try {
      const res = (await runAutoScannerNow(activeUniverse)) as {
        short_term_count?: number;
        long_term_count?: number;
        orders_filled?: number;
      };
      toast.success(
        `Scan complete (₹0 AI): ${res.short_term_count ?? 0} Short-Term, ${res.long_term_count ?? 0} Long-Term`,
      );
      await loadAll();
    } catch (e) {
      toast.error(errorMessage(e, "Auto-scan failed"));
    } finally {
      setScanning(false);
    }
  };

  const updateConfig = async (patch: Partial<ScanConfig>) => {
    setSavingCfg(true);
    try {
      await saveAutoScannerConfig(patch);
      await loadAll();
      toast.success("Auto-scanner settings updated");
    } catch (e) {
      toast.error(errorMessage(e, "Failed to save settings"));
    } finally {
      setSavingCfg(false);
    }
  };

  const handleStageAlert = async (a: AlertRow, horizon: "SHORT_TERM" | "LONG_TERM") => {
    try {
      await stagePaperOrder({
        ticker: a.ticker,
        horizon,
        order_type: "LIMIT",
        limit_price: a.entry_limit || a.ltp,
        quantity: status?.config?.default_quantity || 10,
        stop_loss: a.stop_loss,
        target_price: a.target_1,
        source: "auto_scanner",
        notes: `${a.setup_type} · Prob ${a.success_probability}%`,
      });
      toast.success(`Staged ${a.ticker} (${horizon === "SHORT_TERM" ? "Short-Term" : "Long-Term"}) paper order`);
      await loadAll();
    } catch (e) {
      toast.error(errorMessage(e, "Failed to stage paper order"));
    }
  };

  const handleManualStage = async () => {
    if (!orderTicker.trim()) return;
    try {
      await stagePaperOrder({
        ticker: orderTicker.trim().toUpperCase(),
        horizon: orderHorizon,
        order_type: orderType,
        limit_price: limitPrice ? Number(limitPrice) : undefined,
        quantity: Number(quantity) || 10,
        stop_loss: stopLoss ? Number(stopLoss) : undefined,
        target_price: targetPrice ? Number(targetPrice) : undefined,
        source: "manual",
      });
      toast.success(`Queued ${orderTicker.toUpperCase()} paper buy order for next session`);
      setOrderTicker("");
      setLimitPrice("");
      setStopLoss("");
      setTargetPrice("");
      await loadAll();
    } catch (e) {
      toast.error(errorMessage(e, "Failed to queue order"));
    }
  };

  const handleProcessFills = async (forceFill = false) => {
    try {
      const res = (await processStagedPaperOrders(forceFill)) as {
        filled?: { ticker: string; filled_price: number }[];
        still_queued?: number;
      };
      const filledCount = res.filled?.length || 0;
      if (filledCount > 0) {
        toast.success(`Filled ${filledCount} paper order(s) into Paper Journal`);
      } else {
        toast.info(`No triggers met yet (${res.still_queued ?? 0} still queued)`);
      }
      await loadAll();
    } catch (e) {
      toast.error(errorMessage(e, "Failed to process queue"));
    }
  };

  const handleCancelOrder = async (orderId: number) => {
    try {
      await cancelStagedPaperOrder(orderId);
      await loadAll();
    } catch (e) {
      toast.error(errorMessage(e, "Failed to cancel order"));
    }
  };

  const cfg = status?.config;
  const stTickerSet = new Set(stAlerts.map((a) => a.ticker));
  const distinctLtAlerts = ltAlerts.filter((a) => !stTickerSet.has(a.ticker));
  const visibleLtAlerts = distinctLtAlerts.length > 0 ? distinctLtAlerts : ltAlerts;

  return (
    <div className="space-y-4">
      {/* Zero-AI Loop Control Bar */}
      <Card>
        <CardHeader className="pb-3 flex flex-col sm:flex-row sm:items-center justify-between gap-2">
          <div>
            <CardTitle className="text-base flex items-center gap-2">
              <Clock className="h-4 w-4 text-primary" aria-hidden="true" />
              Scheduled Auto-Scan Loop &amp; 09:15 Paper Queue
            </CardTitle>
            <p className="text-xs text-muted-foreground mt-0.5">
              Same ₹0 technical engine as Top Picks &amp; Live Signals — runs on a timer, alerts Telegram, and stages 09:15 AM IST virtual orders.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="outline" className="text-[11px] border-emerald-500/40 text-emerald-600 dark:text-emerald-400">
              AI Credits Used: ₹0
            </Badge>
            <Link
              href="/recommendations"
              className="inline-flex items-center gap-1 rounded-md border border-border bg-card px-2.5 h-8 text-xs font-medium text-muted-foreground hover:text-foreground hover:bg-secondary/70 transition-colors"
            >
              Live Signals
              <ArrowRight className="h-3 w-3" aria-hidden="true" />
            </Link>
            <Button type="button" size="sm" onClick={handleScanNow} disabled={scanning}>
              {scanning ? (
                <>
                  <RefreshCw className="h-3.5 w-3.5 animate-spin mr-1.5" aria-hidden="true" />
                  Scanning…
                </>
              ) : (
                <>
                  <Play className="h-3.5 w-3.5 mr-1.5" aria-hidden="true" />
                  Run Scan Now (₹0)
                </>
              )}
            </Button>
          </div>
        </CardHeader>

        {cfg && (
          <CardContent className="pt-0 flex flex-wrap items-center gap-3 text-xs border-t border-border/60 mt-2 pt-3">
            <Button
              type="button"
              size="sm"
              variant={cfg.enabled ? "default" : "outline"}
              disabled={savingCfg}
              onClick={() => updateConfig({ enabled: !cfg.enabled })}
            >
              {cfg.enabled ? "Auto-Loop: ON" : "Auto-Loop: OFF"}
            </Button>

            <div className="flex items-center gap-1.5 text-muted-foreground">
              <span>Universe</span>
              <UniversePicker
                variant="select"
                value={activeUniverse}
                onChange={(slug) => {
                  workflow.setUniverse(slug);
                  void updateConfig({ universe: slug });
                }}
                disabled={savingCfg}
              />
            </div>

            <label className="flex items-center gap-1.5 text-muted-foreground">
              <span>Every</span>
              <select
                value={cfg.interval_minutes}
                onChange={(e) => updateConfig({ interval_minutes: Number(e.target.value) })}
                className="h-7 rounded border border-input bg-background px-2 text-xs text-foreground"
              >
                <option value={5}>5 min</option>
                <option value={15}>15 min</option>
                <option value={30}>30 min</option>
                <option value={60}>60 min</option>
              </select>
            </label>

            <label className="flex items-center gap-1.5 text-muted-foreground">
              <input
                type="checkbox"
                checked={cfg.telegram_alerts}
                onChange={(e) => updateConfig({ telegram_alerts: e.target.checked })}
              />
              <span>Telegram alerts</span>
            </label>

            {status?.runtime?.last_scan_at && (
              <span className="ml-auto text-muted-foreground tabular-nums">
                Last scan: {status.runtime.last_scan_at_ist || formatISTTime(status.runtime.last_scan_at)} · Runs: {status.runtime.cycles_completed}
              </span>
            )}
          </CardContent>
        )}

        {(status?.runtime?.last_data_freshness || status?.cache_coverage) && (
          <CardContent className="pt-2 pb-3 border-t border-border/50 text-[11px] flex flex-wrap items-center gap-x-4 gap-y-1 text-muted-foreground tabular-nums">
            <span>
              <strong className="text-foreground">Data Pulled:</strong>{" "}
              {status.runtime?.last_data_freshness?.refreshed_at_ist ||
                (status.cache_coverage?.newest_fetched_at
                  ? formatISTDateTime(status.cache_coverage.newest_fetched_at)
                  : "Not pulled yet")}
            </span>
            <span>
              <strong className="text-foreground">Bar Date:</strong>{" "}
              {status.runtime?.last_data_freshness?.newest_bar_date ||
                status.cache_coverage?.newest_bar_date ||
                "—"}{" "}
              (Expected ≥ {status.expected_trading_date || status.runtime?.last_data_freshness?.expected_trading_date || "—"})
            </span>
            <span>
              <strong className="text-foreground">Coverage:</strong>{" "}
              {status.runtime?.last_data_freshness
                ? `${status.runtime.last_data_freshness.analyzed_ok ?? 0}/${status.runtime.last_data_freshness.total_symbols ?? 0} pulled`
                : `${status.cache_coverage?.fresh_symbols ?? 0}/${status.cache_coverage?.total_symbols ?? 0} fresh`}
              {(status.runtime?.last_data_freshness?.failed_count ?? status.cache_coverage?.missing_symbols ?? 0) > 0 && (
                <span className="text-rose-500 ml-1.5 font-medium">
                  · {(status.runtime?.last_data_freshness?.failed_count ?? status.cache_coverage?.missing_symbols ?? 0)} missing/failed
                </span>
              )}
              {(status.runtime?.last_data_freshness?.stale_count ?? status.cache_coverage?.stale_symbols ?? 0) > 0 && (
                <span className="text-amber-500 ml-1.5 font-medium">
                  · {(status.runtime?.last_data_freshness?.stale_count ?? status.cache_coverage?.stale_symbols ?? 0)} stale
                </span>
              )}
            </span>
          </CardContent>
        )}
      </Card>

      {/* Split Horizon Alerts: Short-Term Tomorrow vs Long-Term Positional (Unified Signal UI) */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        {[
          {
            title: "Short-Term Buys (Tomorrow / 1–15d)",
            icon: TrendingUp,
            rows: stAlerts,
            horizon: "SHORT_TERM" as const,
            hint: "Breakouts, Volume surges, Opening Gaps & Support/RSI bounces — filtered to your active universe",
          },
          {
            title: "Long-Term Buys (Positional Trend)",
            icon: Layers,
            rows: visibleLtAlerts,
            horizon: "LONG_TERM" as const,
            hint: "Price > 50 SMA > 200 SMA, healthy RSI & seasonal trend — filtered to your active universe",
          },
        ].map((col) => (
          <Card key={col.horizon}>
            <CardHeader className="pb-2">
              <div className="flex items-center justify-between gap-2">
                <CardTitle className="text-sm flex items-center gap-2">
                  <col.icon className="h-4 w-4 text-primary" aria-hidden="true" />
                  {col.title}
                </CardTitle>
                <Badge variant="outline" className="text-[10px] tabular-nums">
                  {col.rows.length} setup{col.rows.length === 1 ? "" : "s"}
                </Badge>
              </div>
              <p className="text-[11px] text-muted-foreground">{col.hint}</p>
            </CardHeader>
            <CardContent className="space-y-2 max-h-96 overflow-y-auto">
              {col.rows.length === 0 ? (
                <p className="text-xs text-muted-foreground py-4 text-center">
                  {(status?.runtime?.cycles_completed ?? 0) > 0
                    ? `No ${col.horizon === "LONG_TERM" ? "Long-Term positional" : "Short-Term"} setups found for this universe yet. Click "Run Scan Now (₹0)" to scan it.`
                    : `No alerts saved yet. Click "Run Scan Now (₹0)" above.`}
                </p>
              ) : (
                col.rows.slice(0, 6).map((a) => {
                  const strategyTags = inferStrategyTags(a.reasons);
                  return (
                    <div
                      key={`${col.horizon}-${a.id}`}
                      className="flex flex-wrap items-center justify-between gap-2.5 rounded-lg border border-border/70 bg-card/60 hover:bg-muted/35 p-2.5 text-xs tabular-nums transition-colors"
                    >
                      <div className="min-w-0 flex-1 space-y-1">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <Link href={`/charts?symbol=${encodeURIComponent(a.ticker)}`} className="font-semibold hover:text-primary hover:underline">
                            {a.ticker}
                          </Link>
                          <CanonicalSignalBadge direction={a.direction || "BUY"} size="xs" />
                          <span className="text-[11px] font-medium text-emerald-700 dark:text-emerald-300">
                            {a.success_probability}% odds
                          </span>
                          <StrategyTagPills tags={strategyTags} max={3} />
                        </div>
                        <div className="text-[11px] text-muted-foreground">
                          Entry <span className="text-foreground font-medium">₹{a.entry_limit}</span>
                          {" · "}
                          SL <span className="text-rose-500">₹{a.stop_loss}</span>
                          {" · "}
                          T1 <span className="text-emerald-500">₹{a.target_1}</span>
                        </div>
                      </div>
                      <div className="flex items-center gap-1.5 shrink-0">
                        <Link
                          href={`/charts?symbol=${encodeURIComponent(a.ticker)}`}
                          title={`Open ${a.ticker} chart`}
                          className="inline-flex items-center justify-center h-7 w-7 rounded-md border border-border text-muted-foreground hover:text-foreground hover:bg-secondary/70 transition-colors"
                        >
                          <CandlestickChart className="h-3.5 w-3.5" aria-hidden="true" />
                        </Link>
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          className="h-7 text-[11px] border-emerald-500/40 hover:bg-emerald-500/10 hover:text-emerald-700 dark:hover:text-emerald-300"
                          onClick={() => handleStageAlert(a, col.horizon)}
                        >
                          Stage Buy
                        </Button>
                      </div>
                    </div>
                  );
                })
              )}
            </CardContent>
          </Card>
        ))}
      </div>

      {/* Next-Day Paper Order Queue */}
      <Card>
        <CardHeader className="pb-3 flex flex-col sm:flex-row sm:items-center justify-between gap-2">
          <div>
            <CardTitle className="text-base flex items-center gap-2">
              <ShieldCheck className="h-4 w-4 text-primary" aria-hidden="true" />
              Next-Day Paper Order Queue (09:15 AM IST Virtual Orders)
            </CardTitle>
            <p className="text-xs text-muted-foreground">
              Stage paper buy limit or market-open orders now while market is closed. Converts to active paper trades on fill.
            </p>
          </div>
          <div className="flex gap-2">
            <Button type="button" size="sm" variant="outline" onClick={() => handleProcessFills(false)}>
              <CheckCircle2 className="h-3.5 w-3.5 mr-1" aria-hidden="true" />
              Check Fills
            </Button>
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          {/* Manual Stage Order Form */}
          <div className="grid grid-cols-2 sm:grid-cols-7 gap-2 items-end">
            <div className="col-span-2">
              <label className="text-[11px] text-muted-foreground block mb-1">Ticker</label>
              <TickerSearch
                value={orderTicker}
                onChange={(v) => setOrderTicker(v.toUpperCase())}
                placeholder="e.g. RELIANCE"
                className="h-8 text-xs"
              />
            </div>
            <div>
              <label className="text-[11px] text-muted-foreground block mb-1">Horizon</label>
              <select
                value={orderHorizon}
                onChange={(e) => setOrderHorizon(e.target.value as "SHORT_TERM" | "LONG_TERM")}
                className="w-full h-8 rounded-md border border-input bg-background px-2 text-xs"
              >
                <option value="SHORT_TERM">Short-Term</option>
                <option value="LONG_TERM">Long-Term</option>
              </select>
            </div>
            <div>
              <label className="text-[11px] text-muted-foreground block mb-1">Type</label>
              <select
                value={orderType}
                onChange={(e) => setOrderType(e.target.value as "LIMIT" | "MARKET_OPEN")}
                className="w-full h-8 rounded-md border border-input bg-background px-2 text-xs"
              >
                <option value="LIMIT">Limit</option>
                <option value="MARKET_OPEN">09:15 Open</option>
              </select>
            </div>
            <div>
              <label className="text-[11px] text-muted-foreground block mb-1">Limit ₹</label>
              <Input
                type="number"
                step="0.05"
                placeholder="LTP"
                value={limitPrice}
                onChange={(e) => setLimitPrice(e.target.value)}
                className="h-8 text-xs"
              />
            </div>
            <div>
              <label className="text-[11px] text-muted-foreground block mb-1">Qty</label>
              <Input
                type="number"
                min="1"
                value={quantity}
                onChange={(e) => setQuantity(e.target.value)}
                className="h-8 text-xs"
              />
            </div>
            <Button type="button" size="sm" className="h-8" onClick={handleManualStage} disabled={!orderTicker.trim()}>
              Stage Buy
            </Button>
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
            <Input
              type="number"
              step="0.05"
              placeholder="Optional Stop-Loss ₹"
              value={stopLoss}
              onChange={(e) => setStopLoss(e.target.value)}
              className="h-8 text-xs"
            />
            <Input
              type="number"
              step="0.05"
              placeholder="Optional Target ₹"
              value={targetPrice}
              onChange={(e) => setTargetPrice(e.target.value)}
              className="h-8 text-xs"
            />
          </div>

          {/* Orders List */}
          {orders.length === 0 ? (
            <p className="text-xs text-muted-foreground text-center py-3">
              No staged orders yet. Click &quot;Stage Buy&quot; on any Short-Term or Long-Term pick above.
            </p>
          ) : (
            <div className="space-y-1.5">
              {orders.slice(0, 12).map((ord) => (
                <div
                  key={ord.id}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border/70 px-3 py-2 text-xs tabular-nums"
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-semibold">{ord.ticker}</span>
                    <Badge variant="outline" className="text-[10px]">
                      {ord.horizon === "LONG_TERM" ? "Long-Term" : "Short-Term"}
                    </Badge>
                    <span className="text-muted-foreground">
                      {ord.order_type} BUY {ord.quantity} @ ₹{ord.limit_price}
                    </span>
                    {(ord.stop_loss || ord.target_price) && (
                      <span className="text-muted-foreground">
                        ({ord.stop_loss ? `SL ₹${ord.stop_loss}` : ""}{ord.stop_loss && ord.target_price ? " · " : ""}{ord.target_price ? `T1 ₹${ord.target_price}` : ""})
                      </span>
                    )}
                  </div>
                  <div className="flex items-center gap-2">
                    <Badge
                      variant={ord.status === "filled" ? "default" : "outline"}
                      className="text-[10px] uppercase"
                    >
                      {ord.status}
                      {ord.filled_price ? ` @ ₹${ord.filled_price}` : ""}
                    </Badge>
                    {ord.status === "queued" && (
                      <button
                        type="button"
                        onClick={() => handleCancelOrder(ord.id)}
                        title="Cancel staged order"
                        aria-label={`Cancel ${ord.ticker} staged order`}
                        className="text-muted-foreground hover:text-rose-500 transition-colors"
                      >
                        <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
