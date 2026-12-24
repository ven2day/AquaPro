"use client";

import { useEffect, useMemo, useState } from "react";
import dynamic from "next/dynamic";
import { getQuantAiVerdict, getSymbolDecision } from "@/lib/api";
import {
  DecisionVerdictBadge,
  type DecisionItem,
} from "@/components/decision/DecisionVerdictBadge";
import {
  ZigZagSwingChart,
  type HorizonStats,
} from "@/components/universes/SwingHistoryDialog";
import {
  SignalHistoryChart,
  type SignalLedgerRow,
} from "@/components/charts/SignalHistoryChart";
import { PositionSizeCalculator } from "@/components/PositionSizeCalculator";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { toast } from "sonner";
import { errorMessage } from "@/lib/utils";
import {
  Activity,
  ArrowDownUp,
  Bot,
  Calculator,
  CandlestickChart,
  CheckCircle2,
  Loader2,
  Radar,
  ShieldCheck,
  Sparkles,
  Target,
  TrendingDown,
  TrendingUp,
  Trophy,
  XCircle,
} from "lucide-react";

const InteractiveStockChart = dynamic(
  () => import("@/components/charts/InteractiveStockChart").then((m) => m.InteractiveStockChart),
  { ssr: false, loading: () => <div className="h-[420px] animate-pulse rounded-lg bg-muted" /> },
);

export type WindowKey = "1y" | "2y" | "3y" | "5y";

export type UnifiedModelRow = {
  id: string;
  name: string;
  kind: string;
  today_signal: "BUY" | "SELL" | "WAIT";
  confidence_pct?: number | null;
  detail: string;
  ref_window: string;
  win_rate_pct?: number | null;
  wins: number;
  signals: number;
  avg_return_pct?: number | null;
  model_weight: number;
  windows: Record<
    string,
    {
      available: boolean;
      win_rate_pct?: number | null;
      wins: number;
      signals: number;
      avg_return_pct?: number | null;
      profit_factor?: number | null;
      coverage_note?: string | null;
    }
  >;
};

export type UnifiedQuantPayload = {
  symbol: string;
  ticker: string;
  price: number;
  as_of_date?: string;
  sector?: string;
  regime?: string;
  horizon_days: 5 | 10 | 20;
  mode: "trades" | "all_bars";
  ensemble: {
    action: "BUY" | "SELL" | "WAIT";
    confidence_pct: number;
    buy_votes: number;
    sell_votes: number;
    wait_votes: number;
    bull_families?: number;
    bear_families?: number;
    has_conflict?: boolean;
    bull_weight: number;
    bear_weight: number;
    net_score: number;
    agreement_label: string;
    headline: string;
    best_historical_model?: {
      id?: string;
      name?: string;
      win_rate_pct?: number | null;
      wins?: number;
      signals?: number;
      avg_return_pct?: number | null;
    } | null;
    tech_score?: number | null;
    guard_action?: string | null;
    guard_reason?: string | null;
  };
  models: UnifiedModelRow[];
  swing_forecast?: Record<string, unknown> | null;
  swing_history?: {
    symbol: string;
    current_price: number;
    verdict?: string;
    consistency?: string;
    horizons?: Record<string, HorizonStats>;
  } | null;
  signal_audit?: {
    as_of_date: string;
    price_series?: Array<{ d: string; c: number }>;
    best_by_window?: Record<string, { strategy_id?: string; strategy_name?: string; win_rate_pct?: number | null; wins?: number; signals?: number } | null>;
    ledger: SignalLedgerRow[];
  } | null;
  technicals_guard?: {
    technicals?: {
      score?: number;
      trend_bias?: string;
      rsi?: { value?: number };
      macd?: { signal?: string };
      supertrend?: { signal?: string };
      adx?: { value?: number };
      sr?: { support?: number; resistance?: number };
      trade_plan?: { sl_2atr?: number; target_1?: number; target_2?: number; rr_ratio?: number };
    } | null;
    decision?: {
      action?: string;
      layer?: string;
      layer_label?: string;
      reason?: string;
    } | null;
  } | null;
};

type AiVerdictPayload = {
  ok: boolean;
  mode: string;
  model: string;
  cost_inr?: number;
  fallback_reason?: string;
  verdict: string;
  conviction_pct: number;
  one_line_thesis: string;
  model_conflict_analysis: string;
  historical_edge_note: string;
  execution_plan?: {
    entry_zone?: string;
    stop_loss?: string;
    target_1?: string;
    target_2?: string;
    horizon?: string;
    invalidation?: string;
  };
  key_risks?: string[];
};

const PERIOD_TABS: { key: WindowKey; label: string; days: number }[] = [
  { key: "1y", label: "1 Year", days: 365 },
  { key: "2y", label: "2 Years", days: 730 },
  { key: "3y", label: "3 Years", days: 1095 },
  { key: "5y", label: "5 Years", days: 1826 },
];

type ModelSortKey = "weight" | "1y" | "2y" | "3y" | "5y" | "name";
type LedgerSortKey = "date" | "signal" | "price" | "exit" | "ret" | "pnl" | "outcome";
type ZigZagSortKey = "date" | "call" | "bought" | "sold" | "pnl" | "ret" | "match";

function fmtPct(v?: number | null): string {
  if (v == null || Number.isNaN(v)) return "—";
  return `${v > 0 ? "+" : ""}${v.toFixed(1)}%`;
}

function fmtSignedInr(v: number): string {
  const abs = Math.abs(v).toLocaleString("en-IN", { maximumFractionDigits: 0 });
  return `${v > 0 ? "+" : v < 0 ? "-" : ""}₹${abs}`;
}

function fmtRate(v?: number | null): string {
  if (v == null || !Number.isFinite(v)) return "—";
  return `₹${v.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

type ZigZagTradeEval = {
  actionLabel: "BUY" | "BUY DIP" | "AVOID" | "WAIT";
  biasLabel: string;
  isBuy: boolean;
  isAvoid: boolean;
  boughtRate: number | null;
  soldRate: number | null;
  exitNote: string;
  pnlInr: number | null;
  retPct: number | null;
  savedInr: number | null;
};

function evaluateZigZagRow(
  row: {
    price: number;
    bias: string;
    pred_top: number;
    pred_bottom: number;
    actual_high_20d: number;
    actual_close_20d: number;
    actual_ret_20d_pct: number;
    first_hit: "TOP_FIRST" | "BOTTOM_FIRST" | "NEITHER";
    first_hit_days: number | null;
  },
  shares: number,
): ZigZagTradeEval {
  const entry = Number(row.price || 0);
  const close20 = Number(row.actual_close_20d || entry * (1 + Number(row.actual_ret_20d_pct || 0) / 100));
  const isUpSwing = row.bias === "BULLISH_UP_SWING";
  const isBounce = row.bias === "BOUNCE_ZONE";
  const isPullback = row.bias === "PULLBACK_RISK" || row.bias === "BEARISH_PULLBACK";

  if (isUpSwing || isBounce) {
    const hitTargetFirst = row.first_hit === "TOP_FIRST" && row.pred_top > entry && row.actual_high_20d >= row.pred_top;
    const sold = hitTargetFirst ? Number(row.pred_top) : close20;
    const retPct = entry > 0 ? ((sold - entry) / entry) * 100 : 0;
    const pnlInr = (sold - entry) * shares;
    return {
      actionLabel: isUpSwing ? "BUY" : "BUY DIP",
      biasLabel: isUpSwing ? "Up Swing" : "Bounce Zone",
      isBuy: true,
      isAvoid: false,
      boughtRate: entry,
      soldRate: sold,
      exitNote: hitTargetFirst
        ? `Target (${row.first_hit_days ?? "≤20"}d)`
        : "20D Close",
      pnlInr,
      retPct,
      savedInr: null,
    };
  }

  if (isPullback) {
    // Cash equity: PULLBACK_RISK warns NOT to buy at this price
    const dropDiff = (entry - close20) * shares;
    return {
      actionLabel: "AVOID",
      biasLabel: "Pullback Risk",
      isBuy: false,
      isAvoid: true,
      boughtRate: null,
      soldRate: close20,
      exitNote: "20D Close (in cash)",
      pnlInr: null,
      retPct: row.actual_ret_20d_pct,
      savedInr: dropDiff,
    };
  }

  return {
    actionLabel: "WAIT",
    biasLabel: "Range Bound",
    isBuy: false,
    isAvoid: false,
    boughtRate: null,
    soldRate: close20,
    exitNote: "20D Close (in cash)",
    pnlInr: null,
    retPct: row.actual_ret_20d_pct,
    savedInr: null,
  };
}

function accTone(rate?: number | null): string {
  if (rate == null) return "text-muted-foreground";
  if (rate >= 60) return "text-emerald-600 dark:text-emerald-400 font-semibold";
  if (rate >= 50) return "text-sky-600 dark:text-sky-400 font-semibold";
  return "text-rose-600 dark:text-rose-400 font-semibold";
}

export function UnifiedQuantBrain({
  data,
  periodKey,
  onPeriodChange,
  horizon,
  onHorizonChange,
  mode,
  onModeChange,
}: {
  data: UnifiedQuantPayload;
  periodKey: WindowKey;
  onPeriodChange: (k: WindowKey) => void;
  horizon: 5 | 10 | 20;
  onHorizonChange: (h: 5 | 10 | 20) => void;
  mode: "trades" | "all_bars";
  onModeChange: (m: "trades" | "all_bars") => void;
}) {
  const [chartMode, setChartMode] = useState<"zigzag" | "signals" | "candle">("zigzag");
  const [zzThresh, setZzThresh] = useState<string>("7");
  const [selectedModelId, setSelectedModelId] = useState<string | null>(null);
  const [ledgerTab, setLedgerTab] = useState<"signals" | "zigzag_wf">("signals");

  // Sort & Filter States
  const [modelSort, setModelSort] = useState<ModelSortKey>("1y");
  const [modelSortDesc, setModelSortDesc] = useState(true);

  const [ledgerSide, setLedgerSide] = useState<"ALL" | "BUY" | "SELL">("ALL");
  const [ledgerOutcome, setLedgerOutcome] = useState<"ALL" | "WIN" | "LOSS">("ALL");
  const [ledgerSearch, setLedgerSearch] = useState("");
  const [ledgerSort, setLedgerSort] = useState<LedgerSortKey>("date");
  const [ledgerSortDesc, setLedgerSortDesc] = useState(true);
  const [ledgerLimit, setLedgerLimit] = useState(40);
  const [zzCallFilter, setZzCallFilter] = useState<"ALL" | "BUY" | "AVOID" | "WAIT">("ALL");
  const [zzMatchFilter, setZzMatchFilter] = useState<"ALL" | "HIT" | "MISS">("ALL");
  const [zzSort, setZzSort] = useState<ZigZagSortKey>("date");
  const [zzSortDesc, setZzSortDesc] = useState(true);
  const [zzLimit, setZzLimit] = useState(40);
  const [sharesText, setSharesText] = useState("100");
  const simShares = useMemo(() => {
    const n = Number(sharesText);
    return Number.isFinite(n) && n > 0 ? Math.round(n) : 1;
  }, [sharesText]);

  // AI Verdict + Trade Calculator + Canonical Desk Call
  const [aiLoading, setAiLoading] = useState(false);
  const [aiVerdict, setAiVerdict] = useState<AiVerdictPayload | null>(null);
  const [sizeOpen, setSizeOpen] = useState(false);
  const [deskCallState, setDeskCallState] = useState<DecisionItem | null>(null);
  const deskCall =
    deskCallState && deskCallState.ticker.toUpperCase() === data.symbol.replace(/\.(NS|BO)$/i, "").toUpperCase()
      ? deskCallState
      : null;

  useEffect(() => {
    let active = true;
    void getSymbolDecision(data.symbol)
      .then((res) => {
        if (active) setDeskCallState(res as DecisionItem);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [data.symbol]);

  const askAi = async (depth: "quick" | "deep" = "quick") => {
    setAiLoading(true);
    try {
      const res = (await getQuantAiVerdict(data.symbol, { depth })) as AiVerdictPayload;
      setAiVerdict(res);
      if (res.fallback_reason) {
        toast.info(res.fallback_reason);
      } else {
        toast.success(`AI Strategist synthesized ${data.models.length} quant models`);
      }
    } catch (err) {
      toast.error(errorMessage(err, "AI synthesis failed"));
    } finally {
      setAiLoading(false);
    }
  };

  const ens = data.ensemble;
  const isEnsBuy = ens.action === "BUY";
  const isEnsSell = ens.action === "SELL";
  const bestModelId =
    data.signal_audit?.best_by_window?.[periodKey]?.strategy_id ||
    ens.best_historical_model?.id ||
    "composite";
  const activeAuditModelId =
    selectedModelId && selectedModelId !== "zigzag_projection" ? selectedModelId : bestModelId;
  const activeAuditModel =
    data.models.find((m) => m.id === activeAuditModelId) ||
    data.models.find((m) => m.id === "composite") ||
    data.models[0];

  // Sorted All-Models Rows (null-last in both asc and desc)
  const sortedModels = useMemo(() => {
    return [...(data.models || [])].sort((a, b) => {
      if (modelSort === "name") {
        const c = a.name.localeCompare(b.name);
        return modelSortDesc ? -c : c;
      }
      if (modelSort === "weight") {
        const c = a.model_weight - b.model_weight;
        return modelSortDesc ? -c : c;
      }
      const aw = a.windows?.[modelSort]?.win_rate_pct ?? (a.id === "zigzag_projection" ? a.win_rate_pct ?? null : null);
      const bw = b.windows?.[modelSort]?.win_rate_pct ?? (b.id === "zigzag_projection" ? b.win_rate_pct ?? null : null);
      if (aw == null && bw == null) return 0;
      if (aw == null) return 1;
      if (bw == null) return -1;
      return modelSortDesc ? bw - aw : aw - bw;
    });
  }, [data.models, modelSort, modelSortDesc]);

  const toggleModelSort = (k: ModelSortKey) => {
    if (modelSort === k) setModelSortDesc((v) => !v);
    else {
      setModelSort(k);
      setModelSortDesc(k !== "name");
    }
  };

  // Period Cutoff & Chart Series
  const asOf = data.as_of_date || data.signal_audit?.as_of_date || "";
  const periodCutoff = useMemo(() => {
    if (!asOf) return "";
    const days = PERIOD_TABS.find((p) => p.key === periodKey)?.days ?? 365;
    const dt = new Date(`${asOf}T00:00:00Z`);
    dt.setUTCDate(dt.getUTCDate() - days);
    return dt.toISOString().slice(0, 10);
  }, [asOf, periodKey]);

  const periodSeries = useMemo(() => {
    const raw = data.signal_audit?.price_series || [];
    return periodCutoff ? raw.filter((p) => p.d >= periodCutoff) : raw;
  }, [data.signal_audit?.price_series, periodCutoff]);

  const modelSignalsInPeriod = useMemo(() => {
    const all = data.signal_audit?.ledger || [];
    return all.filter(
      (r) =>
        (!activeAuditModelId || r.strategy_id === activeAuditModelId) &&
        (!periodCutoff || r.date >= periodCutoff),
    );
  }, [data.signal_audit?.ledger, activeAuditModelId, periodCutoff]);

  const retKey = `dir_ret_${horizon}d_pct` as const;
  const exitKey = `exit_price_${horizon}d` as const;

  const filteredLedger = useMemo(() => {
    const q = ledgerSearch.trim().toLowerCase();
    const list = modelSignalsInPeriod.filter((r) => {
      if (ledgerSide !== "ALL" && r.signal !== ledgerSide) return false;
      if (ledgerOutcome !== "ALL" && r.outcome !== ledgerOutcome) return false;
      if (q && !r.detail.toLowerCase().includes(q) && !r.date.includes(q)) return false;
      return true;
    });
    return [...list].sort((a, b) => {
      const cmpOpt = (av: number | null | undefined, bv: number | null | undefined) => {
        const aOk = av != null && Number.isFinite(av);
        const bOk = bv != null && Number.isFinite(bv);
        if (!aOk && !bOk) return 0;
        if (!aOk) return 1;
        if (!bOk) return -1;
        return ledgerSortDesc ? (bv as number) - (av as number) : (av as number) - (bv as number);
      };
      if (ledgerSort === "date") {
        const c = a.date.localeCompare(b.date);
        return ledgerSortDesc ? -c : c;
      }
      if (ledgerSort === "signal") {
        const c = a.signal.localeCompare(b.signal);
        return ledgerSortDesc ? -c : c;
      }
      if (ledgerSort === "outcome") {
        const c = a.outcome.localeCompare(b.outcome);
        return ledgerSortDesc ? -c : c;
      }
      if (ledgerSort === "price") return cmpOpt(a.entry_price, b.entry_price);
      if (ledgerSort === "exit") return cmpOpt(a[exitKey], b[exitKey]);
      if (ledgerSort === "pnl") {
        const ap = a[retKey] != null && Number.isFinite(a[retKey]) ? (a[retKey]! / 100) * a.entry_price * simShares : null;
        const bp = b[retKey] != null && Number.isFinite(b[retKey]) ? (b[retKey]! / 100) * b.entry_price * simShares : null;
        return cmpOpt(ap, bp);
      }
      return cmpOpt(a[retKey], b[retKey]);
    });
  }, [modelSignalsInPeriod, ledgerSide, ledgerOutcome, ledgerSearch, ledgerSort, ledgerSortDesc, retKey, exitKey, simShares]);

  const toggleLedgerSort = (k: LedgerSortKey) => {
    if (ledgerSort === k) setLedgerSortDesc((v) => !v);
    else {
      setLedgerSort(k);
      setLedgerSortDesc(k !== "signal" && k !== "outcome");
    }
  };

  const toggleZzSort = (k: ZigZagSortKey) => {
    if (zzSort === k) setZzSortDesc((v) => !v);
    else {
      setZzSort(k);
      setZzSortDesc(k !== "call");
    }
  };

  // Active ZigZag Horizon Data
  const zzHorizons = data.swing_history?.horizons || {};
  const zzHorizon: HorizonStats | undefined =
    zzHorizons[periodKey] || zzHorizons["1y"] || Object.values(zzHorizons)[0];
  const zzExt = zzHorizon?.period_extremes;
  const zzProj = zzHorizon?.next_swing_projection;
  const zzWf = zzHorizon?.walkforward_backtest;

  const zzSummary = useMemo(() => {
    const rows = zzWf?.rows || [];
    let buyCount = 0;
    let buyWins = 0;
    let buyPnl = 0;
    let avoidCount = 0;
    let avoidSaved = 0;
    for (const r of rows) {
      const ev = evaluateZigZagRow(r, simShares);
      if (ev.isBuy && ev.pnlInr != null) {
        buyCount += 1;
        if (ev.pnlInr > 0) buyWins += 1;
        buyPnl += ev.pnlInr;
      } else if (ev.isAvoid && ev.savedInr != null) {
        avoidCount += 1;
        avoidSaved += ev.savedInr;
      }
    }
    return { buyCount, buyWins, buyPnl, avoidCount, avoidSaved };
  }, [zzWf, simShares]);

  const filteredSortedZigZag = useMemo(() => {
    const rows = (zzWf?.rows || []).map((row) => ({
      row,
      ev: evaluateZigZagRow(row, simShares),
    }));
    const filtered = rows.filter(({ row, ev }) => {
      if (zzCallFilter === "BUY" && !ev.isBuy) return false;
      if (zzCallFilter === "AVOID" && !ev.isAvoid) return false;
      if (zzCallFilter === "WAIT" && (ev.isBuy || ev.isAvoid)) return false;
      if (zzMatchFilter === "HIT" && !row.bias_matched) return false;
      if (zzMatchFilter === "MISS" && row.bias_matched) return false;
      return true;
    });
    return filtered.sort((a, b) => {
      const cmpOpt = (av: number | null | undefined, bv: number | null | undefined) => {
        const aOk = av != null && Number.isFinite(av);
        const bOk = bv != null && Number.isFinite(bv);
        if (!aOk && !bOk) return 0;
        if (!aOk) return 1;
        if (!bOk) return -1;
        return zzSortDesc ? (bv as number) - (av as number) : (av as number) - (bv as number);
      };
      let res = 0;
      switch (zzSort) {
        case "call": {
          const c = a.ev.actionLabel.localeCompare(b.ev.actionLabel);
          res = zzSortDesc ? -c : c;
          break;
        }
        case "bought":
          res = cmpOpt(a.ev.boughtRate, b.ev.boughtRate);
          break;
        case "sold":
          res = cmpOpt(a.ev.soldRate, b.ev.soldRate);
          break;
        case "pnl": {
          const ap = a.ev.isBuy ? a.ev.pnlInr : a.ev.isAvoid ? a.ev.savedInr : null;
          const bp = b.ev.isBuy ? b.ev.pnlInr : b.ev.isAvoid ? b.ev.savedInr : null;
          res = cmpOpt(ap, bp);
          break;
        }
        case "ret":
          res = cmpOpt(a.row.actual_ret_20d_pct, b.row.actual_ret_20d_pct);
          break;
        case "match": {
          const c = Number(a.row.bias_matched) - Number(b.row.bias_matched);
          res = zzSortDesc ? -c : c;
          break;
        }
        default: {
          const c = a.row.date.localeCompare(b.row.date);
          res = zzSortDesc ? -c : c;
        }
      }
      if (res !== 0) return res;
      return b.row.date.localeCompare(a.row.date);
    });
  }, [zzWf, simShares, zzCallFilter, zzMatchFilter, zzSort, zzSortDesc]);

  const hasZzWfRows = Boolean(zzWf && zzWf.rows && zzWf.rows.length > 0);
  const effectiveLedgerTab = ledgerTab === "zigzag_wf" && !hasZzWfRows ? "signals" : ledgerTab;

  const tech = data.technicals_guard?.technicals;
  const tradePlan = tech?.trade_plan;
  const guardDec = data.technicals_guard?.decision;
  const sfHorizons = (data.swing_forecast as { horizons?: Record<string, { prob_up?: number; prob_down?: number; expected_median_pct?: number }> } | null)?.horizons;

  return (
    <div className="space-y-3">
      {/* MERGED CONTROL & CONSENSUS COCKPIT HEADER */}
      <Card
        className={
          isEnsBuy
            ? "border-emerald-500/40 bg-emerald-500/5"
            : isEnsSell
              ? "border-rose-500/40 bg-rose-500/5"
              : "border-primary/25"
        }
      >
        <CardContent className="p-3 space-y-2.5">
          {/* Row 1: Symbol Identity + Window / Horizon / Mode Switches */}
          <div className="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-border/60">
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className="font-mono font-bold text-base">{data.symbol}</span>
              <Badge variant="outline" className="font-mono">
                {data.price != null && Number.isFinite(data.price)
                  ? `₹${data.price.toLocaleString("en-IN", { minimumFractionDigits: 2 })}`
                  : "—"}
              </Badge>
              {data.sector && <span className="text-muted-foreground">{data.sector}</span>}
              {data.regime && (
                <Badge variant="secondary" className="font-mono text-[10px]">
                  Regime: {data.regime}
                </Badge>
              )}
              {asOf && <span className="font-mono text-[11px] text-muted-foreground">As of {asOf}</span>}
            </div>

            <div className="flex flex-wrap items-center gap-1.5">
              <div className="flex items-center gap-1">
                {PERIOD_TABS.map((p) => (
                  <Button
                    key={p.key}
                    type="button"
                    size="sm"
                    variant={periodKey === p.key ? "default" : "outline"}
                    className="h-7 px-2 text-xs"
                    onClick={() => onPeriodChange(p.key)}
                  >
                    {p.label}
                  </Button>
                ))}
              </div>

              <div className="inline-flex rounded-md border bg-muted/40 p-0.5 text-xs font-mono">
                {([5, 10, 20] as const).map((h) => (
                  <button
                    key={h}
                    type="button"
                    onClick={() => onHorizonChange(h)}
                    className={`px-2 py-0.5 rounded transition-colors ${
                      horizon === h ? "bg-background font-semibold shadow-xs" : "text-muted-foreground"
                    }`}
                  >
                    {h}D
                  </button>
                ))}
              </div>

              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-7 px-2 text-[11px]"
                onClick={() => onModeChange(mode === "trades" ? "all_bars" : "trades")}
              >
                {mode === "trades" ? "Unique Trades" : "All Bars"}
              </Button>
            </div>
          </div>

          {/* Row 2: Accuracy-Weighted Ensemble Call + Actions */}
          <div className="flex flex-wrap items-center justify-between gap-2.5">
            <div className="space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                {deskCall && (
                  <div className="inline-flex items-center gap-1.5 rounded border border-primary/40 bg-primary/10 px-2 py-0.5">
                    <span className="font-mono text-[10px] font-bold uppercase tracking-wider text-primary">
                      Desk Call
                    </span>
                    <DecisionVerdictBadge
                      action={deskCall.action}
                      label={deskCall.action_label}
                      conviction={deskCall.conviction_pct}
                    />
                    <span className="font-mono text-[10px] text-muted-foreground">
                      {deskCall.gates_passed}/{deskCall.gates_total} gates
                    </span>
                  </div>
                )}

                <Badge
                  variant="outline"
                  className={`font-mono text-xs px-2.5 py-0.5 font-bold ${
                    isEnsBuy
                      ? "border-emerald-500/60 bg-emerald-500/20 text-emerald-500"
                      : isEnsSell
                        ? "border-rose-500/60 bg-rose-500/20 text-rose-500"
                        : "border-amber-500/50 bg-amber-500/10 text-amber-500"
                  }`}
                >
                  {isEnsBuy && <TrendingUp className="h-3.5 w-3.5 mr-1" />}
                  {isEnsSell && <TrendingDown className="h-3.5 w-3.5 mr-1" />}
                  ENSEMBLE: {ens.action} ({ens.confidence_pct}%)
                </Badge>

                {ens.has_conflict && (
                  <Badge variant="outline" className="text-[10px] font-mono border-orange-500/45 text-orange-600 dark:text-orange-300">
                    CONFLICT ({ens.bull_families ?? 0}B vs {ens.bear_families ?? 0}S)
                  </Badge>
                )}

                <span className="text-xs font-mono text-muted-foreground">{ens.agreement_label}</span>

                {ens.best_historical_model?.win_rate_pct != null && (
                  <Badge variant="outline" className="text-[11px] font-mono border-amber-500/40 text-amber-500 gap-1">
                    <Trophy className="h-3 w-3" />
                    Top Model: {ens.best_historical_model.name} ({ens.best_historical_model.win_rate_pct}% ·{" "}
                    {ens.best_historical_model.wins}/{ens.best_historical_model.signals})
                  </Badge>
                )}

                {guardDec?.action && (
                  <Badge variant="outline" className="text-[11px] font-mono gap-1">
                    <ShieldCheck className="h-3 w-3" />
                    Guard: {guardDec.action}
                  </Badge>
                )}
              </div>

              <p className="text-xs text-muted-foreground">
                {deskCall ? `${deskCall.summary} · ` : ""}
                {ens.headline}
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="button"
                size="sm"
                className="h-8 gap-1.5 text-xs"
                onClick={() => void askAi("quick")}
                disabled={aiLoading}
              >
                {aiLoading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Sparkles className="h-3.5 w-3.5" />}
                Ask AI Verdict
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-8 gap-1.5 text-xs"
                onClick={() => void askAi("deep")}
                disabled={aiLoading}
              >
                <Bot className="h-3.5 w-3.5" />
                Deep AI
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-8 gap-1.5 text-xs"
                onClick={() => setSizeOpen(true)}
              >
                <Calculator className="h-3.5 w-3.5" />
                Size Trade
              </Button>
            </div>
          </div>

          {/* Scenario Targets Strip (ZigZag Top/Bot + ATR SL/Targets) */}
          {(zzProj || tradePlan) && (
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2 pt-2 border-t text-xs font-mono">
              {zzProj?.projected_top && (
                <div className="rounded border bg-background/70 px-2.5 py-1.5">
                  <div className="text-[10px] text-muted-foreground">ZigZag Top Zone (~{zzProj.projected_top.eta_trading_days}d)</div>
                  <div className="font-bold text-emerald-500">
                    ₹{zzProj.projected_top.zone_low}–₹{zzProj.projected_top.zone_high} ({zzProj.projected_top.upside_pct >= 0 ? "+" : ""}{zzProj.projected_top.upside_pct}% ·{" "}
                    {zzProj.upside_prob_pct}%)
                  </div>
                </div>
              )}
              {zzProj?.projected_bottom && (
                <div className="rounded border bg-background/70 px-2.5 py-1.5">
                  <div className="text-[10px] text-muted-foreground">ZigZag Dip Zone (~{zzProj.projected_bottom.eta_trading_days}d)</div>
                  <div className="font-bold text-amber-500">
                    ₹{zzProj.projected_bottom.zone_low}–₹{zzProj.projected_bottom.zone_high} ({zzProj.projected_bottom.downside_pct}% ·{" "}
                    {zzProj.downside_prob_pct}%)
                  </div>
                </div>
              )}
              {tradePlan && (
                <div className="rounded border bg-background/70 px-2.5 py-1.5">
                  <div className="text-[10px] text-muted-foreground">ATR Trade Plan</div>
                  <div>
                    T1 <b className="text-emerald-500">₹{tradePlan.target_1 ?? "—"}</b> · SL{" "}
                    <b className="text-rose-500">₹{tradePlan.sl_2atr ?? "—"}</b> · R:R <b>{tradePlan.rr_ratio ?? "—"}</b>
                  </div>
                </div>
              )}
              {zzWf && zzWf.total_checkpoints > 0 && (
                <div className="rounded border bg-background/70 px-2.5 py-1.5">
                  <div className="text-[10px] text-muted-foreground">ZigZag Zero-Lookahead ({zzWf.total_checkpoints} checks)</div>
                  <div>
                    Bias <b className="text-emerald-500">{zzWf.bias_accuracy_pct}%</b> · Top Zone{" "}
                    <b>{zzWf.top_zone_hit_rate}%</b>
                  </div>
                </div>
              )}
            </div>
          )}

          {/* AI Verdict Output Panel */}
          {aiVerdict && (
            <div className="rounded-lg border border-primary/30 bg-background/90 p-3.5 space-y-2.5 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2 font-semibold">
                  <Bot className="h-4 w-4 text-primary" />
                  <span>AI Chief Quant Verdict:</span>
                  <Badge variant="outline" className="font-mono font-bold">
                    {aiVerdict.verdict} ({aiVerdict.conviction_pct}%)
                  </Badge>
                </div>
                <span className="text-[11px] font-mono text-muted-foreground">
                  {aiVerdict.model} · Cost ₹{(aiVerdict.cost_inr ?? 0).toFixed(2)}
                </span>
              </div>
              <p className="text-sm font-medium text-foreground">{aiVerdict.one_line_thesis}</p>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5 text-muted-foreground">
                <div className="rounded border p-2.5 space-y-1">
                  <div className="font-semibold text-foreground">Model Agreement &amp; Conflicts</div>
                  <p>{aiVerdict.model_conflict_analysis}</p>
                </div>
                <div className="rounded border p-2.5 space-y-1">
                  <div className="font-semibold text-foreground">Historical Edge Assessment</div>
                  <p>{aiVerdict.historical_edge_note}</p>
                </div>
              </div>
              {aiVerdict.execution_plan && (
                <div className="flex flex-wrap gap-4 font-mono text-[11px] pt-1">
                  <span>Entry: <b>{aiVerdict.execution_plan.entry_zone}</b></span>
                  <span className="text-rose-500">SL: <b>{aiVerdict.execution_plan.stop_loss}</b></span>
                  <span className="text-emerald-500">T1: <b>{aiVerdict.execution_plan.target_1}</b></span>
                  <span className="text-emerald-500">T2: <b>{aiVerdict.execution_plan.target_2}</b></span>
                  <span>Horizon: <b>{aiVerdict.execution_plan.horizon}</b></span>
                </div>
              )}
              {aiVerdict.key_risks && aiVerdict.key_risks.length > 0 && (
                <div className="text-[11px] text-amber-500/90 flex flex-wrap gap-x-4 gap-y-0.5">
                  {aiVerdict.key_risks.map((rk, i) => (
                    <span key={i}>• {rk}</span>
                  ))}
                </div>
              )}
            </div>
          )}
        </CardContent>
      </Card>

      {/* 6-MODEL PILL SELECTOR BAR (TAB STYLE) + FULL-SIZE INTERACTIVE CHART ABOVE THE FOLD */}
      <Card>
        <CardHeader className="px-3.5 pt-3 pb-2.5 space-y-2.5 border-b border-border/60">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="text-xs font-semibold text-muted-foreground">
              Select Prediction Model ({sortedModels.length} Models · Live Call &amp; {periodKey.toUpperCase()} Proof)
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              <Button
                type="button"
                size="sm"
                variant={chartMode === "zigzag" ? "default" : "outline"}
                className="h-7 text-xs gap-1"
                onClick={() => setChartMode("zigzag")}
              >
                <Activity className="h-3.5 w-3.5" />
                ZigZag
              </Button>
              <Button
                type="button"
                size="sm"
                variant={chartMode === "signals" ? "default" : "outline"}
                className="h-7 text-xs gap-1"
                onClick={() => setChartMode("signals")}
              >
                <Radar className="h-3.5 w-3.5" />
                Signal Hit/Miss
              </Button>
              <Button
                type="button"
                size="sm"
                variant={chartMode === "candle" ? "default" : "outline"}
                className="h-7 text-xs gap-1"
                onClick={() => setChartMode("candle")}
              >
                <CandlestickChart className="h-3.5 w-3.5" />
                Candles + S/R
              </Button>
            </div>
          </div>

          {/* Model Selector Pill Strip (mirrors main tab pill design) */}
          <div className="flex flex-wrap items-center gap-1.5 rounded-xl border bg-muted/40 p-1.5">
            {sortedModels.map((m) => {
              const isSelected =
                (chartMode === "zigzag" && m.id === "zigzag_projection") ||
                (chartMode !== "zigzag" && m.id === activeAuditModelId);
              const isBuy = m.today_signal === "BUY";
              const isSell = m.today_signal === "SELL";
              const winCell = m.id === "zigzag_projection" ? null : m.windows?.[periodKey];
              const winPct =
                m.id === "zigzag_projection"
                  ? m.win_rate_pct
                  : winCell?.available
                    ? winCell.win_rate_pct
                    : null;
              return (
                <button
                  key={m.id}
                  type="button"
                  onClick={() => {
                    if (m.id === "zigzag_projection") {
                      setChartMode("zigzag");
                      setLedgerTab("zigzag_wf");
                    } else {
                      setSelectedModelId(m.id);
                      setChartMode("signals");
                      setLedgerTab("signals");
                    }
                    setLedgerLimit(40);
                  }}
                  className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs transition-all ${
                    isSelected
                      ? "border-emerald-500/60 bg-emerald-500/15 text-foreground font-semibold shadow-xs"
                      : "border-transparent hover:bg-muted/70 text-muted-foreground hover:text-foreground"
                  }`}
                >
                  {m.id === "zigzag_projection" ? (
                    <Activity className={`h-3.5 w-3.5 ${isSelected ? "text-emerald-400" : ""}`} />
                  ) : (
                    <Radar className={`h-3.5 w-3.5 ${isSelected ? "text-emerald-400" : ""}`} />
                  )}
                  <span>{m.name}</span>
                  {ens.best_historical_model?.id === m.id && (
                    <span className="rounded px-1 py-0 text-[9px] font-mono border border-amber-500/50 text-amber-400">
                      BEST
                    </span>
                  )}
                  <span
                    className={`rounded px-1.5 py-0 text-[10px] font-mono ${
                      isBuy
                        ? "bg-emerald-500/20 text-emerald-400 font-semibold"
                        : isSell
                          ? "bg-rose-500/20 text-rose-400 font-semibold"
                          : "bg-background/60 text-muted-foreground"
                    }`}
                  >
                    {m.today_signal}
                  </span>
                  {winPct != null && (
                    <span className={`font-mono text-[10px] ${accTone(winPct)}`}>{winPct.toFixed(0)}%</span>
                  )}
                </button>
              );
            })}
          </div>

          {/* Active Model Quick Summary Line */}
          {(() => {
            const focused =
              chartMode === "zigzag"
                ? data.models.find((m) => m.id === "zigzag_projection") || activeAuditModel
                : activeAuditModel;
            if (!focused) return null;
            return (
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs pt-0.5">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-semibold text-foreground">{focused.name}</span>
                  <span className="text-muted-foreground">({focused.kind})</span>
                  <span className="text-muted-foreground">· {focused.detail || "No active trigger today"}</span>
                </div>
                <div className="flex flex-wrap items-center gap-3 font-mono text-[11px]">
                  {focused.id !== "zigzag_projection" &&
                    (["1y", "2y", "3y", "5y"] as const).map((wk) => {
                      const c = focused.windows?.[wk];
                      return (
                        <span key={wk}>
                          <span className="text-muted-foreground">{wk.toUpperCase()}:</span>{" "}
                          {c?.available && c.win_rate_pct != null ? (
                            <span className={accTone(c.win_rate_pct)}>
                              {c.win_rate_pct.toFixed(0)}% ({c.wins}/{c.signals})
                            </span>
                          ) : (
                            <span className="text-muted-foreground">N/A</span>
                          )}
                        </span>
                      );
                    })}
                  <span className="text-muted-foreground">
                    Wt: <b className="text-foreground">{focused.model_weight.toFixed(2)}x</b>
                  </span>
                </div>
              </div>
            );
          })()}
        </CardHeader>

        <CardContent className="px-4 py-3">
          {chartMode === "zigzag" ? (
            zzHorizon && zzExt ? (
              <ZigZagSwingChart
                priceSeries={zzHorizon.price_series || []}
                zigzagData={zzHorizon.zigzag?.[zzThresh]}
                predictedZigZag={zzHorizon.predicted_zigzag}
                projection={zzHorizon.next_swing_projection}
                lowPrice={zzExt.low_price}
                highPrice={zzExt.high_price}
                currentPrice={data.price}
                threshold={zzThresh}
                onThresholdChange={setZzThresh}
                fullPage
              />
            ) : (
              <div className="py-16 text-center text-xs text-muted-foreground">
                ZigZag swing series unavailable for this symbol.
              </div>
            )
          ) : chartMode === "signals" ? (
            <SignalHistoryChart
              series={periodSeries}
              signals={modelSignalsInPeriod}
              horizon={horizon}
              strategyName={activeAuditModel?.name || "Selected Model"}
            />
          ) : (
            <InteractiveStockChart
              symbol={data.symbol}
              height={520}
              supportResistance={data.technicals_guard?.technicals?.sr}
              tradePlanLines={
                tradePlan
                  ? {
                      entry: data.price,
                      stopLoss: tradePlan.sl_2atr,
                      target1: tradePlan.target_1,
                      target2: tradePlan.target_2,
                    }
                  : undefined
              }
            />
          )}
        </CardContent>
      </Card>

      {/* ALL 6 MODELS FULL COMPARISON MATRIX */}
      <Card>
        <CardHeader className="px-4 pt-3 pb-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <CardTitle className="text-sm sm:text-base">
                All {sortedModels.length} Prediction Models — Full Side-by-Side Comparison Matrix
              </CardTitle>
              <p className="text-xs text-muted-foreground mt-0.5">
                Compare 1Y / 2Y / 3Y / 5Y zero-lookahead accuracy and weights across all models. Click any row to focus the graph above.
              </p>
            </div>
          </div>
        </CardHeader>
        <CardContent className="px-3 pb-3 pt-0 overflow-x-auto">
          <Table className="min-w-[700px]">
            <TableHeader className="sticky top-0 z-10 bg-card">
              <TableRow>
                <TableHead className="py-2">
                  <button type="button" onClick={() => toggleModelSort("name")} className="inline-flex items-center gap-1 text-xs">
                    Model <ArrowDownUp className="h-3 w-3" />
                  </button>
                </TableHead>
                <TableHead className="py-2">Today</TableHead>
                <TableHead className="py-2 min-w-[260px]">Signal / Target Detail</TableHead>
                {(["1y", "2y", "3y", "5y"] as const).map((wk) => (
                  <TableHead key={wk} className="py-2 text-right whitespace-nowrap">
                    <button type="button" onClick={() => toggleModelSort(wk)} className="inline-flex items-center gap-1 text-xs">
                      {wk.toUpperCase()} Win% <ArrowDownUp className="h-3 w-3" />
                    </button>
                  </TableHead>
                ))}
                <TableHead className="py-2 text-right whitespace-nowrap">
                  <button type="button" onClick={() => toggleModelSort("weight")} className="inline-flex items-center gap-1 text-xs">
                    Quant Weight <ArrowDownUp className="h-3 w-3" />
                  </button>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {sortedModels.map((m) => {
                const isSelected =
                  (m.id === "zigzag_projection" && chartMode === "zigzag") ||
                  (m.id === activeAuditModelId && chartMode === "signals");
                const isBuy = m.today_signal === "BUY";
                const isSell = m.today_signal === "SELL";
                return (
                  <TableRow
                    key={m.id}
                    onClick={() => {
                      if (m.id === "zigzag_projection") {
                        setChartMode("zigzag");
                        setLedgerTab("zigzag_wf");
                      } else {
                        setSelectedModelId(m.id);
                        setChartMode("signals");
                        setLedgerTab("signals");
                      }
                      setLedgerLimit(40);
                    }}
                    className={`cursor-pointer transition-colors hover:bg-muted/50 ${
                      isSelected ? "bg-primary/10" : ""
                    }`}
                  >
                    <TableCell className="py-2">
                      <div className="font-semibold text-xs sm:text-sm flex items-center gap-1.5">
                        {m.name}
                        {ens.best_historical_model?.id === m.id && (
                          <Badge variant="outline" className="text-[9px] px-1 py-0 border-amber-500/50 text-amber-500">
                            BEST
                          </Badge>
                        )}
                      </div>
                      <div className="text-[10px] text-muted-foreground">{m.kind}</div>
                    </TableCell>
                    <TableCell className="py-2">
                      <Badge
                        variant="outline"
                        className={`font-mono text-[10px] ${
                          isBuy
                            ? "border-emerald-500/60 bg-emerald-500/15 text-emerald-500"
                            : isSell
                              ? "border-rose-500/60 bg-rose-500/15 text-rose-500"
                              : "text-muted-foreground"
                        }`}
                      >
                        {m.today_signal}
                      </Badge>
                    </TableCell>
                    <TableCell className="py-2 text-xs text-muted-foreground whitespace-normal min-w-[220px]">
                      {m.detail || "—"}
                    </TableCell>
                    {m.id === "zigzag_projection" ? (
                      <TableCell colSpan={4} className="py-2 text-right font-mono text-xs whitespace-nowrap">
                        {m.win_rate_pct != null ? (
                          <span>
                            Walk-Forward Bias Right:{" "}
                            <span className={accTone(m.win_rate_pct)}>{m.win_rate_pct.toFixed(1)}%</span> ({m.wins}/
                            {m.signals})
                          </span>
                        ) : (
                          "—"
                        )}
                      </TableCell>
                    ) : (
                      (["1y", "2y", "3y", "5y"] as const).map((wk) => {
                        const cell = m.windows?.[wk];
                        return (
                          <TableCell key={wk} className="py-2 text-right font-mono text-xs whitespace-nowrap">
                            {cell?.available && cell.win_rate_pct != null ? (
                              <>
                                <span className={accTone(cell.win_rate_pct)}>{cell.win_rate_pct.toFixed(0)}%</span>{" "}
                                <span className="text-[10px] text-muted-foreground">
                                  ({cell.wins}/{cell.signals})
                                </span>
                              </>
                            ) : (
                              <span className="text-muted-foreground text-[10px]" title={cell?.coverage_note || ""}>
                                N/A
                              </span>
                            )}
                          </TableCell>
                        );
                      })
                    )}
                    <TableCell className="py-2 text-right font-mono text-xs whitespace-nowrap">
                      {m.model_weight.toFixed(2)}x
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        </CardContent>
      </Card>

      {/* BOTTOM WORKSPACE ROW: FILTERABLE AUDIT LEDGER (LEFT) + LIVE TECHNICAL & GUARD SNAPSHOT (RIGHT) */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-3 items-start">
        <Card className="xl:col-span-8">
          <CardHeader className="px-3.5 pt-3 pb-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 flex-wrap">
              <Button
                type="button"
                size="sm"
                variant={effectiveLedgerTab === "signals" ? "default" : "outline"}
                className="h-7 text-xs"
                onClick={() => setLedgerTab("signals")}
              >
                {activeAuditModel?.name} Past Calls ({filteredLedger.length})
              </Button>
              {hasZzWfRows && (
                <Button
                  type="button"
                  size="sm"
                  variant={effectiveLedgerTab === "zigzag_wf" ? "default" : "outline"}
                  className="h-7 text-xs"
                  onClick={() => setLedgerTab("zigzag_wf")}
                >
                  ZigZag 20D Checkpoints ({zzWf?.rows?.length ?? 0})
                </Button>
              )}

              <div className="inline-flex items-center gap-1.5 rounded-md border bg-muted/40 px-2 py-0.5 text-xs">
                <label htmlFor="sim-shares-input" className="text-[11px] font-medium text-muted-foreground">
                  Shares:
                </label>
                <Input
                  id="sim-shares-input"
                  type="number"
                  min={1}
                  step={10}
                  value={sharesText}
                  onChange={(e) => setSharesText(e.target.value)}
                  className="h-6 w-20 px-1.5 text-xs font-mono text-right bg-background"
                />
              </div>
            </div>

            {effectiveLedgerTab === "signals" && (
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <Input
                  value={ledgerSearch}
                  onChange={(e) => setLedgerSearch(e.target.value)}
                  placeholder="Filter reason or date..."
                  className="h-7 w-40 text-xs"
                />
                <select
                  aria-label="Filter model"
                  value={activeAuditModelId}
                  onChange={(e) => {
                    setSelectedModelId(e.target.value);
                    setLedgerLimit(40);
                  }}
                  className="h-7 rounded border bg-background px-2 text-xs"
                >
                  {data.models
                    .filter((m) => m.id !== "zigzag_projection")
                    .map((m) => (
                      <option key={m.id} value={m.id}>
                        {m.name}
                      </option>
                    ))}
                </select>
                <select
                  aria-label="Filter side"
                  value={ledgerSide}
                  onChange={(e) => setLedgerSide(e.target.value as "ALL" | "BUY" | "SELL")}
                  className="h-7 rounded border bg-background px-2 text-xs"
                >
                  <option value="ALL">BUY &amp; SELL</option>
                  <option value="BUY">BUY</option>
                  <option value="SELL">SELL</option>
                </select>
                <select
                  aria-label="Filter outcome"
                  value={ledgerOutcome}
                  onChange={(e) => setLedgerOutcome(e.target.value as "ALL" | "WIN" | "LOSS")}
                  className="h-7 rounded border bg-background px-2 text-xs"
                >
                  <option value="ALL">All Results</option>
                  <option value="WIN">HIT Only</option>
                  <option value="LOSS">MISS Only</option>
                </select>
              </div>
            )}

            {effectiveLedgerTab === "zigzag_wf" && (
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <select
                  aria-label="Filter call type"
                  value={zzCallFilter}
                  onChange={(e) => {
                    setZzCallFilter(e.target.value as "ALL" | "BUY" | "AVOID" | "WAIT");
                    setZzLimit(40);
                  }}
                  className="h-7 rounded border bg-background px-2 text-xs"
                >
                  <option value="ALL">All Calls</option>
                  <option value="BUY">BUY / BUY DIP Only</option>
                  <option value="AVOID">AVOID Only</option>
                  <option value="WAIT">WAIT Only</option>
                </select>
                <select
                  aria-label="Filter bias match"
                  value={zzMatchFilter}
                  onChange={(e) => {
                    setZzMatchFilter(e.target.value as "ALL" | "HIT" | "MISS");
                    setZzLimit(40);
                  }}
                  className="h-7 rounded border bg-background px-2 text-xs"
                >
                  <option value="ALL">All Results</option>
                  <option value="HIT">HIT Only</option>
                  <option value="MISS">MISS Only</option>
                </select>
              </div>
            )}
          </div>
        </CardHeader>

        <CardContent className="px-3 pb-3 pt-0 space-y-2">
          {effectiveLedgerTab === "signals" ? (
            <>
              <div className="overflow-auto max-h-[430px]">
              <Table className="min-w-[760px]">
                <TableHeader className="sticky top-0 z-10 bg-card">
                  <TableRow>
                    <TableHead>
                      <button type="button" onClick={() => toggleLedgerSort("date")} className="inline-flex items-center gap-1 hover:text-foreground">
                        Date <ArrowDownUp className={`h-3 w-3 ${ledgerSort === "date" ? "text-primary" : "opacity-50"}`} />
                      </button>
                    </TableHead>
                    <TableHead>
                      <button type="button" onClick={() => toggleLedgerSort("signal")} className="inline-flex items-center gap-1 hover:text-foreground">
                        Signal <ArrowDownUp className={`h-3 w-3 ${ledgerSort === "signal" ? "text-primary" : "opacity-50"}`} />
                      </button>
                    </TableHead>
                    <TableHead className="text-right">
                      <button type="button" onClick={() => toggleLedgerSort("price")} className="inline-flex items-center gap-1 hover:text-foreground">
                        Price Then <ArrowDownUp className={`h-3 w-3 ${ledgerSort === "price" ? "text-primary" : "opacity-50"}`} />
                      </button>
                    </TableHead>
                    <TableHead className="text-right">
                      <button type="button" onClick={() => toggleLedgerSort("exit")} className="inline-flex items-center gap-1 hover:text-foreground">
                        Price {horizon}D Later <ArrowDownUp className={`h-3 w-3 ${ledgerSort === "exit" ? "text-primary" : "opacity-50"}`} />
                      </button>
                    </TableHead>
                    <TableHead className="text-right">
                      <button type="button" onClick={() => toggleLedgerSort("ret")} className="inline-flex items-center gap-1 hover:text-foreground">
                        Move <ArrowDownUp className={`h-3 w-3 ${ledgerSort === "ret" ? "text-primary" : "opacity-50"}`} />
                      </button>
                    </TableHead>
                    <TableHead className="text-right">
                      <button type="button" onClick={() => toggleLedgerSort("pnl")} className="inline-flex items-center gap-1 hover:text-foreground">
                        P&amp;L ({simShares} sh) <ArrowDownUp className={`h-3 w-3 ${ledgerSort === "pnl" ? "text-primary" : "opacity-50"}`} />
                      </button>
                    </TableHead>
                    <TableHead className="text-right">
                      <button type="button" onClick={() => toggleLedgerSort("outcome")} className="inline-flex items-center gap-1 hover:text-foreground">
                        Outcome <ArrowDownUp className={`h-3 w-3 ${ledgerSort === "outcome" ? "text-primary" : "opacity-50"}`} />
                      </button>
                    </TableHead>
                    <TableHead>Why Triggered (Causal)</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {filteredLedger.slice(0, ledgerLimit).map((r, i) => {
                    const retPct = r[retKey];
                    const pnlInr =
                      retPct != null && Number.isFinite(retPct)
                        ? (retPct / 100) * r.entry_price * simShares
                        : null;
                    return (
                    <TableRow key={`${r.date}-${i}`}>
                      <TableCell className="font-mono text-xs whitespace-nowrap">{r.date}</TableCell>
                      <TableCell>
                        <Badge
                          variant="outline"
                          className={`font-mono text-[10px] ${
                            r.signal === "BUY" ? "border-emerald-500/50 text-emerald-500" : "border-rose-500/50 text-rose-500"
                          }`}
                        >
                          {r.signal}
                        </Badge>
                      </TableCell>
                      <TableCell className="text-right font-mono text-xs">₹{r.entry_price}</TableCell>
                      <TableCell className="text-right font-mono text-xs">
                        {r[exitKey] != null ? `₹${r[exitKey]}` : "Open"}
                      </TableCell>
                      <TableCell
                        className={`text-right font-mono text-xs font-semibold ${
                          (retPct ?? 0) > 0
                            ? "text-emerald-500"
                            : (retPct ?? 0) < 0
                              ? "text-rose-500"
                              : "text-muted-foreground"
                        }`}
                      >
                        {fmtPct(retPct)}
                      </TableCell>
                      <TableCell
                        className={`text-right font-mono text-xs font-semibold whitespace-nowrap ${
                          (pnlInr ?? 0) > 0
                            ? "text-emerald-500"
                            : (pnlInr ?? 0) < 0
                              ? "text-rose-500"
                              : "text-muted-foreground"
                        }`}
                      >
                        {pnlInr != null ? fmtSignedInr(pnlInr) : "—"}
                      </TableCell>
                      <TableCell className="text-right whitespace-nowrap">
                        {r.outcome === "WIN" ? (
                          <span className="inline-flex items-center gap-1 text-xs font-mono text-emerald-500 font-semibold">
                            <CheckCircle2 className="h-3.5 w-3.5" /> HIT
                          </span>
                        ) : r.outcome === "LOSS" ? (
                          <span className="inline-flex items-center gap-1 text-xs font-mono text-rose-500 font-semibold">
                            <XCircle className="h-3.5 w-3.5" /> MISS
                          </span>
                        ) : (
                          <span className="text-xs font-mono text-muted-foreground">OPEN</span>
                        )}
                      </TableCell>
                      <TableCell className="text-xs text-muted-foreground whitespace-normal min-w-[200px]">{r.detail}</TableCell>
                    </TableRow>
                    );
                  })}
                  {filteredLedger.length === 0 && (
                    <TableRow>
                      <TableCell colSpan={8} className="text-center py-8 text-xs text-muted-foreground">
                        No past signals match these filters. Try switching models or expanding to 2Y / 5Y.
                      </TableCell>
                    </TableRow>
                  )}
                </TableBody>
              </Table>
              </div>

              {filteredLedger.length > ledgerLimit && (
                <div className="pt-2 flex justify-center">
                  <Button type="button" variant="outline" size="sm" onClick={() => setLedgerLimit((v) => v + 40)}>
                    Show More ({filteredLedger.length - ledgerLimit} remaining)
                  </Button>
                </div>
              )}
            </>
          ) : (
            <div className="space-y-2">
              <div className="rounded-lg border bg-muted/30 px-3 py-2 flex flex-wrap items-center justify-between gap-2 text-xs">
                <div className="flex flex-wrap items-center gap-3">
                  <span>
                    <strong className="text-foreground">BUY Calls ({zzSummary.buyCount}):</strong>{" "}
                    <span className="font-mono">{zzSummary.buyWins}/{zzSummary.buyCount} profitable</span>{" "}
                    <span className={`font-mono font-bold ${zzSummary.buyPnl >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
                      ({fmtSignedInr(zzSummary.buyPnl)} for {simShares} sh)
                    </span>
                  </span>
                  <span className="text-muted-foreground">|</span>
                  <span>
                    <strong className="text-foreground">AVOID Calls ({zzSummary.avoidCount}):</strong>{" "}
                    <span className={`font-mono font-semibold ${zzSummary.avoidSaved >= 0 ? "text-emerald-500" : "text-amber-500"}`}>
                      {zzSummary.avoidSaved >= 0
                        ? `Saved ₹${Math.round(zzSummary.avoidSaved).toLocaleString("en-IN")} loss`
                        : `Missed ₹${Math.round(Math.abs(zzSummary.avoidSaved)).toLocaleString("en-IN")} gain`}
                    </span>
                  </span>
                </div>
                <span className="text-[11px] text-muted-foreground">
                  BUY enters at Date Price and sells at Pred Top (if hit first) or 20D Close. AVOID / WAIT stays in cash.
                </span>
              </div>

              <div className="overflow-auto max-h-[430px]">
              <Table className="min-w-[760px]">
                <TableHeader className="sticky top-0 z-10 bg-card">
                  <TableRow>
                    <TableHead>
                      <button type="button" onClick={() => toggleZzSort("date")} className="inline-flex items-center gap-1 hover:text-foreground">
                        Date <ArrowDownUp className={`h-3 w-3 ${zzSort === "date" ? "text-primary" : "opacity-50"}`} />
                      </button>
                    </TableHead>
                    <TableHead>
                      <button type="button" onClick={() => toggleZzSort("call")} className="inline-flex items-center gap-1 hover:text-foreground">
                        Call <ArrowDownUp className={`h-3 w-3 ${zzSort === "call" ? "text-primary" : "opacity-50"}`} />
                      </button>
                    </TableHead>
                    <TableHead className="text-right">
                      <button type="button" onClick={() => toggleZzSort("bought")} className="inline-flex items-center gap-1 hover:text-foreground">
                        Bought Rate <ArrowDownUp className={`h-3 w-3 ${zzSort === "bought" ? "text-primary" : "opacity-50"}`} />
                      </button>
                    </TableHead>
                    <TableHead className="text-right">
                      <button type="button" onClick={() => toggleZzSort("sold")} className="inline-flex items-center gap-1 hover:text-foreground">
                        Sold / 20D Rate <ArrowDownUp className={`h-3 w-3 ${zzSort === "sold" ? "text-primary" : "opacity-50"}`} />
                      </button>
                    </TableHead>
                    <TableHead className="text-right">
                      <button type="button" onClick={() => toggleZzSort("pnl")} className="inline-flex items-center gap-1 hover:text-foreground">
                        Profit / Loss ({simShares} sh) <ArrowDownUp className={`h-3 w-3 ${zzSort === "pnl" ? "text-primary" : "opacity-50"}`} />
                      </button>
                    </TableHead>
                    <TableHead className="text-right">
                      <button type="button" onClick={() => toggleZzSort("ret")} className="inline-flex items-center gap-1 hover:text-foreground">
                        Pred vs Actual (20D Move) <ArrowDownUp className={`h-3 w-3 ${zzSort === "ret" ? "text-primary" : "opacity-50"}`} />
                      </button>
                    </TableHead>
                    <TableHead className="text-right">
                      <button type="button" onClick={() => toggleZzSort("match")} className="inline-flex items-center gap-1 hover:text-foreground">
                        Bias Match <ArrowDownUp className={`h-3 w-3 ${zzSort === "match" ? "text-primary" : "opacity-50"}`} />
                      </button>
                    </TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {filteredSortedZigZag.slice(0, zzLimit).map(({ row, ev }, idx) => (
                      <TableRow key={`${row.date}-${idx}`}>
                        <TableCell className="font-mono text-xs whitespace-nowrap">{row.date}</TableCell>
                        <TableCell className="whitespace-nowrap">
                          <Badge
                            variant="outline"
                            className={`font-mono text-[10px] ${
                              ev.isBuy
                                ? "border-emerald-500/50 bg-emerald-500/10 text-emerald-600 dark:text-emerald-400"
                                : ev.isAvoid
                                  ? "border-amber-500/50 bg-amber-500/10 text-amber-600 dark:text-amber-400"
                                  : "border-border text-muted-foreground"
                            }`}
                          >
                            {ev.actionLabel}
                          </Badge>
                          <div className="text-[10px] text-muted-foreground mt-0.5">{ev.biasLabel}</div>
                        </TableCell>
                        <TableCell className="text-right font-mono text-xs whitespace-nowrap">
                          {ev.boughtRate != null ? (
                            <span className="font-semibold text-foreground">{fmtRate(ev.boughtRate)}</span>
                          ) : (
                            <span className="text-muted-foreground">No Buy ({fmtRate(row.price)})</span>
                          )}
                        </TableCell>
                        <TableCell className="text-right font-mono text-xs whitespace-nowrap">
                          <div className={ev.isBuy ? "font-semibold text-foreground" : "text-muted-foreground"}>
                            {fmtRate(ev.soldRate)}
                          </div>
                          <div className="text-[10px] text-muted-foreground">{ev.exitNote}</div>
                        </TableCell>
                        <TableCell className="text-right font-mono text-xs whitespace-nowrap">
                          {ev.isBuy && ev.pnlInr != null ? (
                            <div>
                              <div className={`font-bold ${ev.pnlInr >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
                                {fmtSignedInr(ev.pnlInr)}
                              </div>
                              <div className="text-[10px] text-muted-foreground">{fmtPct(ev.retPct)}</div>
                            </div>
                          ) : ev.isAvoid && ev.savedInr != null ? (
                            <div>
                              <div className={ev.savedInr >= 0 ? "text-emerald-600 dark:text-emerald-400 font-medium" : "text-amber-500 font-medium"}>
                                {ev.savedInr >= 0
                                  ? `Saved ₹${Math.round(ev.savedInr).toLocaleString("en-IN")}`
                                  : `Missed ₹${Math.round(Math.abs(ev.savedInr)).toLocaleString("en-IN")}`}
                              </div>
                              <div className="text-[10px] text-muted-foreground">20D move {fmtPct(row.actual_ret_20d_pct)}</div>
                            </div>
                          ) : (
                            <div>
                              <span className="text-muted-foreground">Cash (₹0)</span>
                              <div className="text-[10px] text-muted-foreground">20D {fmtPct(row.actual_ret_20d_pct)}</div>
                            </div>
                          )}
                        </TableCell>
                        <TableCell className="text-right font-mono text-[11px] text-muted-foreground whitespace-nowrap">
                          <div>Pred ₹{row.pred_bottom}–₹{row.pred_top}</div>
                          <div>Act ₹{row.actual_low_20d}–₹{row.actual_high_20d}</div>
                        </TableCell>
                        <TableCell className="text-right font-mono text-xs whitespace-nowrap">
                          {row.bias_matched ? (
                            <span className="text-emerald-500 font-semibold">HIT</span>
                          ) : (
                            <span className="text-rose-500 font-semibold">MISS</span>
                          )}
                        </TableCell>
                      </TableRow>
                  ))}
                  {filteredSortedZigZag.length === 0 && (
                    <TableRow>
                      <TableCell colSpan={7} className="text-center py-8 text-xs text-muted-foreground">
                        No ZigZag checkpoints match these filters.
                      </TableCell>
                    </TableRow>
                  )}
                </TableBody>
              </Table>
              </div>

              {filteredSortedZigZag.length > zzLimit && (
                <div className="pt-2 flex justify-center">
                  <Button type="button" variant="outline" size="sm" onClick={() => setZzLimit((v) => v + 40)}>
                    Show More ({filteredSortedZigZag.length - zzLimit} remaining)
                  </Button>
                </div>
              )}
            </div>
          )}
        </CardContent>
      </Card>

        {/* RIGHT RAIL: TECHNICAL INDICATORS, 8-LAYER GUARD & LIGHTGBM SNAPSHOT */}
        <Card className="xl:col-span-4">
          <CardHeader className="px-3.5 pt-3 pb-2">
            <CardTitle className="text-sm font-semibold flex flex-wrap items-center justify-between gap-2">
              <span className="flex items-center gap-1.5">
                <ShieldCheck className="h-4 w-4 text-primary" />
                Technicals, Guard &amp; Horizon Odds
              </span>
              {tech?.trend_bias && (
                <Badge variant="outline" className="font-mono text-[10px]">
                  {tech.trend_bias}
                </Badge>
              )}
            </CardTitle>
          </CardHeader>
          <CardContent className="px-3.5 pb-3.5 pt-0 space-y-2.5 text-xs">
            <div className="grid grid-cols-2 gap-2 font-mono">
              <div className="rounded border p-2 bg-muted/25">
                <div className="text-[10px] font-sans text-muted-foreground">Tech Score / RSI(14)</div>
                <div className="font-semibold">
                  {tech?.score != null ? `${tech.score}/100` : "—"} · RSI {tech?.rsi?.value != null ? tech.rsi.value.toFixed(1) : "—"}
                </div>
              </div>
              <div className="rounded border p-2 bg-muted/25">
                <div className="text-[10px] font-sans text-muted-foreground">MACD / Supertrend</div>
                <div className="font-semibold truncate">
                  {tech?.macd?.signal || "—"} · {tech?.supertrend?.signal || "—"}
                </div>
              </div>
              <div className="rounded border p-2 bg-muted/25">
                <div className="text-[10px] font-sans text-muted-foreground">Support / Resistance</div>
                <div className="font-semibold">
                  <span className="text-emerald-500">₹{tech?.sr?.support ?? "—"}</span> /{" "}
                  <span className="text-rose-500">₹{tech?.sr?.resistance ?? "—"}</span>
                </div>
              </div>
              <div className="rounded border p-2 bg-muted/25">
                <div className="text-[10px] font-sans text-muted-foreground">ADX Trend / 2-ATR T1</div>
                <div className="font-semibold">
                  ADX {tech?.adx?.value != null ? tech.adx.value.toFixed(1) : "—"} · T1 ₹{tradePlan?.target_1 ?? "—"}
                </div>
              </div>
            </div>

            {guardDec && (
              <div className="rounded border border-primary/20 bg-primary/5 p-2.5 space-y-1">
                <div className="flex flex-wrap items-center justify-between gap-1 font-semibold">
                  <span className="flex items-center gap-1">
                    <Target className="h-3.5 w-3.5 text-primary" />
                    8-Layer Guard: {guardDec.action || "ALLOW"}
                  </span>
                  {(guardDec.layer_label || guardDec.layer) && (
                    <span className="font-mono text-[10px] text-muted-foreground">
                      {guardDec.layer_label || guardDec.layer?.replaceAll("_", " ")}
                    </span>
                  )}
                </div>
                {guardDec.reason && <p className="text-[11px] text-muted-foreground leading-snug">{guardDec.reason}</p>}
              </div>
            )}

            {sfHorizons && (
              <div className="space-y-1.5 pt-1 border-t border-border/60">
                <div className="text-[11px] font-semibold text-muted-foreground">LightGBM v2 Horizon Probabilities</div>
                {(["d5", "d10", "d20"] as const).map((k) => {
                  const row = sfHorizons[k];
                  if (!row || row.prob_up == null) return null;
                  const lbl = k === "d5" ? "5D" : k === "d10" ? "10D" : "20D";
                  return (
                    <div key={k} className="space-y-0.5 font-mono text-[11px]">
                      <div className="flex justify-between">
                        <span>{lbl} UP {row.prob_up}%</span>
                        <span className="text-muted-foreground">
                          Med {(row.expected_median_pct ?? 0) >= 0 ? "+" : ""}
                          {row.expected_median_pct ?? 0}%
                        </span>
                      </div>
                      <div className="h-1.5 w-full rounded-full bg-rose-500/30 overflow-hidden">
                        <div className="h-full bg-emerald-500" style={{ width: `${Math.min(100, Math.max(0, row.prob_up))}%` }} />
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </CardContent>
        </Card>
      </div>

      <PositionSizeCalculator
        open={sizeOpen}
        onClose={() => setSizeOpen(false)}
        ticker={data.symbol}
        defaultEntry={data.price}
        defaultSL={tradePlan?.sl_2atr}
        defaultTarget={tradePlan?.target_1}
      />
    </div>
  );
}
