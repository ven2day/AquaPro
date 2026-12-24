"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  closeForwardTestTrade,
  getForwardPlugins,
  getForwardTestStatus,
  promoteForwardStrategy,
  resetForwardTestLedger,
  runForwardTestNow,
  toggleForwardKillSwitch,
  updateForwardMasterLock,
  updateForwardTestConfig,
} from "@/lib/api";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { UniversePicker } from "@/components/UniversePicker";
import { CanonicalSignalBadge } from "@/components/signals/UnifiedSignalView";
import { STRATEGY_NAMES, type PerformanceAllResponse } from "@/components/simulation/StrategyPerformancePanel";
import {
  Activity,
  AlertCircle,
  FolderCode,
  Loader2,
  Lock,
  OctagonAlert,
  Play,
  RefreshCw,
  RotateCcw,
  Settings2,
  ShieldCheck,
  Unlock,
} from "lucide-react";
import { toast } from "sonner";
import { errorMessage } from "@/lib/utils";

interface ForwardTestConfig {
  enabled: boolean;
  universe: string;
  strategies: string[];
  hold_days: number;
  stop_loss_pct: number;
  target_pct: number;
  slippage_pct: number;
  max_open_trades: number;
  wallet_capital_inr?: number;
  isolated_wallets?: boolean;
  capital_per_trade: number;
  include_statutory_costs?: boolean;
  min_adv_cr?: number;
  mirror_to_paper_trades: boolean;
  strict_paper_only: boolean;
}

interface ForwardScorecardEntry {
  strategy: string;
  label: string;
  style?: "swing" | "intraday";
  is_custom?: boolean;
  wallet_start_inr?: number;
  wallet_value_inr?: number;
  zerodha_charges_inr?: number;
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
  normalized_return_pct?: number;
  alpha_vs_nifty_pct?: number | null;
  profit_factor: number;
  max_drawdown_pct: number;
  live_armed?: boolean;
  live_hard_cap_inr?: number | null;
  live_broker?: string | null;
  qualified_for_live?: boolean;
  qualification_progress_pct?: number;
  qualification_reason?: string;
}

interface LiveSafetyState {
  master_live_unlocked: boolean;
  sandbox_only: boolean;
  kill_switch_engaged: boolean;
  hard_global_cap_inr: number;
  armed_strategies: Record<string, { armed?: boolean; broker?: string; hard_cap_inr?: number }>;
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
  safety?: LiveSafetyState;
  benchmark?: {
    symbol: string;
    benchmark_return_pct: number | null;
    start_date: string | null;
    end_date: string | null;
    sleeve_capital_inr?: number;
  };
  overall: {
    total_trades: number;
    open_trades: number;
    closed_trades: number;
    win_rate: number;
    realized_pnl_inr: number;
    unrealized_pnl_inr: number;
    normalized_return_pct?: number;
    alpha_vs_nifty_pct?: number | null;
    qualified_strategies_count?: number;
    beating_nifty_count?: number;
    total_strategies_count?: number;
    max_drawdown_pct: number;
  };
  scorecard: Record<string, ForwardScorecardEntry>;
  race_series?: {
    dates: string[];
    series: Record<string, number[]>;
  };
  trades: ForwardTradeRow[];
}

interface CustomPluginsPayload {
  directory: string;
  plugins: Array<{ id: string; name: string; style: string; hold_days: number; file: string }>;
  errors: Array<{ file: string; error: string }>;
}

const RACE_PALETTE = [
  "#10b981",
  "#3b82f6",
  "#f59e0b",
  "#ec4899",
  "#8b5cf6",
  "#14b8a6",
  "#f97316",
  "#84cc16",
];

function StrategyRaceChart({
  dates,
  series,
  scorecard,
  walletCap,
}: {
  dates: string[];
  series: Record<string, number[]>;
  scorecard: Record<string, ForwardScorecardEntry>;
  walletCap: number;
}) {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);
  const seriesEntries = useMemo(() => {
    const keys = Object.keys(series);
    if (keys.length === 0 || dates.length === 0) return [];
    const sorted = keys
      .filter((k) => k !== "NIFTY_50")
      .sort((a, b) => {
        const av = series[a]?.[series[a].length - 1] ?? walletCap;
        const bv = series[b]?.[series[b].length - 1] ?? walletCap;
        return bv - av;
      })
      .slice(0, 7);
    if (series.NIFTY_50) sorted.unshift("NIFTY_50");
    return sorted;
  }, [dates.length, series, walletCap]);

  if (dates.length < 1 || seriesEntries.length === 0) {
    return (
      <div className="rounded-lg border border-dashed border-border p-4 text-xs text-muted-foreground text-center">
        Run a cycle to generate live Strategy vs NIFTY 50 ₹{walletCap.toLocaleString("en-IN")} race curves.
      </div>
    );
  }

  const allVals = seriesEntries.flatMap((k) => series[k] || [walletCap]);
  const minVal = Math.min(...allVals, walletCap * 0.98);
  const maxVal = Math.max(...allVals, walletCap * 1.02);
  const span = Math.max(100, maxVal - minVal);
  const W = 720;
  const H = 190;
  const PAD = 18;
  const xFor = (i: number) =>
    dates.length <= 1 ? W / 2 : PAD + (i / (dates.length - 1)) * (W - PAD * 2);
  const yFor = (v: number) => H - PAD - ((v - minVal) / span) * (H - PAD * 2);

  const activeIdx = hoverIdx !== null ? Math.min(dates.length - 1, Math.max(0, hoverIdx)) : dates.length - 1;

  return (
    <div className="rounded-lg border border-border bg-muted/15 p-3 space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <span className="font-semibold">
          Strategy Race Chart (Starting ₹{walletCap.toLocaleString("en-IN")} Each vs NIFTY 50)
        </span>
        <span className="text-[11px] font-mono text-muted-foreground">
          {dates[activeIdx]}
        </span>
      </div>

      <div className="overflow-x-auto">
        <svg
          viewBox={`0 0 ${W} ${H}`}
          className="w-full min-w-[520px] h-44 select-none"
          onMouseLeave={() => setHoverIdx(null)}
          onMouseMove={(e) => {
            const rect = e.currentTarget.getBoundingClientRect();
            const frac = Math.min(1, Math.max(0, (e.clientX - rect.left) / Math.max(1, rect.width)));
            setHoverIdx(Math.round(frac * (dates.length - 1)));
          }}
        >
          {/* Baseline ₹25,000 guide */}
          <line
            x1={PAD}
            x2={W - PAD}
            y1={yFor(walletCap)}
            y2={yFor(walletCap)}
            stroke="currentColor"
            strokeOpacity={0.2}
            strokeDasharray="4 4"
          />
          {seriesEntries.map((k, idx) => {
            const pts = series[k] || [];
            const isNifty = k === "NIFTY_50";
            const color = isNifty ? "#94a3b8" : RACE_PALETTE[idx % RACE_PALETTE.length];
            const path = pts
              .map((v, i) => `${i === 0 ? "M" : "L"} ${xFor(i).toFixed(1)} ${yFor(v).toFixed(1)}`)
              .join(" ");
            return (
              <g key={k}>
                <path
                  d={path}
                  fill="none"
                  stroke={color}
                  strokeWidth={isNifty ? 2 : 2.2}
                  strokeDasharray={isNifty ? "6 4" : undefined}
                />
                {pts[activeIdx] != null && (
                  <circle cx={xFor(activeIdx)} cy={yFor(pts[activeIdx])} r={3.5} fill={color} />
                )}
              </g>
            );
          })}
        </svg>
      </div>

      <div className="flex flex-wrap gap-2 text-[11px]">
        {seriesEntries.map((k, idx) => {
          const isNifty = k === "NIFTY_50";
          const color = isNifty ? "#94a3b8" : RACE_PALETTE[idx % RACE_PALETTE.length];
          const val = series[k]?.[activeIdx] ?? walletCap;
          const pct = (((val - walletCap) / Math.max(1, walletCap)) * 100).toFixed(2);
          const name = isNifty ? "NIFTY 50 Benchmark" : scorecard[k]?.label || STRATEGY_NAMES[k] || k;
          return (
            <span key={k} className="inline-flex items-center gap-1.5 rounded border bg-background/80 px-2 py-0.5">
              <span className="h-2 w-2 rounded-full" style={{ backgroundColor: color }} />
              <span className="font-medium">{name}:</span>
              <span className="font-mono">
                ₹{val.toLocaleString("en-IN", { maximumFractionDigits: 0 })} ({Number(pct) >= 0 ? "+" : ""}{pct}%)
              </span>
            </span>
          );
        })}
      </div>
    </div>
  );
}

interface ForwardTestingPanelProps {
  backtestResults?: PerformanceAllResponse | null;
  fallbackUniverse?: string;
}

export function ForwardTestingPanel({
  fallbackUniverse = "nifty100_plus_csv",
}: ForwardTestingPanelProps) {
  const [forwardData, setForwardData] = useState<ForwardTestStatusResponse | null>(null);
  const [ftDraft, setFtDraft] = useState<ForwardTestConfig | null>(null);
  const [plugins, setPlugins] = useState<CustomPluginsPayload | null>(null);
  const [ftLoading, setFtLoading] = useState(true);
  const [ftError, setFtError] = useState<string | null>(null);
  const [ftRunning, setFtRunning] = useState(false);
  const [ftSaving, setFtSaving] = useState(false);
  const [showRules, setShowRules] = useState(false);
  const [live5s, setLive5s] = useState(true);
  const [styleFilter, setStyleFilter] = useState<"all" | "swing" | "ml" | "intraday" | "custom">("all");
  const [sortKey, setSortKey] = useState<"qualified" | "ret" | "wr" | "alpha" | "dd" | "charges">("qualified");
  const [sortDesc, setSortDesc] = useState(true);
  const [hardCapInput, setHardCapInput] = useState("10000");
  const seqRef = useRef(0);

  const loadPlugins = useCallback(async (force = false) => {
    try {
      const plg = (await getForwardPlugins(force)) as CustomPluginsPayload;
      setPlugins(plg);
      return plg;
    } catch {
      return null;
    }
  }, []);

  const loadForwardStatus = useCallback(async (silent = false) => {
    const seq = ++seqRef.current;
    if (!silent) {
      setFtLoading(true);
      setFtError(null);
    }
    try {
      const res = (await getForwardTestStatus(100)) as ForwardTestStatusResponse;
      if (seq !== seqRef.current) return;
      setForwardData(res);
      setFtDraft((prev) => prev ?? res.config);
      setFtError(null);
    } catch (e) {
      if (seq !== seqRef.current) return;
      if (!silent) {
        setFtError(errorMessage(e, "Failed to load 18+ Strategy Race status"));
      }
    } finally {
      if (!silent && seq === seqRef.current) {
        setFtLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    void loadForwardStatus(false);
    void loadPlugins(false);
  }, [loadForwardStatus, loadPlugins]);

  useEffect(() => {
    const onRefreshed = () => void loadForwardStatus(true);
    window.addEventListener("aquapro:data-refreshed", onRefreshed);
    return () => window.removeEventListener("aquapro:data-refreshed", onRefreshed);
  }, [loadForwardStatus]);

  useEffect(() => {
    if (!live5s) return;
    const id = window.setInterval(() => {
      if (document.visibilityState === "visible") {
        void loadForwardStatus(true);
      }
    }, 5000);
    return () => window.clearInterval(id);
  }, [live5s, loadForwardStatus]);

  const handleToggleAutoForward = async () => {
    if (!ftDraft) return;
    const nextEnabled = !ftDraft.enabled;
    const targetUniverse = ftDraft.universe || fallbackUniverse || "nifty100_plus_csv";
    setFtSaving(true);
    try {
      const res = (await updateForwardTestConfig({
        ...ftDraft,
        universe: targetUniverse,
        enabled: nextEnabled,
      })) as { config: ForwardTestConfig };
      setFtDraft(res.config);
      await loadForwardStatus(true);
      toast.success(nextEnabled ? "18+ Strategy Auto-Loop ON" : "Auto-Loop paused");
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
      await loadForwardStatus(true);
      setShowRules(false);
      toast.success("Race rules saved");
    } catch (e) {
      toast.error(errorMessage(e, "Failed to save forward config"));
    } finally {
      setFtSaving(false);
    }
  };

  const handleRunForwardCycle = async () => {
    setFtRunning(true);
    try {
      const activeUni = ftDraft?.universe || fallbackUniverse || "nifty100_plus_csv";
      const res = (await runForwardTestNow(activeUni, false)) as {
        opened_count: number;
        closed_count: number;
        signals_detected: number;
      };
      await loadForwardStatus(true);
      toast.success(
        `Race cycle: ${res.opened_count} opened, ${res.closed_count} closed (${res.signals_detected} signals scanned)`,
      );
    } catch (e) {
      toast.error(errorMessage(e, "Failed to run forward test cycle"));
    } finally {
      setFtRunning(false);
    }
  };

  const handleKillToggle = async () => {
    const nextEngaged = !forwardData?.safety?.kill_switch_engaged;
    try {
      await toggleForwardKillSwitch(nextEngaged);
      await loadForwardStatus(true);
      toast.success(
        nextEngaged
          ? "KILL SWITCH ENGAGED: Live Master Lock & Auto-Sell paused"
          : "Kill switch cleared (Master Lock 3 remains safely locked)",
      );
    } catch (e) {
      toast.error(errorMessage(e, "Failed to toggle kill switch"));
    }
  };

  const handleReloadPlugins = async () => {
    try {
      const plg = (await getForwardPlugins(true)) as CustomPluginsPayload;
      setPlugins(plg);
      await loadForwardStatus(true);
      toast.success(`Loaded ${plg.plugins.length} custom strategy file(s) from my_strategies/`);
    } catch (e) {
      toast.error(errorMessage(e, "Failed to reload my_strategies plugins"));
    }
  };

  const handlePromoteStrategy = async (strategy: string, armed: boolean) => {
    try {
      await promoteForwardStrategy({
        strategy,
        armed,
        broker: "DHAN",
        hard_cap_inr: Math.max(1000, Number(hardCapInput) || 10000),
        sandbox_only: true,
      });
      await loadForwardStatus(true);
      toast.success(armed ? `Lock 2 Armed: ${strategy}` : `Disarmed: ${strategy}`);
    } catch (e) {
      toast.error(errorMessage(e, "Unable to arm strategy"));
    }
  };

  const handleMasterLock = async (updates: { master_live_unlocked?: boolean; sandbox_only?: boolean }) => {
    if (updates.sandbox_only === false) {
      if (!window.confirm("Switch from SANDBOX to LIVE REAL order execution mode?")) return;
    }
    if (updates.master_live_unlocked === true) {
      if (!window.confirm("Unlock Master Lock 3? Armed strategies may send real orders when AQUAPRO_LIVE_ENABLED=true.")) return;
    }
    try {
      await updateForwardMasterLock(updates);
      await loadForwardStatus(true);
      toast.success("Updated Lock 3 Live Master Safety controls");
    } catch (e) {
      toast.error(errorMessage(e, "Failed to update Lock 3 controls"));
    }
  };

  const handleCloseForwardTrade = async (id: number, ticker: string) => {
    if (!window.confirm(`Close virtual position ${ticker}?`)) return;
    try {
      await closeForwardTestTrade(id);
      await loadForwardStatus(true);
      toast.success(`Closed virtual position ${ticker}`);
    } catch (e) {
      toast.error(errorMessage(e, "Failed to close trade"));
    }
  };

  const handleResetForward = async () => {
    if (!window.confirm("Clear all virtual trades in the Auto-Paper ledger?")) return;
    try {
      await resetForwardTestLedger();
      await loadForwardStatus(true);
      toast.success("Auto-Paper ledger cleared");
    } catch (e) {
      toast.error(errorMessage(e, "Failed to reset ledger"));
    }
  };

  const toggleStrategyInDraft = (key: string) => {
    if (!ftDraft) return;
    const exists = ftDraft.strategies.includes(key);
    const next = exists ? ftDraft.strategies.filter((s) => s !== key) : [...ftDraft.strategies, key];
    if (next.length === 0) return;
    setFtDraft({ ...ftDraft, strategies: next });
  };

  const handleSort = (key: typeof sortKey) => {
    if (sortKey === key) setSortDesc((d) => !d);
    else {
      setSortKey(key);
      setSortDesc(key !== "dd");
    }
  };

  const sortedScorecard = useMemo(() => {
    const entries = Object.values(forwardData?.scorecard || {});
    const cmpNum = (a: number | null | undefined, b: number | null | undefined) => {
      const av = a != null && Number.isFinite(a) ? a : null;
      const bv = b != null && Number.isFinite(b) ? b : null;
      if (av === null && bv === null) return 0;
      if (av === null) return 1;
      if (bv === null) return -1;
      return sortDesc ? bv - av : av - bv;
    };
    return entries
      .filter((it) => {
        const isMl = it.strategy === "lgbm_v2" || it.strategy === "zigzag_swing";
        if (styleFilter === "ml") return isMl;
        if (styleFilter === "swing") return it.style !== "intraday" && !it.is_custom && !isMl;
        if (styleFilter === "intraday") return it.style === "intraday";
        if (styleFilter === "custom") return Boolean(it.is_custom);
        return true;
      })
      .sort((a, b) => {
        if (sortKey === "qualified") {
          const qa = a.qualified_for_live ? 1 : 0;
          const qb = b.qualified_for_live ? 1 : 0;
          if (qa !== qb) return qb - qa;
          return (b.normalized_return_pct ?? 0) - (a.normalized_return_pct ?? 0);
        }
        if (sortKey === "ret") return cmpNum(a.normalized_return_pct, b.normalized_return_pct);
        if (sortKey === "wr") return cmpNum(a.closed_trades ? a.win_rate : null, b.closed_trades ? b.win_rate : null);
        if (sortKey === "alpha") return cmpNum(a.alpha_vs_nifty_pct, b.alpha_vs_nifty_pct);
        if (sortKey === "dd") return cmpNum(a.closed_trades ? a.max_drawdown_pct : null, b.closed_trades ? b.max_drawdown_pct : null);
        return cmpNum(a.zerodha_charges_inr ?? 0, b.zerodha_charges_inr ?? 0);
      });
  }, [forwardData?.scorecard, styleFilter, sortKey, sortDesc]);

  const safety = forwardData?.safety;
  const isSandboxOnly = safety?.sandbox_only ?? true;
  const walletCap = Number(ftDraft?.wallet_capital_inr || forwardData?.benchmark?.sleeve_capital_inr || 25000);

  return (
    <Card className="border-emerald-500/30">
      <CardHeader className="pb-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <CardTitle className="text-base sm:text-lg flex items-center gap-2 flex-wrap">
              <ShieldCheck className="h-5 w-5 text-emerald-500" />
              20+ Strategy Cash-Equity Race &amp; 3-Lock Gate
              <Badge variant="outline" className="text-[11px] border-emerald-500/40 text-emerald-600 dark:text-emerald-400">
                ₹{walletCap.toLocaleString("en-IN")} Wallet Each
              </Badge>
              {safety?.kill_switch_engaged && (
                <Badge variant="destructive" className="text-[11px]">
                  KILL SWITCH ENGAGED
                </Badge>
              )}
            </CardTitle>
            <p className="text-xs text-muted-foreground mt-1">
              14 Swing + 2 AI/ML (LightGBM v2 OOS &amp; ZigZag Swing AI) + 4 Intraday + drop-in <code>my_strategies/</code> racing vs NIFTY 50 automatically.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <Button
              type="button"
              size="sm"
              variant={live5s ? "default" : "outline"}
              onClick={() => setLive5s((v) => !v)}
              className="gap-1 text-xs"
            >
              <Activity className={`h-3.5 w-3.5 ${live5s ? "animate-pulse" : ""}`} />
              {live5s ? "Live 5s: ON" : "Live 5s"}
            </Button>
            <Button
              type="button"
              size="sm"
              variant={safety?.kill_switch_engaged ? "default" : "destructive"}
              onClick={() => void handleKillToggle()}
              className="gap-1 text-xs"
            >
              <OctagonAlert className="h-3.5 w-3.5" />
              {safety?.kill_switch_engaged ? "Reset Kill Switch" : "Kill Switch"}
            </Button>
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={() => setShowRules((v) => !v)}
              className="gap-1 text-xs"
            >
              <Settings2 className="h-3.5 w-3.5" />
              {showRules ? "Hide Rules" : "Rules"}
            </Button>
            {ftDraft && (
              <Button
                type="button"
                size="sm"
                variant={ftDraft.enabled ? "default" : "outline"}
                onClick={() => void handleToggleAutoForward()}
                disabled={ftSaving}
                className={ftDraft.enabled ? "bg-emerald-600 hover:bg-emerald-700 text-white" : ""}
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
              Run Race Now
            </Button>
          </div>
        </div>
      </CardHeader>

      <CardContent className="space-y-4">
        {ftLoading && !forwardData && (
          <div className="rounded-lg border border-border p-6 text-center text-xs text-muted-foreground flex items-center justify-center gap-2">
            <Loader2 className="h-4 w-4 animate-spin" />
            Loading 18+ Strategy Race status...
          </div>
        )}

        {ftError && !forwardData && (
          <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 p-4 text-xs flex flex-wrap items-center justify-between gap-2 text-rose-700 dark:text-rose-300">
            <span className="flex items-center gap-2">
              <AlertCircle className="h-4 w-4 shrink-0" />
              {ftError}
            </span>
            <Button type="button" size="sm" variant="outline" className="h-7 text-xs" onClick={() => void loadForwardStatus(false)}>
              Retry
            </Button>
          </div>
        )}

        {ftError && forwardData && (
          <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs flex flex-wrap items-center justify-between gap-2 text-amber-700 dark:text-amber-300">
            <span>Showing stale snapshot — {ftError}</span>
            <Button type="button" size="sm" variant="outline" className="h-6 px-2 text-[11px]" onClick={() => void loadForwardStatus(false)}>
              Retry
            </Button>
          </div>
        )}

        {showRules && ftDraft && (
          <div className="rounded-lg border border-border bg-muted/20 p-3 space-y-3">
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-6 gap-2.5 items-end">
              <div className="sm:col-span-2 lg:col-span-2">
                <label className="text-[11px] text-muted-foreground block mb-1">Universe</label>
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
                  max={15}
                  value={ftDraft.hold_days}
                  onChange={(e) => setFtDraft({ ...ftDraft, hold_days: Math.max(1, Number(e.target.value) || 3) })}
                  className="h-8 text-xs"
                />
              </div>
              <div>
                <label className="text-[11px] text-muted-foreground block mb-1">SL % / Target %</label>
                <div className="flex gap-1">
                  <Input
                    type="number"
                    step="0.5"
                    min={0.5}
                    value={ftDraft.stop_loss_pct}
                    onChange={(e) => setFtDraft({ ...ftDraft, stop_loss_pct: Math.max(0.5, Number(e.target.value) || 3) })}
                    className="h-8 text-xs"
                  />
                  <Input
                    type="number"
                    step="0.5"
                    min={0.5}
                    value={ftDraft.target_pct}
                    onChange={(e) => setFtDraft({ ...ftDraft, target_pct: Math.max(0.5, Number(e.target.value) || 5) })}
                    className="h-8 text-xs"
                  />
                </div>
              </div>
              <div>
                <label className="text-[11px] text-muted-foreground block mb-1">Wallet ₹ / Per Trade ₹</label>
                <div className="flex gap-1">
                  <Input
                    type="number"
                    step={5000}
                    min={5000}
                    value={ftDraft.wallet_capital_inr ?? 25000}
                    onChange={(e) => setFtDraft({ ...ftDraft, wallet_capital_inr: Math.max(5000, Number(e.target.value) || 25000) })}
                    className="h-8 text-xs"
                  />
                  <Input
                    type="number"
                    step={2500}
                    min={1000}
                    value={ftDraft.capital_per_trade}
                    onChange={(e) => setFtDraft({ ...ftDraft, capital_per_trade: Math.max(1000, Number(e.target.value) || 12500) })}
                    className="h-8 text-xs"
                  />
                </div>
              </div>
              <div>
                <label className="text-[11px] text-muted-foreground block mb-1">Max Open / Min ADV Cr</label>
                <div className="flex gap-1">
                  <Input
                    type="number"
                    min={1}
                    max={25}
                    value={ftDraft.max_open_trades}
                    onChange={(e) => setFtDraft({ ...ftDraft, max_open_trades: Math.max(1, Number(e.target.value) || 2) })}
                    className="h-8 text-xs"
                  />
                  <Input
                    type="number"
                    step="0.5"
                    min={0}
                    value={ftDraft.min_adv_cr ?? 0}
                    onChange={(e) => setFtDraft({ ...ftDraft, min_adv_cr: Math.max(0, Number(e.target.value) || 0) })}
                    className="h-8 text-xs"
                  />
                </div>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-3 text-xs pt-1 border-t border-border/50">
              <label className="inline-flex items-center gap-1.5 cursor-pointer">
                <input
                  type="checkbox"
                  checked={Boolean(ftDraft.include_statutory_costs)}
                  onChange={(e) => setFtDraft({ ...ftDraft, include_statutory_costs: e.target.checked })}
                />
                <span>Deduct Exact Zerodha Charges (STT, NSE Exch, SEBI, Stamp, ₹21.83 DP, 18% GST &amp; Slippage)</span>
              </label>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
              <div className="flex flex-wrap items-center gap-1">
                <span className="text-[11px] text-muted-foreground mr-1">Enabled Strategies:</span>
                {Object.values(forwardData?.scorecard || {}).map((sc) => {
                  const active = ftDraft.strategies.includes(sc.strategy);
                  return (
                    <Button
                      key={sc.strategy}
                      type="button"
                      size="sm"
                      variant={active ? "default" : "outline"}
                      className="h-6 px-2 text-[10px]"
                      onClick={() => toggleStrategyInDraft(sc.strategy)}
                    >
                      {sc.label}
                    </Button>
                  );
                })}
              </div>
              <div className="flex items-center gap-1.5">
                <Button type="button" size="sm" onClick={() => void handleSaveForwardConfig()} disabled={ftSaving} className="h-7 text-xs">
                  Save Rules
                </Button>
                <Button type="button" size="sm" variant="ghost" className="h-7 text-xs text-muted-foreground gap-1" onClick={() => void handleResetForward()}>
                  <RotateCcw className="h-3 w-3" />
                  Clear Ledger
                </Button>
              </div>
            </div>
          </div>
        )}

        {forwardData && (
          <>
            {/* KPI Summary + 3-Lock Safety Strip */}
            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-2.5 text-xs">
              <div className="rounded-md border border-border p-3">
                <p className="text-muted-foreground">Strategies Racing</p>
                <p className="text-lg font-bold tabular-nums mt-0.5">
                  {forwardData.overall.total_strategies_count ?? Object.keys(forwardData.scorecard).length}
                </p>
                <p className="text-[11px] text-muted-foreground">
                  {forwardData.overall.beating_nifty_count ?? 0} beating NIFTY
                </p>
              </div>
              <div className="rounded-md border border-border p-3">
                <p className="text-muted-foreground">Open / Closed</p>
                <p className="text-lg font-bold tabular-nums mt-0.5">
                  {forwardData.overall.open_trades} / {forwardData.overall.closed_trades}
                </p>
                <p className="text-[11px] text-muted-foreground">
                  Win Rate {forwardData.overall.closed_trades > 0 ? `${forwardData.overall.win_rate}%` : "—"}
                </p>
              </div>
              <div className="rounded-md border border-border p-3">
                <p className="text-muted-foreground">Realized P&amp;L (Net)</p>
                <p className={`text-lg font-bold tabular-nums mt-0.5 ${forwardData.overall.realized_pnl_inr >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
                  {forwardData.overall.realized_pnl_inr >= 0 ? "+" : ""}₹{forwardData.overall.realized_pnl_inr.toLocaleString("en-IN")}
                </p>
              </div>
              <div className="rounded-md border border-border p-3">
                <p className="text-muted-foreground">Race vs {forwardData.benchmark?.symbol || "NIFTY 50"}</p>
                <p className="text-sm font-bold tabular-nums mt-1">
                  {forwardData.overall.normalized_return_pct != null ? (
                    <span className={forwardData.overall.normalized_return_pct >= 0 ? "text-emerald-500" : "text-rose-500"}>
                      {forwardData.overall.normalized_return_pct >= 0 ? "+" : ""}{forwardData.overall.normalized_return_pct}%
                    </span>
                  ) : "—"}
                  <span className="text-muted-foreground font-normal text-xs ml-1.5">
                    vs {forwardData.benchmark?.benchmark_return_pct != null
                      ? `${forwardData.benchmark.benchmark_return_pct >= 0 ? "+" : ""}${forwardData.benchmark.benchmark_return_pct}%`
                      : "N/A"}
                  </span>
                </p>
              </div>
              <div className="rounded-md border border-border p-3">
                <p className="text-muted-foreground">Live Gate (30+ &amp; α&gt;0)</p>
                <p className="text-lg font-bold tabular-nums mt-0.5">
                  {forwardData.overall.qualified_strategies_count ?? 0} Qualified
                </p>
              </div>
            </div>

            {/* 3-Lock Live Execution Safety Strip + Custom my_strategies/ Drop-in Box */}
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-3 text-xs">
              <div className="rounded-lg border border-border bg-muted/15 p-3 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-semibold flex items-center gap-1.5">
                    {safety?.master_live_unlocked && !isSandboxOnly ? (
                      <Unlock className="h-3.5 w-3.5 text-rose-500" />
                    ) : (
                      <Lock className="h-3.5 w-3.5 text-emerald-500" />
                    )}
                    3-Lock Safety Guard (Hard Cap ₹{(safety?.hard_global_cap_inr || 25000).toLocaleString("en-IN")})
                  </span>
                  <div className="flex flex-wrap items-center gap-1.5">
                    <Button
                      type="button"
                      size="sm"
                      variant={isSandboxOnly ? "outline" : "destructive"}
                      className="h-6 px-2 text-[10px]"
                      onClick={() => void handleMasterLock({ sandbox_only: !isSandboxOnly })}
                    >
                      {isSandboxOnly ? "Mode: SANDBOX" : "Mode: LIVE REAL"}
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant={safety?.master_live_unlocked ? "destructive" : "outline"}
                      className="h-6 px-2 text-[10px]"
                      onClick={() => void handleMasterLock({ master_live_unlocked: !safety?.master_live_unlocked })}
                    >
                      Lock 3: {safety?.master_live_unlocked ? "UNLOCKED" : "LOCKED"}
                    </Button>
                  </div>
                </div>
                <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground">
                  <span>1. Paper Gate (30+ &amp; beats NIFTY)</span>
                  <span>→ 2. Per-Strategy Arm (Cap ₹
                    <input
                      type="number"
                      min={1000}
                      step={1000}
                      value={hardCapInput}
                      onChange={(e) => setHardCapInput(e.target.value)}
                      className="w-16 mx-1 rounded border bg-background px-1 text-foreground font-mono"
                    />)
                  </span>
                  <span>→ 3. Master Unlock</span>
                </div>
              </div>

              <div className="rounded-lg border border-border bg-muted/15 p-3 space-y-1.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-semibold flex items-center gap-1.5">
                    <FolderCode className="h-3.5 w-3.5 text-primary" />
                    Drop-In Folder: <code>my_strategies/</code> ({plugins?.plugins.length ?? 0} loaded)
                  </span>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    className="h-6 px-2 text-[10px] gap-1"
                    onClick={() => void handleReloadPlugins()}
                  >
                    <RefreshCw className="h-3 w-3" />
                    Reload Plugins
                  </Button>
                </div>
                <p className="text-[11px] text-muted-foreground">
                  Add any <code>.py</code> file defining <code>STRATEGY_META</code> + <code>generate_signal(ticker, hist)</code> to join the ₹{walletCap.toLocaleString("en-IN")} race automatically.
                  {plugins?.errors.length ? (
                    <span className="text-rose-500 ml-1">({plugins.errors.length} load error)</span>
                  ) : null}
                </p>
              </div>
            </div>

            {/* Interactive Strategy Race Chart */}
            {forwardData.race_series && (
              <StrategyRaceChart
                dates={forwardData.race_series.dates}
                series={forwardData.race_series.series}
                scorecard={forwardData.scorecard}
                walletCap={walletCap}
              />
            )}

            {/* 18+ Strategy Leaderboard Table */}
            <div>
              <div className="flex items-center justify-between mb-2 flex-wrap gap-2">
                <div className="flex items-center gap-1.5">
                  <p className="text-xs font-semibold mr-2">Strategy Leaderboard</p>
                  {(
                    [
                      ["all", "All"],
                      ["ml", "AI / ML (2)"],
                      ["swing", "Swing (14)"],
                      ["intraday", "Intraday (4)"],
                      ["custom", "Custom"],
                    ] as const
                  ).map(([val, lbl]) => (
                    <Button
                      key={val}
                      type="button"
                      size="sm"
                      variant={styleFilter === val ? "default" : "outline"}
                      className="h-6 px-2 text-[11px]"
                      onClick={() => setStyleFilter(val)}
                    >
                      {lbl}
                    </Button>
                  ))}
                </div>
                {forwardData.runtime?.last_run_at_ist && (
                  <span className="text-[11px] text-muted-foreground">
                    Last run: {forwardData.runtime.last_run_at_ist}
                  </span>
                )}
              </div>

              <div className="rounded-lg border border-border overflow-x-auto">
                <Table className="min-w-[780px]">
                  <TableHeader className="sticky top-0 z-10 bg-card">
                    <TableRow className="bg-muted/30">
                      <TableHead className="text-xs">Strategy</TableHead>
                      <TableHead className="text-xs">Style</TableHead>
                      <TableHead className="text-xs text-right cursor-pointer select-none hover:text-foreground" onClick={() => handleSort("ret")}>
                        Wallet {sortKey === "ret" ? (sortDesc ? "↓" : "↑") : "↕"}
                      </TableHead>
                      <TableHead className="text-xs text-right cursor-pointer select-none hover:text-foreground" onClick={() => handleSort("wr")}>
                        Win% {sortKey === "wr" ? (sortDesc ? "↓" : "↑") : "↕"}
                      </TableHead>
                      <TableHead className="text-xs text-right cursor-pointer select-none hover:text-foreground" onClick={() => handleSort("alpha")}>
                        α vs NIFTY {sortKey === "alpha" ? (sortDesc ? "↓" : "↑") : "↕"}
                      </TableHead>
                      <TableHead className="text-xs text-right cursor-pointer select-none hover:text-foreground" onClick={() => handleSort("dd")}>
                        Max DD {sortKey === "dd" ? (sortDesc ? "↓" : "↑") : "↕"}
                      </TableHead>
                      <TableHead className="text-xs text-right cursor-pointer select-none hover:text-foreground" onClick={() => handleSort("charges")}>
                        Charges {sortKey === "charges" ? (sortDesc ? "↓" : "↑") : "↕"}
                      </TableHead>
                      <TableHead className="text-xs text-right">Open/Cls</TableHead>
                      <TableHead className="text-xs text-right cursor-pointer select-none hover:text-foreground" onClick={() => handleSort("qualified")}>
                        Live Gate &amp; Lock 2 {sortKey === "qualified" ? "↓" : ""}
                      </TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {sortedScorecard.map((fwd) => {
                      const alpha = fwd.alpha_vs_nifty_pct;
                      const walletVal = fwd.wallet_value_inr ?? walletCap + fwd.net_pnl_inr;
                      const ret = fwd.normalized_return_pct ?? 0;
                      return (
                        <TableRow key={fwd.strategy}>
                          <TableCell className="font-medium text-xs">{fwd.label}</TableCell>
                          <TableCell className="text-xs">
                            <Badge variant="outline" className="text-[10px]">
                              {fwd.is_custom ? "CUSTOM" : fwd.style === "intraday" ? "INTRADAY" : "SWING"}
                            </Badge>
                          </TableCell>
                          <TableCell className={`text-right text-xs tabular-nums font-medium ${ret >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
                            ₹{walletVal.toLocaleString("en-IN", { maximumFractionDigits: 0 })} ({ret >= 0 ? "+" : ""}{ret}%)
                          </TableCell>
                          <TableCell className={`text-right text-xs tabular-nums ${fwd.closed_trades && fwd.win_rate >= 55 ? "text-emerald-500" : ""}`}>
                            {fwd.closed_trades ? `${fwd.win_rate}%` : "—"}
                          </TableCell>
                          <TableCell className={`text-right text-xs tabular-nums ${alpha != null ? (alpha >= 0 ? "text-emerald-500" : "text-rose-500") : "text-muted-foreground"}`}>
                            {alpha != null ? `${alpha >= 0 ? "+" : ""}${alpha}%` : "—"}
                          </TableCell>
                          <TableCell className="text-right text-xs tabular-nums">
                            {fwd.closed_trades ? `${fwd.max_drawdown_pct}%` : "—"}
                          </TableCell>
                          <TableCell className="text-right text-xs tabular-nums text-muted-foreground">
                            ₹{(fwd.zerodha_charges_inr || 0).toLocaleString("en-IN", { maximumFractionDigits: 0 })}
                          </TableCell>
                          <TableCell className="text-right text-xs tabular-nums">
                            {fwd.open_trades}/{fwd.closed_trades}
                          </TableCell>
                          <TableCell className="text-right text-xs">
                            <div className="inline-flex items-center gap-1 justify-end">
                              <Badge
                                variant="outline"
                                title={fwd.qualification_reason || "Needs 30+ closed trades & beat NIFTY"}
                                className={
                                  fwd.qualified_for_live
                                    ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 text-[10px]"
                                    : "text-[10px] text-muted-foreground"
                                }
                              >
                                {fwd.qualified_for_live ? "ELIGIBLE" : `${fwd.closed_trades}/30`}
                              </Badge>
                              {fwd.qualified_for_live && (
                                <Button
                                  type="button"
                                  size="sm"
                                  variant={fwd.live_armed ? "destructive" : "outline"}
                                  className="h-5 px-1.5 text-[10px]"
                                  onClick={() => void handlePromoteStrategy(fwd.strategy, !fwd.live_armed)}
                                >
                                  {fwd.live_armed ? "Disarm" : "Arm"}
                                </Button>
                              )}
                            </div>
                          </TableCell>
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </Table>
              </div>
            </div>

            {forwardData.trades.length > 0 && (
              <div>
                <p className="text-xs font-semibold mb-1.5">Trade Ledger ({forwardData.trades.length})</p>
                <div className="max-h-[300px] overflow-auto rounded-lg border border-border">
                  <Table className="min-w-[780px]">
                    <TableHeader className="sticky top-0 z-10 bg-card">
                      <TableRow className="bg-muted/30">
                        <TableHead className="text-xs">Stock</TableHead>
                        <TableHead className="text-xs">Signal</TableHead>
                        <TableHead className="text-xs">Strategy</TableHead>
                        <TableHead className="text-xs">Date</TableHead>
                        <TableHead className="text-xs text-right">Entry</TableHead>
                        <TableHead className="text-xs text-right">Mark/Exit</TableHead>
                        <TableHead className="text-xs text-right">Held</TableHead>
                        <TableHead className="text-xs text-right">Net P&amp;L</TableHead>
                        <TableHead className="text-xs">Status</TableHead>
                        <TableHead className="text-xs w-16" />
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {forwardData.trades.map((tr) => (
                        <TableRow key={tr.id}>
                          <TableCell className="text-xs font-semibold">{tr.ticker}</TableCell>
                          <TableCell>
                            <CanonicalSignalBadge direction={tr.direction === "LONG" ? "BUY" : "SELL"} size="xs" />
                          </TableCell>
                          <TableCell className="text-xs">{forwardData.scorecard[tr.strategy]?.label || STRATEGY_NAMES[tr.strategy] || tr.strategy}</TableCell>
                          <TableCell className="text-xs text-muted-foreground">{tr.signal_date}</TableCell>
                          <TableCell className="text-xs text-right tabular-nums">₹{tr.entry_price}</TableCell>
                          <TableCell className="text-xs text-right tabular-nums">
                            ₹{tr.exit_price ?? tr.current_price ?? tr.entry_price}
                          </TableCell>
                          <TableCell className="text-xs text-right tabular-nums">
                            {tr.trading_days_held}/{tr.hold_days_target}d
                          </TableCell>
                          <TableCell className={`text-xs text-right tabular-nums font-medium ${tr.net_pnl_pct >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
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
                </div>
              </div>
            )}
          </>
        )}
      </CardContent>
    </Card>
  );
}
