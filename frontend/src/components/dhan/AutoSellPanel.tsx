"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  cancelDhanOrder,
  checkDhanEdis,
  createDhanAutoSellRule,
  deleteDhanAutoSellRule,
  executeDhanAutoSell,
  generateDhanEdisForm,
  getDhanAutoSellOverview,
  getKiteLoginUrl,
  saveDhanAutoSellConfig,
  updateDhanAutoSellRule,
} from "@/lib/api";
import { toast } from "sonner";
import { useVisibleInterval } from "@/hooks/useVisibleInterval";
import { errorMessage, formatISTDateTime } from "@/lib/utils";
import {
  AlertTriangle,
  Clock,
  ExternalLink,
  FlaskConical,
  Loader2,
  Pencil,
  Play,
  Plus,
  RefreshCw,
  ShieldCheck,
  Trash2,
  XCircle,
} from "lucide-react";

type BrokerName = "DHAN" | "KITE";
type OrderTiming = "MARKET_OPEN_DAY" | "AMO" | "GTT";

interface AutoSellConfig {
  enabled: boolean;
  dry_run: boolean;
  execution_time_ist: string;
  amo_time_ist: string;
  telegram_alerts: boolean;
}

interface AutoSellRule {
  id: number;
  broker: BrokerName;
  symbol: string;
  exchange_segment: string;
  qty_mode: "ALL" | "PERCENT" | "FIXED";
  qty_value: number;
  limit_price: number;
  order_timing: OrderTiming;
  priority: number;
  enabled: boolean;
  notes?: string | null;
}

interface HoldingRow {
  broker: BrokerName;
  symbol: string;
  exchange_segment: string;
  security_id: string;
  isin?: string | null;
  available_qty: number;
  t1_qty: number;
  total_qty: number;
  avg_cost_price: number;
  ltp: number;
  pnl_pct: number;
}

interface PreviewRow {
  rule_id: number;
  broker: BrokerName;
  symbol: string;
  exchange_segment: string;
  qty_mode: string;
  qty_value: number;
  limit_price: number;
  order_timing: string;
  priority: number;
  enabled: boolean;
  available_qty: number;
  t1_qty: number;
  remaining_before: number;
  remaining_after: number;
  calculated_qty: number;
  est_value: number;
  action: string;
  reason: string;
  existing_order_id?: string | null;
}

interface OpenOrderRow {
  broker: BrokerName;
  order_id: string;
  symbol: string;
  exchange_segment: string;
  order_status: string;
  order_type: string;
  variety?: string;
  quantity: number;
  remaining_qty: number;
  filled_qty: number;
  price: number;
  after_market_order: boolean;
  create_time?: string;
  is_gtt?: boolean;
  is_open?: boolean;
}

interface LogRow {
  id: number;
  broker: BrokerName;
  run_id: string;
  trade_date: string;
  rule_id?: number | null;
  symbol: string;
  available_qty?: number | null;
  calculated_qty?: number | null;
  limit_price?: number | null;
  order_timing?: string | null;
  dry_run: boolean;
  status: string;
  dhan_order_id?: string | null;
  order_status?: string | null;
  message?: string | null;
  created_at?: string;
}

interface OverviewPayload {
  config: AutoSellConfig;
  runtime: {
    running?: boolean;
    last_run_at?: string | null;
    last_run_at_ist?: string | null;
    last_summary?: string | null;
    last_error?: string | null;
  };
  dhan_status: {
    configured: boolean;
    token_active: boolean;
    can_auto_refresh: boolean;
    has_pin: boolean;
    has_totp_secret: boolean;
    masked_client_id?: string;
    token_error?: string;
  };
  kite_status: {
    configured: boolean;
    token_active: boolean;
    masked_client_id?: string;
    user_name?: string;
    token_error?: string;
  };
  market_context: {
    now_ist: string;
    is_trading_day: boolean;
    next_scheduled_run_ist: string;
  };
  holdings_source: string;
  broker_error?: string | null;
  holdings: HoldingRow[];
  open_sell_orders: OpenOrderRow[];
  rules: AutoSellRule[];
  preview: PreviewRow[];
  logs: LogRow[];
}

interface EdisItem {
  symbol: string;
  isin?: string | null;
  available_qty?: number;
  approved_qty?: number;
  authorized?: boolean;
  status: string;
  remarks?: string;
}

interface AutoSellPanelProps {
  onGoToAuthTab?: () => void;
}

function actionBadgeClass(status: string): string {
  switch (status) {
    case "READY":
    case "PLACED":
    case "AUTHORIZED":
      return "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 border border-emerald-500/35";
    case "DRY_RUN":
      return "bg-amber-500/15 text-amber-700 dark:text-amber-300 border border-amber-500/35";
    case "SKIPPED_DUPLICATE":
      return "bg-sky-500/15 text-sky-700 dark:text-sky-300 border border-sky-500/35";
    case "SKIPPED_NEEDS_EDIS":
    case "SKIPPED_KITE_LOGIN_NEEDED":
    case "SKIPPED_DHAN_LOGIN_NEEDED":
    case "ERROR":
      return "bg-rose-500/15 text-rose-700 dark:text-rose-300 border border-rose-500/35";
    default:
      return "bg-muted text-muted-foreground border border-border";
  }
}

function brokerBadgeClass(broker: string): string {
  return broker === "KITE"
    ? "bg-orange-500/15 text-orange-700 dark:text-orange-300 border border-orange-500/35"
    : "bg-indigo-500/15 text-indigo-700 dark:text-indigo-300 border border-indigo-500/35";
}

export function AutoSellPanel({ onGoToAuthTab }: AutoSellPanelProps) {
  const [overview, setOverview] = useState<OverviewPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [edisItems, setEdisItems] = useState<EdisItem[] | null>(null);
  const [edisFormHtml, setEdisFormHtml] = useState<string | null>(null);

  // Rule form state
  const [editingRuleId, setEditingRuleId] = useState<number | null>(null);
  const [broker, setBroker] = useState<BrokerName>("DHAN");
  const [symbol, setSymbol] = useState("");
  const [exchangeSegment, setExchangeSegment] = useState<"NSE_EQ" | "BSE_EQ">("NSE_EQ");
  const [qtyMode, setQtyMode] = useState<"ALL" | "PERCENT" | "FIXED">("ALL");
  const [qtyValue, setQtyValue] = useState("100");
  const [limitPrice, setLimitPrice] = useState("");
  const [orderTiming, setOrderTiming] = useState<OrderTiming>("MARKET_OPEN_DAY");
  const [priority, setPriority] = useState("10");
  const [notes, setNotes] = useState("");

  const [execTimeIst, setExecTimeIst] = useState("09:15:15");
  const initExecTimeRef = useRef(false);

  const loadOverview = useCallback(async (live = true, silent = false) => {
    try {
      const data = (await getDhanAutoSellOverview(live)) as OverviewPayload;
      setOverview(data);
      setLoadError(null);
      if (!initExecTimeRef.current && data.config?.execution_time_ist) {
        setExecTimeIst(data.config.execution_time_ist);
        initExecTimeRef.current = true;
      }
    } catch (err) {
      const msg = errorMessage(err, "Failed to load Auto-Sell overview");
      setLoadError(msg);
      if (!silent) toast.error(msg);
    } finally {
      if (!silent) setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadOverview(true, false);
  }, [loadOverview]);

  // Keep holdings, live LTP, open sell orders, GTTs & execution logs live automatically
  useVisibleInterval(() => {
    if (busyAction === null) void loadOverview(true, true);
  }, 15_000);

  useEffect(() => {
    const onRefreshed = () => {
      if (busyAction === null) void loadOverview(true, true);
    };
    window.addEventListener("aquapro:data-refreshed", onRefreshed);
    return () => window.removeEventListener("aquapro:data-refreshed", onRefreshed);
  }, [busyAction, loadOverview]);

  function resetForm() {
    setEditingRuleId(null);
    setQtyMode("ALL");
    setQtyValue("100");
    setLimitPrice("");
    setOrderTiming(broker === "KITE" ? "GTT" : "MARKET_OPEN_DAY");
    setPriority("10");
    setNotes("");
  }

  function handleBrokerChange(next: BrokerName) {
    setBroker(next);
    if (next === "DHAN" && orderTiming === "GTT") {
      setOrderTiming("MARKET_OPEN_DAY");
    } else if (next === "KITE" && editingRuleId === null) {
      setOrderTiming("GTT");
    }
  }

  function startEditRule(r: AutoSellRule) {
    setEditingRuleId(r.id);
    setBroker(r.broker === "KITE" ? "KITE" : "DHAN");
    setSymbol(r.symbol);
    setExchangeSegment(r.exchange_segment === "BSE_EQ" ? "BSE_EQ" : "NSE_EQ");
    setQtyMode(r.qty_mode);
    setQtyValue(String(r.qty_value));
    setLimitPrice(String(r.limit_price));
    setOrderTiming(r.order_timing);
    setPriority(String(r.priority));
    setNotes(r.notes || "");
  }

  function quickSelectHolding(h: HoldingRow) {
    setEditingRuleId(null);
    setBroker(h.broker === "KITE" ? "KITE" : "DHAN");
    setSymbol(h.symbol);
    setExchangeSegment(h.exchange_segment === "BSE_EQ" ? "BSE_EQ" : "NSE_EQ");
    if (h.broker === "DHAN" && orderTiming === "GTT") {
      setOrderTiming("MARKET_OPEN_DAY");
    } else if (h.broker === "KITE") {
      setOrderTiming("GTT");
    }
    setLimitPrice(h.ltp > 0 ? String(Math.round(h.ltp * 105) / 100) : "");
  }

  async function handleConnectKite() {
    setBusyAction("kite-login");
    try {
      const res = (await getKiteLoginUrl()) as { login_url: string };
      if (!res.login_url || !res.login_url.startsWith("https://")) {
        throw new Error("Invalid Kite login URL received");
      }
      window.location.href = res.login_url;
    } catch (err) {
      toast.error(errorMessage(err, "Failed to start Kite OAuth"));
      setBusyAction(null);
    }
  }

  async function handleSaveRule(e: React.FormEvent) {
    e.preventDefault();
    const priceNum = Number(limitPrice);
    if (!symbol.trim() || !Number.isFinite(priceNum) || priceNum <= 0) {
      toast.error("Enter a valid stock symbol and positive target sell price.");
      return;
    }
    const qValNum = qtyMode === "ALL" ? 100 : Number(qtyValue);
    if (!Number.isFinite(qValNum) || qValNum <= 0) {
      toast.error("Enter a valid quantity / percentage.");
      return;
    }
    setBusyAction("save-rule");
    try {
      const payload = {
        broker,
        symbol: symbol.trim().toUpperCase(),
        exchange_segment: exchangeSegment,
        qty_mode: qtyMode,
        qty_value: qValNum,
        limit_price: priceNum,
        order_timing: orderTiming,
        priority: priority.trim() !== "" && Number.isFinite(Number(priority)) ? Math.max(0, Math.round(Number(priority))) : 100,
        notes: notes.trim() || undefined,
      };
      if (editingRuleId !== null) {
        await updateDhanAutoSellRule(editingRuleId, payload);
        toast.success(`Updated ${broker} rule for ${payload.symbol}`);
      } else {
        await createDhanAutoSellRule({ ...payload, enabled: true });
        toast.success(`Added ${broker} auto-sell rule for ${payload.symbol} @ ₹${priceNum}`);
      }
      resetForm();
      await loadOverview(false);
    } catch (err) {
      toast.error(errorMessage(err, "Failed to save auto-sell rule"));
    } finally {
      setBusyAction(null);
    }
  }

  async function handleToggleRuleEnabled(r: AutoSellRule) {
    setBusyAction(`toggle-${r.id}`);
    try {
      await updateDhanAutoSellRule(r.id, { enabled: !r.enabled });
      await loadOverview(false);
    } catch (err) {
      toast.error(errorMessage(err, "Failed to update rule"));
    } finally {
      setBusyAction(null);
    }
  }

  async function handleDeleteRule(r: AutoSellRule) {
    setBusyAction(`delete-${r.id}`);
    try {
      await deleteDhanAutoSellRule(r.id);
      if (editingRuleId === r.id) resetForm();
      toast.success(`Deleted ${r.broker} ${r.symbol} rule`);
      await loadOverview(false);
    } catch (err) {
      toast.error(errorMessage(err, "Failed to delete rule"));
    } finally {
      setBusyAction(null);
    }
  }

  async function handleConfigUpdate(patch: Partial<AutoSellConfig>, successMsg: string) {
    setBusyAction("config");
    try {
      await saveDhanAutoSellConfig(patch);
      if (patch.execution_time_ist) {
        setExecTimeIst(patch.execution_time_ist);
      }
      toast.success(successMsg);
      await loadOverview(false);
    } catch (err) {
      toast.error(errorMessage(err, "Failed to save Auto-Sell config"));
    } finally {
      setBusyAction(null);
    }
  }

  async function handleExecute(dryRunOverride: boolean) {
    if (!dryRunOverride) {
      if (overview?.config?.dry_run !== false) {
        toast.error("Order Mode is DRY-RUN (Safe). Switch Order Mode to LIVE ORDERS first.");
        return;
      }
      const readyCount = overview?.preview.filter((p) => p.action === "READY").length ?? 0;
      const ok = window.confirm(
        readyCount > 0
          ? `Place ${readyCount} LIVE CNC LIMIT SELL order(s) across your configured brokers right now?`
          : "Run LIVE auto-sell execution right now?",
      );
      if (!ok) return;
    }
    setBusyAction(dryRunOverride ? "exec-dry" : "exec-live");
    try {
      const res = (await executeDhanAutoSell({ dry_run: dryRunOverride })) as { summary?: string };
      toast.success(res.summary || (dryRunOverride ? "Dry-Run completed" : "Live execution finished"));
      await loadOverview(true);
    } catch (err) {
      toast.error(errorMessage(err, "Execution failed"));
    } finally {
      setBusyAction(null);
    }
  }

  async function handleCancelOrder(o: OpenOrderRow) {
    const ok = window.confirm(`Cancel ${o.broker} order/trigger #${o.order_id} (${o.symbol})?`);
    if (!ok) return;
    setBusyAction(`cancel-${o.order_id}`);
    try {
      await cancelDhanOrder(o.order_id, o.broker, o.variety || "regular");
      toast.success(`Cancelled ${o.broker} order #${o.order_id}`);
      await loadOverview(true);
    } catch (err) {
      toast.error(errorMessage(err, "Failed to cancel order"));
    } finally {
      setBusyAction(null);
    }
  }

  async function handleCheckEdis() {
    setBusyAction("edis-check");
    try {
      const res = (await checkDhanEdis()) as { items?: EdisItem[] };
      setEdisItems(res.items || []);
      toast.info(`Checked Dhan DDPI / eDIS status for ${(res.items || []).length} holding(s)`);
    } catch (err) {
      toast.error(errorMessage(err, "Failed to check eDIS status"));
    } finally {
      setBusyAction(null);
    }
  }

  async function handleOpenEdisForm(sym: string) {
    setBusyAction(`edis-form-${sym}`);
    try {
      const res = (await generateDhanEdisForm(sym)) as {
        form?: { edisFormHtml?: string; formHtml?: string; data?: { edisFormHtml?: string } };
      };
      const html =
        res.form?.edisFormHtml || res.form?.formHtml || res.form?.data?.edisFormHtml || "";
      if (html) {
        setEdisFormHtml(html);
        toast.success(`TPIN generated & CDSL eDIS form ready for ${sym}`);
      } else {
        toast.success(`Triggered Dhan eDIS TPIN request for ${sym}`);
      }
    } catch (err) {
      toast.error(errorMessage(err, `Failed to open CDSL eDIS form for ${sym}`));
    } finally {
      setBusyAction(null);
    }
  }

  if (loading && !overview) {
    return (
      <Card>
        <CardContent className="py-10 flex items-center justify-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin" />
          Loading Dhan &amp; Kite Holdings + Auto-Sell Rules...
        </CardContent>
      </Card>
    );
  }

  if (!overview && loadError) {
    return (
      <Card className="border-rose-500/40 bg-rose-500/5">
        <CardContent className="py-8 flex flex-col items-center justify-center gap-3 text-xs">
          <p className="text-rose-500 font-semibold">{loadError}</p>
          <Button size="sm" variant="outline" onClick={() => { setLoading(true); void loadOverview(true); }}>
            Retry
          </Button>
        </CardContent>
      </Card>
    );
  }

  const cfg = overview?.config;
  const dhanSt = overview?.dhan_status;
  const kiteSt = overview?.kite_status;
  const previewByRuleId = new Map<number, PreviewRow>();
  for (const p of overview?.preview || []) {
    previewByRuleId.set(p.rule_id, p);
  }
  const hasAnyLiveBroker = Boolean(dhanSt?.token_active || kiteSt?.token_active);

  return (
    <div className="space-y-4">
      {/* Control & Readiness Header */}
      <Card>
        <CardHeader className="pb-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <CardTitle className="text-base flex items-center gap-2">
                <Clock className="h-4 w-4 text-primary" />
                Automated Daily Sell Orders (DhanHQ v2 + Zerodha Kite)
              </CardTitle>
              <p className="text-xs text-muted-foreground mt-0.5">
                Re-places unfilled DAY sell orders automatically at {cfg?.execution_time_ist || "09:15:15"} IST (Dhan uses TOTP+PIN unattended; Kite supports 365-day GTT triggers or auto-execution immediately upon 1-click Kite login).
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="button"
                size="sm"
                variant="outline"
                className="h-8 text-xs gap-1"
                onClick={() => void loadOverview()}
                disabled={busyAction !== null}
              >
                <RefreshCw className="h-3.5 w-3.5" />
                Refresh
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                className="h-8 text-xs gap-1"
                onClick={() => void handleCheckEdis()}
                disabled={busyAction !== null || !dhanSt?.token_active}
              >
                <ShieldCheck className="h-3.5 w-3.5" />
                Check Dhan DDPI
              </Button>
            </div>
          </div>
        </CardHeader>
        <CardContent className="space-y-3">
          {/* Status Pills */}
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5 gap-2 text-xs">
            <div className="rounded-lg border p-2.5 flex items-center justify-between">
              <span className="text-muted-foreground">Dhan Auth</span>
              {dhanSt?.token_active ? (
                <Badge className="bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 border border-emerald-500/30">
                  Connected ({dhanSt.masked_client_id})
                </Badge>
              ) : (
                <Button size="sm" variant="link" className="h-auto p-0 text-xs text-rose-500" onClick={onGoToAuthTab}>
                  Connect Dhan
                </Button>
              )}
            </div>

            <div className="rounded-lg border p-2.5 flex items-center justify-between">
              <span className="text-muted-foreground">Dhan TOTP+PIN</span>
              {dhanSt?.can_auto_refresh ? (
                <Badge className="bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 border border-emerald-500/30">
                  Auto Ready
                </Badge>
              ) : (
                <Button size="sm" variant="link" className="h-auto p-0 text-xs text-amber-600" onClick={onGoToAuthTab}>
                  Setup TOTP
                </Button>
              )}
            </div>

            <div className="rounded-lg border p-2.5 flex items-center justify-between">
              <span className="text-muted-foreground">Zerodha Kite</span>
              {kiteSt?.token_active ? (
                <Badge className="bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 border border-emerald-500/30">
                  Connected ({kiteSt.masked_client_id || "OK"})
                </Badge>
              ) : kiteSt?.configured ? (
                <Button
                  type="button"
                  size="sm"
                  variant="link"
                  className="h-auto p-0 text-xs text-orange-600 dark:text-orange-400"
                  onClick={() => void handleConnectKite()}
                  disabled={busyAction !== null}
                >
                  <ExternalLink className="h-3 w-3 mr-1" />
                  Connect 1-Click
                </Button>
              ) : (
                <Badge variant="outline">Not Configured</Badge>
              )}
            </div>

            <div className="rounded-lg border p-2.5 flex items-center justify-between">
              <span className="text-muted-foreground">Daily Scheduler</span>
              <Button
                type="button"
                size="sm"
                variant={cfg?.enabled ? "default" : "outline"}
                className="h-6 px-2 text-[11px]"
                disabled={busyAction !== null}
                onClick={() =>
                  void handleConfigUpdate(
                    { enabled: !cfg?.enabled },
                    cfg?.enabled ? "Daily Auto-Sell Scheduler paused" : "Daily Auto-Sell Scheduler enabled",
                  )
                }
              >
                {cfg?.enabled ? "ON · Auto" : "PAUSED · Enable"}
              </Button>
            </div>

            <div className="rounded-lg border p-2.5 flex flex-wrap items-center justify-between gap-2">
              <span className="text-muted-foreground">Order Mode</span>
              <Button
                type="button"
                size="sm"
                variant={!cfg || cfg.dry_run ? "outline" : "destructive"}
                className="h-6 px-2 text-[11px]"
                disabled={busyAction !== null || !cfg}
                onClick={() => {
                  if (!cfg) return;
                  if (cfg.dry_run) {
                    const ok = window.confirm("Switch Auto-Sell from Safe DRY-RUN to LIVE REAL ORDERS?");
                    if (!ok) return;
                  }
                  void handleConfigUpdate(
                    { dry_run: !cfg.dry_run },
                    cfg.dry_run ? "Switched to LIVE real orders" : "Switched to Safe DRY-RUN preview mode",
                  );
                }}
              >
                {!cfg ? "Unavailable" : cfg.dry_run ? "DRY-RUN (Safe)" : "LIVE ORDERS"}
              </Button>
            </div>
          </div>

          {!dhanSt?.can_auto_refresh && (
            <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 p-2.5 text-xs flex flex-wrap items-center justify-between gap-2 text-amber-800 dark:text-amber-300">
              <div className="flex items-center gap-2">
                <AlertTriangle className="h-4 w-4 shrink-0" />
                <span>
                  For unattended <strong>Dhan</strong> orders, save your <strong>PIN + TOTP Secret</strong> on Connection &amp; Sync. For <strong>Kite</strong>, use <strong>Kite GTT (365-day trigger)</strong> so sells stay active all year without daily login, or enable <strong>DAY</strong> orders to auto-run after 1-click Kite OAuth.
                </span>
              </div>
              {onGoToAuthTab && (
                <Button size="sm" variant="outline" className="h-7 text-xs" onClick={onGoToAuthTab}>
                  Configure Dhan TOTP + PIN
                </Button>
              )}
            </div>
          )}

          {overview?.rules.some((r) => r.enabled && r.broker === "KITE" && r.order_timing !== "GTT") && (
            <div className="rounded-lg border border-orange-500/40 bg-orange-500/10 p-2.5 text-xs flex flex-wrap items-center justify-between gap-2 text-orange-800 dark:text-orange-300">
              <div className="flex items-center gap-2">
                <AlertTriangle className="h-4 w-4 shrink-0" />
                <span>
                  <strong>Why Kite asks for 2FA daily:</strong> Zerodha expires Kite tokens every morning (~6 AM IST) with no official TOTP auto-login API. Switch your Kite <strong>DAY/AMO</strong> rules to <strong>Kite GTT (365-Day Trigger)</strong> — after one login to place the GTT, Zerodha keeps it active for a year with zero daily OTP.
                </span>
              </div>
              <Button
                type="button"
                size="sm"
                variant="outline"
                className="h-7 text-xs"
                disabled={busyAction !== null}
                onClick={async () => {
                  const targets = (overview?.rules || []).filter(
                    (r) => r.enabled && r.broker === "KITE" && r.order_timing !== "GTT",
                  );
                  if (!targets.length) return;
                  setBusyAction("switch-kite-gtt");
                  try {
                    await Promise.all(
                      targets.map((r) => updateDhanAutoSellRule(r.id, { order_timing: "GTT" })),
                    );
                    toast.success(`Switched ${targets.length} Kite rule(s) to 365-day GTT`);
                    await loadOverview();
                  } catch (err) {
                    toast.error(errorMessage(err, "Failed to switch Kite rules to GTT"));
                  } finally {
                    setBusyAction(null);
                  }
                }}
              >
                {busyAction === "switch-kite-gtt" ? (
                  <Loader2 className="h-3 w-3 mr-1 animate-spin" />
                ) : null}
                Switch Kite Rules to GTT
              </Button>
            </div>
          )}

          {/* Timing & Execute Actions */}
          <div className="flex flex-wrap items-end justify-between gap-3 pt-1">
            <div className="flex flex-wrap items-end gap-2">
              <div>
                <label className="block text-[11px] text-muted-foreground mb-1">Market-Open Run Time (IST)</label>
                <div className="flex items-center gap-1.5">
                  <Input
                    value={execTimeIst}
                    onChange={(e) => setExecTimeIst(e.target.value)}
                    placeholder="09:15:15"
                    className="h-8 w-28 font-mono text-xs"
                  />
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    className="h-8 text-xs"
                    disabled={busyAction !== null}
                    onClick={() =>
                      void handleConfigUpdate({ execution_time_ist: execTimeIst }, `Saved run time ${execTimeIst} IST`)
                    }
                  >
                    Save Time
                  </Button>
                </div>
              </div>
              <Button
                type="button"
                size="sm"
                variant={cfg?.telegram_alerts ? "default" : "outline"}
                className="h-8 text-xs"
                disabled={busyAction !== null}
                onClick={() =>
                  void handleConfigUpdate(
                    { telegram_alerts: !cfg?.telegram_alerts },
                    cfg?.telegram_alerts ? "Telegram alerts off" : "Telegram alerts enabled",
                  )
                }
              >
                Telegram Alerts: {cfg?.telegram_alerts ? "ON" : "OFF"}
              </Button>
              <div className="text-[11px] text-muted-foreground px-2 pb-1">
                Next Auto Run: <span className="font-mono text-foreground">{overview?.market_context.next_scheduled_run_ist}</span>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="button"
                size="sm"
                variant="outline"
                className="h-8 text-xs gap-1.5"
                disabled={busyAction !== null}
                onClick={() => void handleExecute(true)}
              >
                {busyAction === "exec-dry" ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <FlaskConical className="h-3.5 w-3.5" />}
                Run Dry-Run Preview
              </Button>
              <Button
                type="button"
                size="sm"
                className="h-8 text-xs gap-1.5 bg-emerald-600 hover:bg-emerald-700 text-white"
                disabled={busyAction !== null || !hasAnyLiveBroker || !cfg || cfg.dry_run}
                title={cfg?.dry_run ? "Switch Order Mode to LIVE ORDERS first" : "Execute live CNC LIMIT SELL orders"}
                onClick={() => void handleExecute(false)}
              >
                {busyAction === "exec-live" ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
                {cfg?.dry_run ? "Enable Live Mode First" : "Execute Live Sell Orders Now"}
              </Button>
            </div>
          </div>
        </CardContent>
      </Card>

      {/* DDPI / eDIS Results */}
      {edisItems && (
        <Card>
          <CardHeader className="py-2.5 flex flex-row flex-wrap items-center justify-between gap-2">
            <CardTitle className="text-sm">Dhan DDPI / CDSL eDIS Authorization Status</CardTitle>
            <Button size="sm" variant="ghost" className="h-7 text-xs" onClick={() => setEdisItems(null)}>
              Close
            </Button>
          </CardHeader>
          <CardContent className="pt-0">
            {edisItems.length === 0 ? (
              <p className="text-xs text-muted-foreground">No Dhan holdings found.</p>
            ) : (
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2">
                {edisItems.map((it) => (
                  <div key={it.symbol} className="rounded-lg border p-2.5 text-xs flex items-center justify-between gap-2">
                    <div className="min-w-0">
                      <div className="font-semibold truncate">{it.symbol}</div>
                      <div className="text-[11px] text-muted-foreground font-mono">
                        {it.isin || "No ISIN"} · Approved {it.approved_qty ?? 0}/{it.available_qty ?? 0}
                      </div>
                      {it.remarks && <div className="text-[11px] text-muted-foreground truncate max-w-[200px]">{it.remarks}</div>}
                    </div>
                    <div className="flex flex-col items-end gap-1 shrink-0">
                      <Badge className={actionBadgeClass(it.authorized ? "AUTHORIZED" : "SKIPPED_NEEDS_EDIS")}>
                        {it.authorized ? "DDPI / OK" : it.status}
                      </Badge>
                      {!it.authorized && (
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={busyAction !== null}
                          className="h-6 px-2 text-[10px]"
                          onClick={() => void handleOpenEdisForm(it.symbol)}
                        >
                          Approve TPIN
                        </Button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
            {edisFormHtml && (
              <div className="mt-3 rounded-lg border p-2 bg-muted/40">
                <div className="flex items-center justify-between text-xs mb-1">
                  <span className="font-medium">CDSL eDIS Authorization Form</span>
                  <Button size="sm" variant="ghost" className="h-6 text-[11px]" onClick={() => setEdisFormHtml(null)}>
                    Dismiss
                  </Button>
                </div>
                <iframe
                  title="Dhan CDSL eDIS Form"
                  sandbox="allow-forms allow-scripts"
                  srcDoc={edisFormHtml}
                  className="w-full h-[420px] rounded border bg-white"
                />
              </div>
            )}
          </CardContent>
        </Card>
      )}

      {/* Rule Builder + Holdings Quick-Pick */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        <Card className="lg:col-span-5">
          <CardHeader className="pb-2">
            <CardTitle className="text-sm flex items-center gap-1.5">
              {editingRuleId !== null ? <Pencil className="h-4 w-4 text-amber-500" /> : <Plus className="h-4 w-4 text-primary" />}
              {editingRuleId !== null ? `Edit Rule #${editingRuleId}` : "Add Auto-Sell Rule (Dhan or Kite)"}
            </CardTitle>
          </CardHeader>
          <CardContent>
            <form onSubmit={handleSaveRule} className="space-y-3 text-xs">
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                <div>
                  <label className="block text-[11px] text-muted-foreground mb-1">Broker</label>
                  <select
                    value={broker}
                    onChange={(e) => handleBrokerChange(e.target.value as BrokerName)}
                    className="w-full h-8 rounded-md border border-input bg-background px-2 text-xs font-medium"
                  >
                    <option value="DHAN">DhanHQ v2</option>
                    <option value="KITE">Zerodha Kite</option>
                  </select>
                </div>
                <div>
                  <label className="block text-[11px] text-muted-foreground mb-1">Stock Symbol</label>
                  <Input
                    value={symbol}
                    onChange={(e) => setSymbol(e.target.value.toUpperCase())}
                    placeholder="AVANTIFEED"
                    className="h-8 font-mono uppercase"
                  />
                </div>
                <div>
                  <label className="block text-[11px] text-muted-foreground mb-1">Exchange</label>
                  <select
                    value={exchangeSegment}
                    onChange={(e) => setExchangeSegment(e.target.value as "NSE_EQ" | "BSE_EQ")}
                    className="w-full h-8 rounded-md border border-input bg-background px-2 text-xs"
                  >
                    <option value="NSE_EQ">NSE</option>
                    <option value="BSE_EQ">BSE</option>
                  </select>
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                <div>
                  <label className="block text-[11px] text-muted-foreground mb-1">Qty Type</label>
                  <select
                    value={qtyMode}
                    onChange={(e) => setQtyMode(e.target.value as "ALL" | "PERCENT" | "FIXED")}
                    className="w-full h-8 rounded-md border border-input bg-background px-2 text-xs"
                  >
                    <option value="ALL">ALL (100%)</option>
                    <option value="PERCENT">% of Remaining</option>
                    <option value="FIXED">Fixed Shares</option>
                  </select>
                </div>
                <div>
                  <label className="block text-[11px] text-muted-foreground mb-1">
                    {qtyMode === "PERCENT" ? "% Value" : qtyMode === "FIXED" ? "Shares" : "Value"}
                  </label>
                  <Input
                    type="number"
                    step="1"
                    min="1"
                    max={qtyMode === "PERCENT" ? "100" : undefined}
                    disabled={qtyMode === "ALL"}
                    value={qtyMode === "ALL" ? "100" : qtyValue}
                    onChange={(e) => setQtyValue(e.target.value)}
                    className="h-8 font-mono"
                  />
                </div>
                <div>
                  <label className="block text-[11px] text-muted-foreground mb-1">Target Sell ₹</label>
                  <Input
                    type="number"
                    step="0.05"
                    min="0.05"
                    value={limitPrice}
                    onChange={(e) => setLimitPrice(e.target.value)}
                    placeholder="865"
                    className="h-8 font-mono"
                  />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-2">
                <div>
                  <label className="block text-[11px] text-muted-foreground mb-1">Order Mode</label>
                  <select
                    value={orderTiming}
                    onChange={(e) => setOrderTiming(e.target.value as OrderTiming)}
                    className="w-full h-8 rounded-md border border-input bg-background px-2 text-xs"
                  >
                    <option value="MARKET_OPEN_DAY">Daily Regular DAY (09:15 IST)</option>
                    <option value="AMO">Pre-Market AMO (08:45 IST)</option>
                    {broker === "KITE" && <option value="GTT">Kite GTT (365-Day Trigger)</option>}
                  </select>
                </div>
                <div>
                  <label className="block text-[11px] text-muted-foreground mb-1">Priority (low = first)</label>
                  <Input
                    type="number"
                    min="1"
                    max="9999"
                    value={priority}
                    onChange={(e) => setPriority(e.target.value)}
                    className="h-8 font-mono"
                  />
                </div>
              </div>

              <div>
                <label className="block text-[11px] text-muted-foreground mb-1">Notes (optional)</label>
                <Input
                  value={notes}
                  onChange={(e) => setNotes(e.target.value)}
                  placeholder="e.g. Swing target exit"
                  className="h-8 text-xs"
                />
              </div>

              <div className="flex items-center gap-2 pt-1">
                <Button type="submit" size="sm" className="h-8 text-xs flex-1" disabled={busyAction === "save-rule"}>
                  {busyAction === "save-rule" && <Loader2 className="h-3.5 w-3.5 mr-1 animate-spin" />}
                  {editingRuleId !== null ? "Update Rule" : `Add ${broker} Auto-Sell Rule`}
                </Button>
                {editingRuleId !== null && (
                  <Button type="button" size="sm" variant="outline" className="h-8 text-xs" onClick={resetForm}>
                    Cancel
                  </Button>
                )}
              </div>
              <p className="text-[11px] text-muted-foreground">
                {broker === "KITE"
                  ? "Tip: Kite GTT stays live on Zerodha servers for 365 days without needing daily login. Daily DAY/AMO orders run at 09:15 IST (if logged in) or immediately after 1-click Kite login."
                  : "Tip: Multiple rules on the same stock (e.g. 50% @ ₹865 then 90% @ ₹900) allocate sequentially from remaining shares."}
              </p>
            </form>
          </CardContent>
        </Card>

        {/* Live & Cached Broker Holdings */}
        <Card className="lg:col-span-7">
          <CardHeader className="pb-2">
            <div className="flex items-center justify-between gap-2">
              <CardTitle className="text-sm">
                Broker Holdings — Dhan &amp; Kite ({overview?.holdings.length || 0})
              </CardTitle>
              <Badge variant="outline" className="text-[10px]">
                {overview?.holdings_source || "unavailable"}
              </Badge>
            </div>
          </CardHeader>
          <CardContent className="pt-0">
            {overview?.broker_error && (
              <p className="text-xs text-amber-600 dark:text-amber-400 mb-2">
                {overview.broker_error}
              </p>
            )}
            {!overview?.holdings.length ? (
              <p className="text-xs text-muted-foreground py-4">
                No holdings loaded yet. Connect Dhan or Kite (1-Click) to populate holdings automatically.
              </p>
            ) : (
              <div className="max-h-[300px] overflow-auto rounded-md border">
                <Table className="min-w-[520px]">
                  <TableHeader className="sticky top-0 z-10 bg-card">
                    <TableRow>
                      <TableHead className="text-xs">Broker</TableHead>
                      <TableHead className="text-xs">Symbol</TableHead>
                      <TableHead className="text-xs text-right">Avail</TableHead>
                      <TableHead className="text-xs text-right">T+1</TableHead>
                      <TableHead className="text-xs text-right">LTP ₹</TableHead>
                      <TableHead className="text-xs text-right">P&amp;L</TableHead>
                      <TableHead className="text-xs text-right">Use</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {overview.holdings.map((h) => (
                      <TableRow key={`${h.broker}-${h.symbol}`}>
                        <TableCell className="text-xs">
                          <Badge className={`text-[10px] ${brokerBadgeClass(h.broker)}`}>{h.broker}</Badge>
                        </TableCell>
                        <TableCell className="text-xs font-mono font-semibold">{h.symbol}</TableCell>
                        <TableCell className="text-xs text-right font-mono">{h.available_qty}</TableCell>
                        <TableCell className="text-xs text-right font-mono text-muted-foreground">{h.t1_qty}</TableCell>
                        <TableCell className="text-xs text-right font-mono">₹{h.ltp.toFixed(2)}</TableCell>
                        <TableCell
                          className={`text-xs text-right font-mono ${
                            h.pnl_pct >= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600 dark:text-rose-400"
                          }`}
                        >
                          {h.pnl_pct >= 0 ? "+" : ""}
                          {h.pnl_pct.toFixed(1)}%
                        </TableCell>
                        <TableCell className="text-right">
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            className="h-6 px-2 text-[11px]"
                            onClick={() => quickSelectHolding(h)}
                          >
                            Use
                          </Button>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            )}
          </CardContent>
        </Card>
      </div>

      {/* Configured Rules + Live Today Allocation Preview */}
      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="text-sm">
            Configured Sell Rules &amp; Live Allocation Preview ({overview?.rules.length || 0})
          </CardTitle>
        </CardHeader>
        <CardContent className="pt-0">
          {!overview?.rules.length ? (
            <p className="text-xs text-muted-foreground py-4">
              No auto-sell rules yet. Add a rule for either Dhan or Zerodha Kite above.
            </p>
          ) : (
            <div className="overflow-auto rounded-md border">
              <Table className="min-w-[780px]">
                <TableHeader className="sticky top-0 z-10 bg-card">
                  <TableRow>
                    <TableHead className="text-xs">Broker</TableHead>
                    <TableHead className="text-xs">Prio</TableHead>
                    <TableHead className="text-xs">Symbol</TableHead>
                    <TableHead className="text-xs">Rule</TableHead>
                    <TableHead className="text-xs text-right">Target ₹</TableHead>
                    <TableHead className="text-xs text-right">Avail → Qty</TableHead>
                    <TableHead className="text-xs">Preview Status</TableHead>
                    <TableHead className="text-xs">Mode</TableHead>
                    <TableHead className="text-xs text-right">Controls</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {overview.rules.map((r) => {
                    const prev = previewByRuleId.get(r.id);
                    const ruleDesc =
                      r.qty_mode === "ALL"
                        ? "ALL (100%)"
                        : r.qty_mode === "PERCENT"
                          ? `${r.qty_value}% rem`
                          : `${r.qty_value} sh`;
                    return (
                      <TableRow key={r.id} className={!r.enabled ? "opacity-55" : ""}>
                        <TableCell className="text-xs">
                          <Badge className={`text-[10px] ${brokerBadgeClass(r.broker)}`}>{r.broker}</Badge>
                        </TableCell>
                        <TableCell className="text-xs font-mono">{r.priority}</TableCell>
                        <TableCell className="text-xs">
                          <div className="font-mono font-semibold">{r.symbol}</div>
                          <div className="text-[10px] text-muted-foreground">{r.exchange_segment}</div>
                        </TableCell>
                        <TableCell className="text-xs font-mono">{ruleDesc}</TableCell>
                        <TableCell className="text-xs text-right font-mono font-semibold">₹{r.limit_price.toFixed(2)}</TableCell>
                        <TableCell className="text-xs text-right font-mono">
                          {prev ? `${prev.available_qty} → ${prev.calculated_qty}` : "—"}
                        </TableCell>
                        <TableCell className="text-xs">
                          {prev ? (
                            <div className="space-y-0.5">
                              <Badge className={`text-[10px] ${actionBadgeClass(prev.action)}`}>{prev.action}</Badge>
                              <div className="text-[10px] text-muted-foreground max-w-[240px] truncate" title={prev.reason}>
                                {prev.reason}
                              </div>
                            </div>
                          ) : (
                            "—"
                          )}
                        </TableCell>
                        <TableCell className="text-xs font-mono">
                          {r.order_timing === "GTT" ? "GTT 365d" : r.order_timing === "AMO" ? "AMO 08:45" : "DAY 09:15"}
                        </TableCell>
                        <TableCell className="text-right whitespace-nowrap space-x-1">
                          <Button
                            type="button"
                            size="sm"
                            variant={r.enabled ? "default" : "outline"}
                            className="h-6 px-2 text-[10px]"
                            onClick={() => void handleToggleRuleEnabled(r)}
                            disabled={busyAction !== null}
                          >
                            {r.enabled ? "Active" : "Paused"}
                          </Button>
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            className="h-6 px-1.5"
                            onClick={() => startEditRule(r)}
                            title="Edit Rule"
                          >
                            <Pencil className="h-3 w-3" />
                          </Button>
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            className="h-6 px-1.5 text-rose-600"
                            onClick={() => void handleDeleteRule(r)}
                            disabled={busyAction !== null}
                            title="Delete Rule"
                          >
                            <Trash2 className="h-3 w-3" />
                          </Button>
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </div>
          )}
        </CardContent>
      </Card>

      {/* Open Broker Sell Orders & Kite GTTs */}
      {overview && overview.open_sell_orders.length > 0 && (
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">Active / Executed Sell Orders &amp; Kite GTTs ({overview.open_sell_orders.length})</CardTitle>
          </CardHeader>
          <CardContent className="pt-0">
            <div className="overflow-auto rounded-md border">
              <Table className="min-w-[640px]">
                <TableHeader className="sticky top-0 z-10 bg-card">
                  <TableRow>
                    <TableHead className="text-xs">Broker</TableHead>
                    <TableHead className="text-xs">Order / GTT ID</TableHead>
                    <TableHead className="text-xs">Symbol</TableHead>
                    <TableHead className="text-xs text-right">Qty (Filled)</TableHead>
                    <TableHead className="text-xs text-right">Price ₹</TableHead>
                    <TableHead className="text-xs">Status</TableHead>
                    <TableHead className="text-xs text-right">Action</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {overview.open_sell_orders.map((o) => (
                    <TableRow key={`${o.broker}-${o.order_id}`}>
                      <TableCell className="text-xs">
                        <Badge className={`text-[10px] ${brokerBadgeClass(o.broker)}`}>{o.broker}</Badge>
                      </TableCell>
                      <TableCell className="text-xs font-mono">{o.order_id}</TableCell>
                      <TableCell className="text-xs font-mono font-semibold">{o.symbol}</TableCell>
                      <TableCell className="text-xs text-right font-mono">
                        {o.quantity} ({o.filled_qty})
                      </TableCell>
                      <TableCell className="text-xs text-right font-mono">₹{o.price.toFixed(2)}</TableCell>
                      <TableCell className="text-xs">
                        <Badge variant="outline" className="text-[10px]">
                          {o.order_status}
                          {o.after_market_order ? " · AMO" : ""}
                        </Badge>
                      </TableCell>
                      <TableCell className="text-right">
                        {o.is_open && (
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            className="h-6 px-2 text-[10px] text-rose-600"
                            disabled={busyAction !== null}
                            onClick={() => void handleCancelOrder(o)}
                          >
                            <XCircle className="h-3 w-3 mr-1" />
                            Cancel
                          </Button>
                        )}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          </CardContent>
        </Card>
      )}

      {/* Daily Execution Audit Log */}
      <Card>
        <CardHeader className="pb-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <CardTitle className="text-sm">Execution Log History</CardTitle>
            {overview?.runtime.last_summary && (
              <span className="text-[11px] text-muted-foreground font-mono">
                Last: {overview.runtime.last_run_at_ist} · {overview.runtime.last_summary}
              </span>
            )}
          </div>
        </CardHeader>
        <CardContent className="pt-0">
          {!overview?.logs.length ? (
            <p className="text-xs text-muted-foreground py-3">
              No execution logs yet. Click &ldquo;Run Dry-Run Preview&rdquo; above to test your Dhan &amp; Kite rules safely.
            </p>
          ) : (
            <div className="max-h-[300px] overflow-auto rounded-md border">
              <Table className="min-w-[680px]">
                <TableHeader className="sticky top-0 z-10 bg-card">
                  <TableRow>
                    <TableHead className="text-xs">Time (IST)</TableHead>
                    <TableHead className="text-xs">Broker</TableHead>
                    <TableHead className="text-xs">Symbol</TableHead>
                    <TableHead className="text-xs text-right">Qty @ ₹</TableHead>
                    <TableHead className="text-xs">Status</TableHead>
                    <TableHead className="text-xs">Order ID</TableHead>
                    <TableHead className="text-xs">Message</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {overview.logs.map((l) => (
                    <TableRow key={l.id}>
                      <TableCell className="text-[11px] font-mono whitespace-nowrap">
                        {l.created_at ? formatISTDateTime(l.created_at) : l.trade_date}
                      </TableCell>
                      <TableCell className="text-xs">
                        <Badge className={`text-[10px] ${brokerBadgeClass(l.broker)}`}>{l.broker}</Badge>
                      </TableCell>
                      <TableCell className="text-xs font-mono font-semibold">{l.symbol}</TableCell>
                      <TableCell className="text-xs text-right font-mono">
                        {l.calculated_qty ?? 0} @ ₹{(l.limit_price ?? 0).toFixed(2)}
                      </TableCell>
                      <TableCell className="text-xs">
                        <Badge className={`text-[10px] ${actionBadgeClass(l.status)}`}>{l.status}</Badge>
                      </TableCell>
                      <TableCell className="text-[11px] font-mono">{l.dhan_order_id || "—"}</TableCell>
                      <TableCell className="text-xs text-muted-foreground">
                        {l.message}
                        {l.status === "SKIPPED_NEEDS_EDIS" && l.broker === "DHAN" && (
                          <Button
                            type="button"
                            size="sm"
                            variant="link"
                            className="h-auto p-0 ml-2 text-xs text-rose-600"
                            onClick={() => void handleOpenEdisForm(l.symbol)}
                          >
                            Approve TPIN/eDIS
                          </Button>
                        )}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
