"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import {
  getQuantPlaybookAllTrades,
  getQuantPlaybookBuilder,
  getQuantPlaybookOverview,
  getQuantPlaybookTrades,
  getScannerUniverses,
  openPaperTrade,
  type PortfolioBuilderRow,
  type QuantPlaybookAllTradesResponse,
  type QuantPlaybookBuilderResponse,
  type QuantPlaybookFilterParams,
  type QuantPlaybookResponse,
  type QuantPlaybookSignal,
  type QuantPlaybookStrategy,
  type QuantPlaybookTradesResponse,
} from "@/lib/api";
import { SweetSpotPanel } from "@/components/quant-playbook/SweetSpotPanel";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { errorMessage } from "@/lib/utils";
import { toast } from "sonner";
import {
  ArrowRight,
  BookOpen,
  CheckCircle2,
  Download,
  FlaskConical,
  Loader2,
  Radar,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  TrendingUp,
} from "lucide-react";

function MiniCurve({
  curve,
  benchmark,
  height = 56,
}: {
  curve: { d: string; v: number }[];
  benchmark?: { d: string; v: number }[];
  height?: number;
}) {
  if (!curve || curve.length < 2) {
    return (
      <div className="flex items-center justify-center rounded border border-dashed border-border/60 text-[11px] text-muted-foreground" style={{ height }}>
        No equity curve (tool / skipped)
      </div>
    );
  }
  const vals = curve.map((p) => p.v);
  const bVals = benchmark && benchmark.length >= 2 ? benchmark.map((p) => p.v) : [];
  const all = [...vals, ...bVals];
  const minV = Math.min(...all);
  const maxV = Math.max(...all);
  const span = Math.max(1e-6, maxV - minV);
  const w = 220;
  const toPts = (arr: number[]) =>
    arr
      .map((v, i) => {
        const x = (i / Math.max(1, arr.length - 1)) * w;
        const y = height - 4 - ((v - minV) / span) * (height - 8);
        return `${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(" ");
  const positive = vals[vals.length - 1] >= vals[0];
  return (
    <svg viewBox={`0 0 ${w} ${height}`} className="w-full overflow-visible" style={{ height }}>
      {bVals.length >= 2 && (
        <polyline
          fill="none"
          stroke="currentColor"
          strokeOpacity="0.28"
          strokeWidth="1.2"
          strokeDasharray="3 3"
          points={toPts(bVals)}
        />
      )}
      <polyline
        fill="none"
        stroke={positive ? "#10b981" : "#f43f5e"}
        strokeWidth="2"
        strokeLinejoin="round"
        strokeLinecap="round"
        points={toPts(vals)}
      />
    </svg>
  );
}

function SignalPill({ signal }: { signal: string }) {
  const s = signal.toUpperCase();
  if (s === "STRONG BUY") {
    return <Badge className="bg-emerald-500/20 text-emerald-300 border-emerald-500/40 font-semibold">STRONG BUY</Badge>;
  }
  if (s === "BUY") {
    return <Badge className="bg-emerald-500/10 text-emerald-400 border-emerald-500/30">BUY</Badge>;
  }
  if (s === "STRONG SELL") {
    return <Badge className="bg-rose-500/20 text-rose-300 border-rose-500/40 font-semibold">STRONG SELL</Badge>;
  }
  if (s === "SELL") {
    return <Badge className="bg-rose-500/10 text-rose-400 border-rose-500/30">SELL</Badge>;
  }
  return <Badge variant="outline" className="text-muted-foreground">HOLD</Badge>;
}

function StatusChip({ status }: { status: QuantPlaybookStrategy["status"] }) {
  if (status === "LIVE_CNC") return <Badge className="bg-sky-500/15 text-sky-300 border-sky-500/30 text-[10px]">LIVE CNC</Badge>;
  if (status === "SIZING_TOOL") return <Badge className="bg-amber-500/15 text-amber-300 border-amber-500/30 text-[10px]">SIZING TOOL</Badge>;
  if (status === "RESEARCH") return <Badge className="bg-violet-500/15 text-violet-300 border-violet-500/30 text-[10px]">RESEARCH</Badge>;
  return <Badge variant="outline" className="text-muted-foreground text-[10px]">SKIPPED</Badge>;
}

export default function QuantPlaybookPage() {
  const [data, setData] = useState<QuantPlaybookResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [statusFilter, setStatusFilter] = useState<"ALL" | "LIVE_CNC" | "NON_LIVE">("ALL");
  const [sigFilter, setSigFilter] = useState<"ALL" | "STRONG BUY" | "BUY">("ALL");
  const [selectedStrat, setSelectedStrat] = useState<QuantPlaybookStrategy | null>(null);
  const [attrTab, setAttrTab] = useState<"symbols" | "trades" | "rebal" | "ledger">("ledger");
  const [buyingKey, setBuyingKey] = useState<string | null>(null);
  const [slotInr, setSlotInr] = useState<number>(50000);
  const [ledger, setLedger] = useState<QuantPlaybookTradesResponse | null>(null);
  const [ledgerLoading, setLedgerLoading] = useState(false);
  const [ledgerQuery, setLedgerQuery] = useState("");
  const [ledgerFilter, setLedgerFilter] = useState<"ALL" | "WIN" | "LOSS" | "OPEN">("ALL");
  const [ledgerPage, setLedgerPage] = useState(1);

  // Page view mode: 14-strategy arena vs Capital Plan (X) & Keep/Remove CSV Cleanup
  const [pageTab, setPageTab] = useState<"arena" | "builder">("arena");
  const [initCapText, setInitCapText] = useState("200000");
  const [maxPos, setMaxPos] = useState<number>(10);
  const [weighting, setWeighting] = useState<"equal" | "score_weighted">("score_weighted");
  const [builderData, setBuilderData] = useState<QuantPlaybookBuilderResponse | null>(null);
  const [builderLoading, setBuilderLoading] = useState(false);
  const [cleanupBucket, setCleanupBucket] = useState<"KEEP" | "WATCH" | "REMOVE">("KEEP");
  const [cleanupQuery, setCleanupQuery] = useState("");
  const [builderStratKey, setBuilderStratKey] = useState<string>("residual_mom");
  const [builderTradesSym, setBuilderTradesSym] = useState<string>("");
  const [builderTrades, setBuilderTrades] = useState<QuantPlaybookTradesResponse | null>(null);
  const [builderTradesLoading, setBuilderTradesLoading] = useState(false);
  const [allStratData, setAllStratData] = useState<QuantPlaybookAllTradesResponse | null>(null);
  const [allStratLoading, setAllStratLoading] = useState(false);
  const [allCsvExporting, setAllCsvExporting] = useState(false);

  // Universe / CSV & Price slicer state
  const [universeSlug, setUniverseSlug] = useState<string>("all_csv_sectors");
  const [savedUniverses, setSavedUniverses] = useState<{ slug: string; name: string; count?: number }[]>([]);
  const [customCsvMode, setCustomCsvMode] = useState(false);
  const [customCsvText, setCustomCsvText] = useState("");
  const [minPriceText, setMinPriceText] = useState("");
  const [maxPriceText, setMaxPriceText] = useState("");
  const [appliedFilters, setAppliedFilters] = useState<QuantPlaybookFilterParams>({
    universe: "all_csv_sectors",
  });

  const loadBuilderTrades = useCallback(
    async (opts?: { strat?: string; sym?: string; slot?: number }) => {
      const strat = opts?.strat ?? builderStratKey;
      const slot = opts?.slot ?? Math.max(5000, Math.round((Number(initCapText) || 200000) / Math.max(1, maxPos)));
      if (opts?.sym !== undefined) setBuilderTradesSym(opts.sym);
      setBuilderTradesLoading(true);
      try {
        const res = await getQuantPlaybookTrades(strat, slot, appliedFilters);
        setBuilderTrades(res);
      } catch (e) {
        toast.error(errorMessage(e, "Failed to load individual trades"));
      } finally {
        setBuilderTradesLoading(false);
      }
    },
    [appliedFilters, builderStratKey, initCapText, maxPos],
  );

  const filteredBuilderTrades = useMemo(() => {
    const rows = builderTrades?.trades || [];
    const q = builderTradesSym.trim().toUpperCase();
    return q ? rows.filter((r) => r.symbol.toUpperCase() === q) : rows;
  }, [builderTrades, builderTradesSym]);

  const builderTradesTotals = useMemo(() => {
    let profit = 0;
    let loss = 0;
    let cost = 0;
    let wins = 0;
    for (const r of filteredBuilderTrades) {
      cost += r.cost_inr;
      if (r.net_pnl_inr >= 0) {
        profit += r.net_pnl_inr;
        wins += 1;
      } else {
        loss += Math.abs(r.net_pnl_inr);
      }
    }
    return {
      count: filteredBuilderTrades.length,
      wins,
      losses: filteredBuilderTrades.length - wins,
      profit,
      loss,
      cost,
      net: profit - loss,
    };
  }, [filteredBuilderTrades]);

  const exportBuilderTradesCsv = () => {
    if (!builderTrades || filteredBuilderTrades.length === 0) {
      toast.error("Load individual trades first");
      return;
    }
    const header = "ID,Symbol,Strategy,SignalDate,BuyDate,BuyPrice,SellDate,SellPrice,Qty,InvestedINR,ExitValueINR,CostINR,NetPnLINR,NetPnLPct,Status";
    const lines = filteredBuilderTrades.map((r) =>
      [r.id, r.symbol, builderTrades.strategy_key, r.signal_date, r.buy_date, r.buy_price, r.sell_date, r.sell_price, r.qty, r.invested_inr, r.exit_value_inr, r.cost_inr, r.net_pnl_inr, r.net_pnl_pct, r.status].join(","),
    );
    const blob = new Blob([[header, ...lines].join("\n")], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    const symPart = builderTradesSym ? `_${builderTradesSym}` : "_all";
    a.href = url;
    a.download = `individual_trades_${builderTrades.strategy_key}${symPart}_${Math.round(builderTrades.slot_inr)}.csv`;
    a.click();
    URL.revokeObjectURL(url);
    toast.success(`Exported ${filteredBuilderTrades.length} trades to CSV`);
  };

  const loadAllStrategiesRank = useCallback(async () => {
    const slot = Math.max(5000, Math.round((Number(initCapText) || 200000) / Math.max(1, maxPos)));
    setAllStratLoading(true);
    try {
      const res = await getQuantPlaybookAllTrades(slot, appliedFilters);
      setAllStratData(res);
    } catch (e) {
      toast.error(errorMessage(e, "Failed to compare all 9 strategies"));
    } finally {
      setAllStratLoading(false);
    }
  }, [appliedFilters, initCapText, maxPos]);

  const exportAllStrategiesCsv = async () => {
    const slot = Math.max(5000, Math.round((Number(initCapText) || 200000) / Math.max(1, maxPos)));
    setAllCsvExporting(true);
    try {
      const res = await getQuantPlaybookAllTrades(slot, { ...appliedFilters, include_trades: true });
      setAllStratData(res);
      if (!res.trades || res.trades.length === 0) {
        toast.error("No trades returned to export");
        return;
      }
      const header = "StrategyKey,StrategyName,TradeID,Symbol,SignalDate,BuyDate,BuyPrice,SellDate,SellPrice,Qty,InvestedINR,ExitValueINR,CostINR,NetPnLINR,NetPnLPct,Status";
      const lines = res.trades.map((r) =>
        [
          r.strategy_key,
          `"${r.strategy_name}"`,
          r.id,
          r.symbol,
          r.signal_date,
          r.buy_date,
          r.buy_price,
          r.sell_date,
          r.sell_price,
          r.qty,
          r.invested_inr,
          r.exit_value_inr,
          r.cost_inr,
          r.net_pnl_inr,
          r.net_pnl_pct,
          r.status,
        ].join(","),
      );
      const blob = new Blob([[header, ...lines].join("\n")], { type: "text/csv;charset=utf-8;" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `all_9_strategies_trades_${slot}.csv`;
      a.click();
      URL.revokeObjectURL(url);
      toast.success(`Exported ${res.trades.length.toLocaleString("en-IN")} trades from all 9 strategies`);
    } catch (e) {
      toast.error(errorMessage(e, "Failed to export all-strategies CSV"));
    } finally {
      setAllCsvExporting(false);
    }
  };

  useEffect(() => {
    getScannerUniverses()
      .then((res) => {
        const raw = (res as { universes?: Record<string, unknown> | unknown[] })?.universes;
        const list: { slug: string; name: string; count?: number }[] = [];
        if (Array.isArray(raw)) {
          for (const item of raw as { key?: string; slug?: string; name?: string; label?: string; count?: number; ticker_count?: number }[]) {
            const slug = String(item.slug || item.key || "");
            if (!slug || ["all_csv_sectors", "nifty50", "nifty100", "bse250"].includes(slug)) continue;
            list.push({ slug, name: String(item.name || item.label || slug), count: item.count ?? item.ticker_count });
          }
        }
        setSavedUniverses(list);
      })
      .catch(() => {});
  }, []);

  const load = useCallback(async (force = false, nextFilters?: QuantPlaybookFilterParams) => {
    const filters = nextFilters || appliedFilters;
    if (force) setRefreshing(true);
    else setLoading(true);
    setError(null);
    try {
      const res = await getQuantPlaybookOverview({ ...filters, force_refresh: force });
      setData(res);
      if (res.ok === false && res.error) setError(res.error);
      setSelectedStrat((prev) => {
        if (!prev) {
          return res.strategies?.find((s) => s.key === "residual_mom") || res.strategies?.[0] || null;
        }
        return res.strategies?.find((s) => s.key === prev.key) || res.strategies?.[0] || null;
      });
    } catch (e) {
      setError(errorMessage(e, "Failed to load Quant Playbook"));
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, [appliedFilters]);

  const applyFilters = (override?: { universe?: string; min?: string; max?: string; custom?: string }) => {
    const u = override?.universe ?? universeSlug;
    const minStr = override?.min ?? minPriceText;
    const maxStr = override?.max ?? maxPriceText;
    const csvStr = override?.custom ?? customCsvText;
    const minVal = minStr.trim() ? Number(minStr) : null;
    const maxVal = maxStr.trim() ? Number(maxStr) : null;
    if (minVal !== null && (!Number.isFinite(minVal) || minVal < 0)) {
      toast.error("Invalid Min ₹ price");
      return;
    }
    if (maxVal !== null && (!Number.isFinite(maxVal) || maxVal < 0)) {
      toast.error("Invalid Max ₹ price");
      return;
    }
    if (minVal !== null && maxVal !== null && minVal > maxVal) {
      toast.error("Min ₹ cannot be greater than Max ₹");
      return;
    }
    const next: QuantPlaybookFilterParams = {
      universe: u === "custom_csv" ? "all_csv_sectors" : u,
      custom_symbols: u === "custom_csv" ? csvStr : undefined,
      min_price: minVal && minVal > 0 ? minVal : null,
      max_price: maxVal && maxVal > 0 ? maxVal : null,
    };
    setAppliedFilters(next);
    load(false, next);
  };

  const handleCsvUpload = async (file: File | undefined) => {
    if (!file) return;
    const txt = await file.text();
    setCustomCsvText(txt);
    setUniverseSlug("custom_csv");
    setCustomCsvMode(true);
    toast.success(`Loaded ${file.name} — click Apply Filters`);
  };

  useEffect(() => {
    load(false, { universe: "all_csv_sectors" });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (loading || pageTab !== "arena" || !selectedStrat || !selectedStrat.attribution || attrTab !== "ledger") return;
    let active = true;
    setLedgerLoading(true);
    getQuantPlaybookTrades(selectedStrat.key, slotInr, appliedFilters)
      .then((res) => {
        if (!active) return;
        setLedger(res);
        setLedgerPage(1);
      })
      .catch((e) => {
        if (!active) return;
        toast.error(errorMessage(e, "Failed to load fixed-slot trade ledger"));
      })
      .finally(() => {
        if (active) setLedgerLoading(false);
      });
    return () => {
      active = false;
    };
  }, [loading, pageTab, selectedStrat, slotInr, attrTab, appliedFilters]);

  const filteredLedger = useMemo(() => {
    const rows = ledger?.trades || [];
    const q = ledgerQuery.trim().toUpperCase();
    return rows.filter((r) => {
      if (q && !r.symbol.toUpperCase().includes(q)) return false;
      if (ledgerFilter === "WIN") return r.net_pnl_inr >= 0;
      if (ledgerFilter === "LOSS") return r.net_pnl_inr < 0;
      if (ledgerFilter === "OPEN") return r.status === "OPEN";
      return true;
    });
  }, [ledger, ledgerQuery, ledgerFilter]);

  const exportLedgerCsv = () => {
    if (!ledger || filteredLedger.length === 0) return;
    const header = "ID,Symbol,SignalDate,BuyDate,BuyPrice,SellDate,SellPrice,Qty,InvestedINR,ExitValueINR,CostINR,NetPnLINR,NetPnLPct,Status";
    const lines = filteredLedger.map((r) =>
      [r.id, r.symbol, r.signal_date, r.buy_date, r.buy_price, r.sell_date, r.sell_price, r.qty, r.invested_inr, r.exit_value_inr, r.cost_inr, r.net_pnl_inr, r.net_pnl_pct, r.status].join(","),
    );
    const blob = new Blob([[header, ...lines].join("\n")], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${ledger.strategy_key}_trades_${ledger.slot_inr}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const loadBuilder = useCallback(
    async (opts?: { cap?: number; pos?: number; weight?: "equal" | "score_weighted"; filters?: QuantPlaybookFilterParams }) => {
      const capVal = opts?.cap ?? (Number(initCapText) || 200000);
      if (!Number.isFinite(capVal) || capVal < 10000) {
        toast.error("Enter an initial capital of at least ₹10,000");
        return;
      }
      setBuilderLoading(true);
      try {
        const res = await getQuantPlaybookBuilder({
          ...(opts?.filters || appliedFilters),
          initial_capital: capVal,
          max_positions: opts?.pos ?? maxPos,
          weighting: opts?.weight ?? weighting,
        });
        setBuilderData(res);
        if (res.ok === false && res.error) toast.error(res.error);
      } catch (e) {
        toast.error(errorMessage(e, "Failed to build capital allocation plan"));
      } finally {
        setBuilderLoading(false);
      }
    },
    [appliedFilters, initCapText, maxPos, weighting],
  );

  useEffect(() => {
    if (pageTab === "builder") {
      loadBuilder();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pageTab, appliedFilters]);

  const cleanupRows = useMemo(() => {
    if (!builderData) return [];
    const base =
      cleanupBucket === "KEEP"
        ? builderData.keep
        : cleanupBucket === "WATCH"
        ? builderData.watch
        : builderData.remove;
    const q = cleanupQuery.trim().toUpperCase();
    return q ? base.filter((r) => r.symbol.toUpperCase().includes(q) || r.sector.toUpperCase().includes(q)) : base;
  }, [builderData, cleanupBucket, cleanupQuery]);

  const downloadKeepCsv = () => {
    if (!builderData || builderData.keep.length === 0) {
      toast.error("No KEEP symbols to export");
      return;
    }
    const header = "Symbol,Sector,Price,Score,VotesOutOf6,Ret1Y_Pct,Sharpe1Y,MaxDD1Y_Pct,ADV_Cr,Reason";
    const lines = builderData.keep.map((r) =>
      [r.symbol, `"${r.sector}"`, r.price, r.composite_score, r.strategy_votes, r.ret_1y_pct, r.sharpe_1y, r.max_dd_1y_pct, r.adv_cr, `"${r.reason}"`].join(","),
    );
    const blob = new Blob([[header, ...lines].join("\n")], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `keep_symbols_${builderData.universe}.csv`;
    a.click();
    URL.revokeObjectURL(url);
    toast.success(`Downloaded ${builderData.keep.length} KEEP symbols CSV`);
  };

  const applyKeepOnlyToPlaybook = () => {
    if (!builderData || builderData.keep.length === 0) return;
    const syms = builderData.keep.map((r) => r.symbol).join(", ");
    setCustomCsvText(syms);
    setUniverseSlug("custom_csv");
    setCustomCsvMode(true);
    const next: QuantPlaybookFilterParams = {
      universe: "all_csv_sectors",
      custom_symbols: syms,
      min_price: appliedFilters.min_price,
      max_price: appliedFilters.max_price,
    };
    setAppliedFilters(next);
    setPageTab("arena");
    load(false, next);
    toast.success(`Re-running Playbook on ${builderData.keep.length} KEEP symbols only`);
  };

  const handleBuilderPaperBuy = async (row: PortfolioBuilderRow) => {
    const rk = `builder:${row.symbol}`;
    setBuyingKey(rk);
    try {
      const res = (await openPaperTrade({
        ticker: row.symbol,
        source: "quant_playbook_plan",
        strategy: "Capital Plan (Playbook Consensus)",
        signal: row.composite_score >= 75 ? "STRONG BUY" : "BUY",
        timeframe: "1d",
        quantity: row.qty || 1,
        capital_inr: row.allocated_inr || Math.round(row.price * (row.qty || 1)),
        stop_loss: row.stop_loss,
        target_1: row.target_1,
        notes: `${row.strategy_votes}/6 strategies · Score ${row.composite_score}/100 · ${row.reason}`,
      })) as { ok?: boolean; error?: string; entry_price?: number; quantity?: number };
      if (res.ok === false) {
        toast.error(res.error || `Failed to paper buy ${row.symbol}`);
      } else {
        toast.success(`Paper Filled: ${row.symbol}`, {
          description: `${res.quantity ?? row.qty} sh @ ₹${res.entry_price ?? row.price} · SL ₹${row.stop_loss}`,
        });
      }
    } catch (e) {
      toast.error(errorMessage(e, "Paper buy failed"));
    } finally {
      setBuyingKey(null);
    }
  };

  const filteredStrategies = useMemo(() => {
    const list = data?.strategies || [];
    if (statusFilter === "LIVE_CNC") return list.filter((s) => s.status === "LIVE_CNC");
    if (statusFilter === "NON_LIVE") return list.filter((s) => s.status !== "LIVE_CNC");
    return list;
  }, [data, statusFilter]);

  const filteredSignals = useMemo(() => {
    const list = data?.signals || [];
    if (sigFilter === "STRONG BUY") return list.filter((s) => s.signal === "STRONG BUY");
    if (sigFilter === "BUY") return list.filter((s) => s.signal === "BUY" || s.signal === "STRONG BUY");
    return list;
  }, [data, sigFilter]);

  const handlePaperBuy = async (sig: QuantPlaybookSignal) => {
    const id = `${sig.strategy_key}:${sig.symbol}`;
    setBuyingKey(id);
    try {
      const res = (await openPaperTrade({
        ticker: sig.symbol,
        source: "quant_playbook",
        strategy: `Playbook: ${sig.strategy_name}`,
        signal: sig.signal === "STRONG BUY" ? "STRONG BUY" : "BUY",
        timeframe: "1d",
        capital_inr: 20000,
        stop_loss: sig.stop_loss,
        target_1: sig.target_1,
        notes: `${sig.firm} · ${sig.reason}`,
      })) as { ok?: boolean; error?: string; entry_price?: number; quantity?: number };
      if (res.ok === false) {
        toast.error(res.error || `Failed to paper buy ${sig.symbol}`);
      } else {
        toast.success(`Paper Filled: ${sig.symbol} (${sig.signal})`, {
          description: `Strategy: ${sig.strategy_name} · ${res.quantity ?? sig.suggested_qty} sh @ ₹${res.entry_price ?? sig.price}`,
        });
      }
    } catch (e) {
      toast.error(errorMessage(e, "Paper buy failed"));
    } finally {
      setBuyingKey(null);
    }
  };

  const sum = data?.summary;
  const benchCurve = data?.benchmark?.curve || [];

  return (
    <div className="min-h-screen bg-background text-foreground p-4 md:p-6 space-y-6">
      {/* Hero Header — calm ChartDesk surface (no generic neon gradient) */}
      <div className="rounded-[10px] border border-border bg-card p-5 md:p-6">
        <div className="flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
          <div className="space-y-1.5">
            <div className="flex flex-wrap items-center gap-2">
              <Badge className="bg-emerald-500/20 text-emerald-300 border-emerald-500/40 text-[10px] tracking-wider">
                <BookOpen className="h-3 w-3 mr-1" /> HEDGE FUND PLAYBOOK
              </Badge>
              <Badge variant="outline" className="text-[10px] border-border/60 text-muted-foreground">
                Inspired by Carm1ne6/quant-strategies · Adapted to Real NSE CNC
              </Badge>
              <Badge variant="outline" className="text-[10px] border-sky-500/30 text-sky-300">
                Paper First · ₹0 AI Cost
              </Badge>
            </div>
            <h1 className="text-2xl md:text-[26px] font-bold tracking-[-0.02em] text-foreground">
              Quant Playbook &amp; Strategy Arena
            </h1>
            <p className="text-[13px] text-muted-foreground max-w-3xl">
              14 published fund strategies (AQR, Bridgewater, WorldQuant, Turtles, Thorp, Robeco) backtested on{" "}
              <span className="text-foreground font-medium">real cached 5Y NSE history</span> net of Zerodha delivery costs — with every{" "}
              <span className="text-emerald-400 font-medium">STRONG BUY / BUY</span> tagged to its exact strategy.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2 shrink-0">
            <Button
              variant="outline"
              size="sm"
              onClick={() => load(true)}
              disabled={refreshing}
            >
              {refreshing ? <Loader2 className="h-3.5 w-3.5 mr-1.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5 mr-1.5" />}
              Re-Run Playbook
            </Button>
            <Link href="/quant-desk">
              <Button size="sm" className="bg-sky-600 hover:bg-sky-500 text-white">
                <ShieldCheck className="h-3.5 w-3.5 mr-1.5" />
                Compare: Quant Desk 24/7
                <ArrowRight className="h-3.5 w-3.5 ml-1.5" />
              </Button>
            </Link>
          </div>
        </div>

        {/* KPI Strip */}
        {sum && (
          <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-6 gap-3 mt-5">
            <div className="rounded-[6px] border border-border bg-background/60 px-3 py-2.5">
              <div className="text-[10px] uppercase tracking-[0.04em] text-muted-foreground">Strategies</div>
              <div className="text-xl font-bold tabular-nums text-foreground">{sum.total_strategies}</div>
              <div className="text-[11px] text-emerald-400">{sum.live_cnc} live CNC</div>
            </div>
            <div className="rounded-[6px] border border-border bg-background/60 px-3 py-2.5">
              <div className="text-[10px] uppercase tracking-[0.04em] text-muted-foreground">Strong Buys</div>
              <div className="text-xl font-bold tabular-nums text-emerald-400">{sum.strong_buy_signals}</div>
              <div className="text-[11px] text-muted-foreground">Trend + Top 15%</div>
            </div>
            <div className="rounded-[6px] border border-border bg-background/60 px-3 py-2.5">
              <div className="text-[10px] uppercase tracking-[0.04em] text-muted-foreground">Total Buys</div>
              <div className="text-xl font-bold tabular-nums text-sky-400">{sum.buy_signals}</div>
              <div className="text-[11px] text-muted-foreground">Strategy-tagged</div>
            </div>
            <div className="rounded-[6px] border border-border bg-background/60 px-3 py-2.5">
              <div className="text-[10px] uppercase tracking-[0.04em] text-muted-foreground">NSE Universe</div>
              <div className="text-xl font-bold tabular-nums text-foreground">{sum.universe_symbols}</div>
              <div className="text-[11px] text-amber-400">
                {sum.stale_excluded ? `${sum.stale_excluded} stale filtered` : `${sum.history_bars} daily bars`}
              </div>
            </div>
            <div className="rounded-[6px] border border-border bg-background/60 px-3 py-2.5">
              <div className="text-[10px] uppercase tracking-[0.04em] text-muted-foreground">Nifty 50 CAGR</div>
              <div className="text-xl font-bold tabular-nums text-foreground">{sum.nifty_cagr_pct.toFixed(1)}%</div>
              <div className="text-[11px] text-muted-foreground">Sharpe {sum.nifty_sharpe.toFixed(2)}</div>
            </div>
            <div className="rounded-[6px] border border-border bg-background/60 px-3 py-2.5">
              <div className="text-[10px] uppercase tracking-[0.04em] text-muted-foreground">Nifty Max DD</div>
              <div className="text-xl font-bold tabular-nums text-rose-400">{sum.nifty_max_dd_pct.toFixed(1)}%</div>
              <div className="text-[11px] text-muted-foreground">{sum.skipped} skipped (non-CNC)</div>
            </div>
          </div>
        )}
      </div>

      {/* Live 4-Level Sweet-Spot Consensus Board (2/3/4 Votes · Crowded 5+ · Sell Breakdowns) */}
      <SweetSpotPanel universe={appliedFilters.universe || "all_csv_sectors"} />

      {/* Universe / CSV List + Price Min/Max Slicer Bar */}
      <Card className="border-emerald-500/25 bg-card/80">
        <CardContent className="p-4 space-y-3">
          <div className="flex flex-wrap items-end gap-3">
            {/* Universe Picker */}
            <div className="space-y-1 min-w-[210px]">
              <label className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
                Universe / Index / CSV List
              </label>
              <select
                value={universeSlug}
                onChange={(e) => {
                  const v = e.target.value;
                  setUniverseSlug(v);
                  setCustomCsvMode(v === "custom_csv");
                  if (v !== "custom_csv") applyFilters({ universe: v });
                }}
                className="h-8 w-full rounded-[6px] border border-border bg-background px-2.5 text-xs focus-visible:outline-2 focus-visible:outline-ring"
              >
                <option value="all_csv_sectors">All NSE CSV Sectors (~616)</option>
                <option value="nifty50">Nifty 50 (50)</option>
                <option value="nifty100">Nifty 100 (100)</option>
                <option value="bse250">BSE 250 (179)</option>
                {savedUniverses.map((u) => (
                  <option key={u.slug} value={u.slug}>
                    {u.name} {u.count ? `(${u.count})` : ""}
                  </option>
                ))}
                <option value="custom_csv">Custom CSV / Paste Symbols…</option>
              </select>
            </div>

            {/* Min Price */}
            <div className="space-y-1 w-28">
              <label className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
                Min Price (₹)
              </label>
              <input
                type="number"
                min={0}
                placeholder="e.g. 100"
                value={minPriceText}
                onChange={(e) => setMinPriceText(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && applyFilters()}
                className="h-8 w-full rounded-[6px] border border-border bg-background px-2.5 text-xs font-mono tabular-nums focus-visible:outline-2 focus-visible:outline-ring"
              />
            </div>

            {/* Max Price */}
            <div className="space-y-1 w-28">
              <label className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
                Max Price (₹)
              </label>
              <input
                type="number"
                min={0}
                placeholder="e.g. 2000"
                value={maxPriceText}
                onChange={(e) => setMaxPriceText(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && applyFilters()}
                className="h-8 w-full rounded-[6px] border border-border bg-background px-2.5 text-xs font-mono tabular-nums focus-visible:outline-2 focus-visible:outline-ring"
              />
            </div>

            {/* Quick Price Presets */}
            <div className="flex flex-wrap items-center gap-1.5">
              {(
                [
                  ["Any", "", ""],
                  ["₹50–500", "50", "500"],
                  ["₹100–2K", "100", "2000"],
                  ["₹500–5K", "500", "5000"],
                ] as const
              ).map(([lbl, mn, mx]) => (
                <Button
                  key={lbl}
                  size="sm"
                  variant="outline"
                  className="h-8 px-2.5 text-[11px]"
                  onClick={() => {
                    setMinPriceText(mn);
                    setMaxPriceText(mx);
                    applyFilters({ min: mn, max: mx });
                  }}
                >
                  {lbl}
                </Button>
              ))}
              <Button
                size="sm"
                className="h-8 px-3 text-xs bg-emerald-600 hover:bg-emerald-500 text-white"
                onClick={() => applyFilters()}
              >
                Apply Filters
              </Button>
            </div>
          </div>

          {/* Inline Custom CSV Input */}
          {customCsvMode && (
            <div className="flex flex-col sm:flex-row gap-2 pt-2 border-t border-border/50">
              <textarea
                rows={2}
                spellCheck={false}
                autoComplete="off"
                value={customCsvText}
                onChange={(e) => setCustomCsvText(e.target.value)}
                placeholder="Paste comma or newline-separated NSE symbols (e.g. RELIANCE, TCS, HDFCBANK, INFY)…"
                className="flex-1 rounded-[6px] border border-border bg-background p-2 text-xs font-mono focus-visible:outline-2 focus-visible:outline-ring"
              />
              <div className="flex sm:flex-col gap-1.5 shrink-0">
                <label className="cursor-pointer inline-flex items-center justify-center rounded-md border border-border/70 bg-background px-3 h-8 text-[11px] hover:bg-muted/40">
                  Upload CSV
                  <input
                    type="file"
                    accept=".csv,.txt"
                    className="hidden"
                    onChange={(e) => handleCsvUpload(e.target.files?.[0])}
                  />
                </label>
                <Button
                  size="sm"
                  className="h-8 px-3 text-[11px] bg-emerald-600 hover:bg-emerald-500 text-white"
                  onClick={() => applyFilters({ universe: "custom_csv" })}
                >
                  Run CSV
                </Button>
              </div>
            </div>
          )}

          {/* Active filter indicator */}
          {(appliedFilters.min_price || appliedFilters.max_price || appliedFilters.custom_symbols || (appliedFilters.universe && appliedFilters.universe !== "all_csv_sectors")) && (
            <div className="flex flex-wrap items-center gap-2 text-[11px] text-emerald-300">
              <span>Active filter:</span>
              <Badge variant="outline" className="text-[10px] border-emerald-500/40 text-emerald-300">
                {appliedFilters.custom_symbols ? "Custom CSV list" : appliedFilters.universe}
              </Badge>
              {(appliedFilters.min_price || appliedFilters.max_price) && (
                <Badge variant="outline" className="text-[10px] border-sky-500/40 text-sky-300">
                  Price: ₹{appliedFilters.min_price ?? 0} – {appliedFilters.max_price ? `₹${appliedFilters.max_price}` : "∞"}
                </Badge>
              )}
              {((pageTab === "builder" ? builderData?.missing_symbols : data?.missing_symbols) || []).length > 0 && (
                <Badge variant="outline" className="text-[10px] border-amber-500/40 text-amber-300">
                  Skipped uncached:{" "}
                  {((pageTab === "builder" ? builderData?.missing_symbols : data?.missing_symbols) || []).slice(0, 8).join(", ")}
                </Badge>
              )}
            </div>
          )}
        </CardContent>
      </Card>

      {/* Mode Switcher: 14-Strategy Arena vs Capital Plan (₹ X) & Keep/Remove CSV */}
      <div className="flex flex-wrap items-center gap-2">
        <Button
          size="sm"
          variant={pageTab === "arena" ? "default" : "outline"}
          className={pageTab === "arena" ? "bg-emerald-600 hover:bg-emerald-500 text-white" : ""}
          onClick={() => setPageTab("arena")}
        >
          <Sparkles className="h-3.5 w-3.5 mr-1.5" />
          14-Strategy Arena &amp; Trade Ledger
        </Button>
        <Button
          size="sm"
          variant={pageTab === "builder" ? "default" : "outline"}
          className={pageTab === "builder" ? "bg-sky-600 hover:bg-sky-500 text-white" : "border-sky-500/40 text-sky-300 hover:bg-sky-500/10"}
          onClick={() => setPageTab("builder")}
        >
          <TrendingUp className="h-3.5 w-3.5 mr-1.5" />
          Capital Plan (₹ X) &amp; Keep / Remove CSV
        </Button>
      </div>

      {pageTab === "builder" && (
        <div className="space-y-5">
          {/* Initial Capital X Controls */}
          <Card className="border-sky-500/30 bg-sky-950/15">
            <CardContent className="p-4 flex flex-wrap items-end gap-3">
              <div className="space-y-1 w-40">
                <label className="text-[10px] font-semibold uppercase tracking-wider text-sky-300">
                  Initial Capital (₹)
                </label>
                <input
                  type="number"
                  min={10000}
                  step={10000}
                  value={initCapText}
                  onChange={(e) => setInitCapText(e.target.value)}
                  onKeyDown={(e) => e.key === "Enter" && loadBuilder()}
                  className="h-8 w-full rounded-md border border-sky-500/40 bg-background px-2.5 text-xs font-mono focus:border-sky-400 outline-none"
                />
              </div>
              <div className="flex flex-wrap gap-1.5">
                {[100000, 200000, 500000, 1000000, 2500000].map((amt) => (
                  <Button
                    key={amt}
                    size="sm"
                    variant="outline"
                    className="h-8 px-2.5 text-[11px] font-mono"
                    onClick={() => {
                      setInitCapText(String(amt));
                      loadBuilder({ cap: amt });
                    }}
                  >
                    ₹{amt >= 100000 ? `${amt / 100000}L` : amt}
                  </Button>
                ))}
              </div>
              <div className="space-y-1 w-28">
                <label className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
                  Max Stocks
                </label>
                <select
                  value={maxPos}
                  onChange={(e) => {
                    const n = Number(e.target.value);
                    setMaxPos(n);
                    loadBuilder({ pos: n });
                  }}
                  className="h-8 w-full rounded-md border border-border/70 bg-background px-2 text-xs font-mono outline-none"
                >
                  {[5, 8, 10, 12, 15, 20].map((n) => (
                    <option key={n} value={n}>{n} stocks</option>
                  ))}
                </select>
              </div>
              <div className="space-y-1 w-40">
                <label className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
                  Weighting
                </label>
                <select
                  value={weighting}
                  onChange={(e) => {
                    const w = e.target.value as "equal" | "score_weighted";
                    setWeighting(w);
                    loadBuilder({ weight: w });
                  }}
                  className="h-8 w-full rounded-md border border-border/70 bg-background px-2 text-xs outline-none"
                >
                  <option value="score_weighted">Score / Low-Vol Weighted</option>
                  <option value="equal">Equal Weight</option>
                </select>
              </div>
              <Button
                size="sm"
                className="h-8 px-3 bg-sky-600 hover:bg-sky-500 text-white text-xs"
                onClick={() => loadBuilder()}
                disabled={builderLoading}
              >
                {builderLoading ? <Loader2 className="h-3.5 w-3.5 animate-spin mr-1.5" /> : null}
                Build Plan
              </Button>
            </CardContent>
          </Card>

          {builderLoading && (
            <div className="flex items-center justify-center py-12 gap-2 text-sm text-muted-foreground">
              <Loader2 className="h-5 w-5 animate-spin text-sky-400" />
              Scoring every symbol into KEEP / WATCH / REMOVE &amp; sizing your ₹{Number(initCapText || 0).toLocaleString("en-IN")} capital…
            </div>
          )}

          {!builderLoading && builderData?.ok && (
            <>
              {/* Builder KPIs */}
              <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-7 gap-3 font-mono">
                <div className="rounded-lg border border-sky-500/30 bg-sky-950/20 p-3">
                  <div className="text-[10px] text-sky-300 font-sans uppercase">Initial Capital</div>
                  <div className="text-lg font-bold">₹{Math.round(builderData.initial_capital_inr).toLocaleString("en-IN")}</div>
                </div>
                <div className="rounded-lg border border-emerald-500/30 bg-emerald-950/20 p-3">
                  <div className="text-[10px] text-emerald-300 font-sans uppercase">Allocated</div>
                  <div className="text-lg font-bold text-emerald-300">₹{Math.round(builderData.summary.total_allocated_inr).toLocaleString("en-IN")}</div>
                  <div className="text-[10px] text-muted-foreground">{builderData.summary.deployed_pct}% deployed</div>
                </div>
                <div className="rounded-lg border border-border/60 bg-card/60 p-3">
                  <div className="text-[10px] text-muted-foreground font-sans uppercase">Cash Left</div>
                  <div className="text-lg font-bold">₹{Math.round(builderData.summary.remaining_cash_inr).toLocaleString("en-IN")}</div>
                </div>
                <div className="rounded-lg border border-rose-500/30 bg-rose-950/15 p-3">
                  <div className="text-[10px] text-rose-300 font-sans uppercase">Risk at SL</div>
                  <div className="text-lg font-bold text-rose-300">₹{Math.round(builderData.summary.total_risk_at_sl_inr).toLocaleString("en-IN")}</div>
                  <div className="text-[10px] text-muted-foreground">{builderData.summary.total_risk_pct}% of capital</div>
                </div>
                <div className="rounded-lg border border-emerald-500/30 bg-card/60 p-3">
                  <div className="text-[10px] text-emerald-400 font-sans uppercase">KEEP</div>
                  <div className="text-lg font-bold text-emerald-400">{builderData.summary.keep_count}</div>
                </div>
                <div className="rounded-lg border border-amber-500/30 bg-card/60 p-3">
                  <div className="text-[10px] text-amber-300 font-sans uppercase">WATCH</div>
                  <div className="text-lg font-bold text-amber-300">{builderData.summary.watch_count}</div>
                </div>
                <div className="rounded-lg border border-rose-500/30 bg-card/60 p-3">
                  <div className="text-[10px] text-rose-400 font-sans uppercase">REMOVE</div>
                  <div className="text-lg font-bold text-rose-400">{builderData.summary.remove_count}</div>
                </div>
              </div>

              {/* Future CNC Allocation Table */}
              <Card className="border-sky-500/30 overflow-hidden">
                <CardHeader className="pb-2">
                  <CardTitle className="text-sm flex items-center justify-between gap-2">
                    <span>Best Future CNC Buy Plan — ₹{Math.round(builderData.initial_capital_inr).toLocaleString("en-IN")} across {builderData.summary.allocated_positions} stocks (as of {builderData.as_of})</span>
                  </CardTitle>
                </CardHeader>
                <div className="overflow-x-auto">
                  <table className="w-full text-xs">
                    <thead className="bg-muted/40 text-muted-foreground uppercase text-[10px]">
                      <tr>
                        <th className="px-3 py-2 text-left">Symbol</th>
                        <th className="px-3 py-2 text-right">Votes</th>
                        <th className="px-3 py-2 text-right">Score</th>
                        <th className="px-3 py-2 text-right">Price</th>
                        <th className="px-3 py-2 text-right">Qty</th>
                        <th className="px-3 py-2 text-right">Allocated ₹</th>
                        <th className="px-3 py-2 text-right">Wt %</th>
                        <th className="px-3 py-2 text-right">SL / T1</th>
                        <th className="px-3 py-2 text-right">Risk @ SL</th>
                        <th className="px-3 py-2 text-right">1Y %</th>
                        <th className="px-3 py-2 text-left">Reason</th>
                        <th className="px-3 py-2 text-right">Paper</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border/40 font-mono">
                      {builderData.allocation.map((r) => (
                        <tr key={r.symbol} className="hover:bg-muted/20">
                          <td className="px-3 py-2 font-sans">
                            <Link href={`/footprint?symbol=${r.symbol}`} className="font-bold hover:text-sky-400">{r.symbol}</Link>
                            <div className="text-[10px] text-muted-foreground">{r.sector || "NSE"}</div>
                          </td>
                          <td className="px-3 py-2 text-right">{r.strategy_votes}/6</td>
                          <td className="px-3 py-2 text-right font-bold text-emerald-300">{r.composite_score}</td>
                          <td className="px-3 py-2 text-right">₹{r.price.toFixed(2)}</td>
                          <td className="px-3 py-2 text-right font-bold">{r.qty}</td>
                          <td className="px-3 py-2 text-right font-bold">₹{Math.round(r.allocated_inr || 0).toLocaleString("en-IN")}</td>
                          <td className="px-3 py-2 text-right">{r.actual_weight_pct}%</td>
                          <td className="px-3 py-2 text-right text-[11px]">
                            <span className="text-rose-400">₹{r.stop_loss}</span>
                            <span className="text-muted-foreground"> / </span>
                            <span className="text-emerald-400">₹{r.target_1}</span>
                          </td>
                          <td className="px-3 py-2 text-right text-rose-300">−₹{Math.round(r.risk_at_sl_inr || 0).toLocaleString("en-IN")}</td>
                          <td className={`px-3 py-2 text-right ${r.ret_1y_pct >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                            {r.ret_1y_pct >= 0 ? "+" : ""}{r.ret_1y_pct.toFixed(1)}%
                          </td>
                          <td className="px-3 py-2 font-sans text-[11px] text-muted-foreground max-w-xs">{r.reason}</td>
                          <td className="px-3 py-2 text-right font-sans">
                            <div className="flex items-center justify-end gap-1">
                              <Button
                                size="sm"
                                variant="outline"
                                className="h-7 px-2 text-[10px]"
                                onClick={() => {
                                  loadBuilderTrades({ sym: r.symbol });
                                  document.getElementById("builder-individual-trades")?.scrollIntoView({ behavior: "smooth" });
                                }}
                              >
                                Trades
                              </Button>
                              <Button
                                size="sm"
                                className="h-7 px-2.5 text-[11px] bg-emerald-600 hover:bg-emerald-500 text-white"
                                disabled={buyingKey === `builder:${r.symbol}`}
                                onClick={() => handleBuilderPaperBuy(r)}
                              >
                                {buyingKey === `builder:${r.symbol}` ? <Loader2 className="h-3 w-3 animate-spin" /> : "Paper Buy"}
                              </Button>
                            </div>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </Card>

              {/* Keep / Watch / Remove CSV Cleanup Table */}
              <Card className="border-border/60 overflow-hidden">
                <CardHeader className="pb-2 space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <CardTitle className="text-sm">
                      CSV Cleanup List — Good Symbols to KEEP vs WATCH vs REMOVE
                    </CardTitle>
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Button size="sm" variant="outline" className="h-7 text-[11px]" onClick={downloadKeepCsv}>
                        <Download className="h-3 w-3 mr-1" /> Download KEEP CSV ({builderData.summary.keep_count})
                      </Button>
                      <Button size="sm" className="h-7 text-[11px] bg-emerald-600 hover:bg-emerald-500 text-white" onClick={applyKeepOnlyToPlaybook}>
                        Run Playbook on KEEP Only
                      </Button>
                    </div>
                  </div>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5">
                      {(
                        [
                          ["KEEP", `KEEP (${builderData.summary.keep_count})`, "bg-emerald-600 text-white"],
                          ["WATCH", `WATCH (${builderData.summary.watch_count})`, "bg-amber-600 text-white"],
                          ["REMOVE", `REMOVE (${builderData.summary.remove_count})`, "bg-rose-600 text-white"],
                        ] as const
                      ).map(([k, lbl, activeCls]) => (
                        <Button
                          key={k}
                          size="sm"
                          variant={cleanupBucket === k ? "default" : "outline"}
                          className={`h-7 text-[11px] ${cleanupBucket === k ? activeCls : ""}`}
                          onClick={() => setCleanupBucket(k)}
                        >
                          {lbl}
                        </Button>
                      ))}
                    </div>
                    <input
                      value={cleanupQuery}
                      onChange={(e) => setCleanupQuery(e.target.value)}
                      spellCheck={false}
                      autoComplete="off"
                      placeholder="Search symbol / sector…"
                      className="h-7 w-44 rounded-[4px] border border-border bg-background px-2 text-xs focus-visible:outline-2 focus-visible:outline-ring"
                    />
                  </div>
                </CardHeader>
                <div className="overflow-x-auto">
                  <table className="w-full text-xs">
                    <thead className="bg-muted/40 text-muted-foreground uppercase text-[10px]">
                      <tr>
                        <th className="px-3 py-2 text-left">Symbol</th>
                        <th className="px-3 py-2 text-left">Verdict</th>
                        <th className="px-3 py-2 text-right">Price</th>
                        <th className="px-3 py-2 text-right">Votes</th>
                        <th className="px-3 py-2 text-right">Score</th>
                        <th className="px-3 py-2 text-right">1Y %</th>
                        <th className="px-3 py-2 text-right">Sharpe</th>
                        <th className="px-3 py-2 text-right">5D %</th>
                        <th className="px-3 py-2 text-right">Max DD</th>
                        <th className="px-3 py-2 text-right">ADV ₹Cr</th>
                        <th className="px-3 py-2 text-left">Why {cleanupBucket}</th>
                        <th className="px-3 py-2 text-right">History</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border/40 font-mono">
                      {cleanupRows.slice(0, 150).map((r) => (
                        <tr key={r.symbol} className="hover:bg-muted/20">
                          <td className="px-3 py-2 font-sans">
                            <Link href={`/footprint?symbol=${r.symbol}`} className="font-bold hover:text-emerald-400">{r.symbol}</Link>
                            <div className="text-[10px] text-muted-foreground">{r.sector || "NSE"}</div>
                          </td>
                          <td className="px-3 py-2 font-sans">
                            <Badge
                              className={`text-[10px] ${
                                r.verdict === "KEEP"
                                  ? "bg-emerald-500/20 text-emerald-300 border-emerald-500/40"
                                  : r.verdict === "WATCH"
                                  ? "bg-amber-500/20 text-amber-300 border-amber-500/40"
                                  : "bg-rose-500/20 text-rose-300 border-rose-500/40"
                              }`}
                            >
                              {r.verdict}
                            </Badge>
                          </td>
                          <td className="px-3 py-2 text-right">₹{r.price.toFixed(2)}</td>
                          <td className="px-3 py-2 text-right">{r.strategy_votes}/6</td>
                          <td className="px-3 py-2 text-right font-bold">{r.composite_score}</td>
                          <td className={`px-3 py-2 text-right ${r.ret_1y_pct >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                            {r.ret_1y_pct >= 0 ? "+" : ""}{r.ret_1y_pct.toFixed(1)}%
                          </td>
                          <td className="px-3 py-2 text-right">{r.sharpe_1y.toFixed(2)}</td>
                          <td className={`px-3 py-2 text-right ${r.ret_5d_pct >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                            {r.ret_5d_pct >= 0 ? "+" : ""}{r.ret_5d_pct.toFixed(1)}%
                          </td>
                          <td className="px-3 py-2 text-right text-rose-400">{r.max_dd_1y_pct.toFixed(1)}%</td>
                          <td className="px-3 py-2 text-right">{r.adv_cr.toFixed(1)}</td>
                          <td className="px-3 py-2 font-sans text-[11px] text-muted-foreground max-w-xs">{r.reason}</td>
                          <td className="px-3 py-2 text-right font-sans">
                            <Button
                              size="sm"
                              variant="outline"
                              className="h-7 px-2 text-[10px]"
                              onClick={() => {
                                loadBuilderTrades({ sym: r.symbol });
                                document.getElementById("builder-individual-trades")?.scrollIntoView({ behavior: "smooth" });
                              }}
                            >
                              Trades
                            </Button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                {cleanupRows.length > 150 && (
                  <div className="p-2 text-center text-[11px] text-muted-foreground border-t border-border/50">
                    Showing first 150 of {cleanupRows.length} rows (use Download KEEP CSV for full list).
                  </div>
                )}
              </Card>

              {/* Inline Individual Historical Trades Panel */}
              <Card id="builder-individual-trades" className="border-emerald-500/30 overflow-hidden">
                <CardHeader className="pb-2 space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <CardTitle className="text-sm">
                        Individual Historical Trades {builderTradesSym ? `— ${builderTradesSym}` : "— All Symbols"}
                      </CardTitle>
                      <p className="text-[11px] text-muted-foreground">
                        Non-lookahead OPEN(t+1) execution · Fixed slot ₹{Math.max(5000, Math.round((Number(initCapText) || 200000) / Math.max(1, maxPos))).toLocaleString("en-IN")} per buy (Initial Capital ÷ Max Stocks).
                      </p>
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      <select
                        value={builderStratKey}
                        onChange={(e) => {
                          const s = e.target.value;
                          setBuilderStratKey(s);
                          loadBuilderTrades({ strat: s });
                        }}
                        className="h-7 rounded border border-border/70 bg-background px-2 text-xs outline-none"
                      >
                        <option value="residual_mom">Residual Momentum</option>
                        <option value="mom_12_1">12-1 Momentum</option>
                        <option value="aqr_tsmom">AQR TSMoM</option>
                        <option value="aqr_century_trend">AQR Century Trend</option>
                        <option value="aqr_bab">Low-Vol / BAB</option>
                        <option value="high_52w">52W High Drift</option>
                        <option value="turtle_donchian">Turtle Breakout</option>
                        <option value="worldquant_alpha">WorldQuant PV-Trend</option>
                        <option value="reversal_5d">Uptrend 5D Pullback</option>
                      </select>
                      {builderTradesSym && (
                        <Button size="sm" variant="outline" className="h-7 text-[11px]" onClick={() => setBuilderTradesSym("")}>
                          Show All Symbols
                        </Button>
                      )}
                      <Button
                        size="sm"
                        variant="outline"
                        className="h-7 text-[11px] border-sky-500/40 text-sky-300"
                        onClick={loadAllStrategiesRank}
                        disabled={allStratLoading}
                      >
                        {allStratLoading ? <Loader2 className="h-3 w-3 animate-spin mr-1" /> : null}
                        Compare All (9)
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        className="h-7 text-[11px] border-emerald-500/40 text-emerald-300"
                        onClick={exportAllStrategiesCsv}
                        disabled={allCsvExporting}
                      >
                        {allCsvExporting ? <Loader2 className="h-3 w-3 animate-spin mr-1" /> : <Download className="h-3 w-3 mr-1" />}
                        All 9 CSV
                      </Button>
                      {builderTrades && filteredBuilderTrades.length > 0 && (
                        <Button size="sm" variant="outline" className="h-7 text-[11px]" onClick={exportBuilderTradesCsv}>
                          <Download className="h-3 w-3 mr-1" /> Export CSV ({filteredBuilderTrades.length})
                        </Button>
                      )}
                      <Button
                        size="sm"
                        className="h-7 text-[11px] bg-emerald-600 hover:bg-emerald-500 text-white"
                        onClick={() => loadBuilderTrades({})}
                        disabled={builderTradesLoading}
                      >
                        {builderTradesLoading ? <Loader2 className="h-3 w-3 animate-spin mr-1" /> : null}
                        Load Individual Trades
                      </Button>
                    </div>
                  </div>
                </CardHeader>
                <CardContent className="pt-0 space-y-3">
                  {allStratData && allStratData.leaderboard.length > 0 && (
                    <div className="rounded-lg border border-sky-500/30 bg-sky-950/15 p-3 space-y-2">
                      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                        <span className="font-semibold text-sky-200">
                          All 9 Strategies Ranked (₹{Math.round(allStratData.slot_inr).toLocaleString("en-IN")} static / buy · {allStratData.total_combined_trades.toLocaleString("en-IN")} total trades)
                        </span>
                        {allStratData.winner && (
                          <Badge className="bg-emerald-500/20 text-emerald-300 border-emerald-500/40 text-[10px]">
                            #1 Winner: {allStratData.winner.strategy_name} ({allStratData.winner.net_pnl_inr >= 0 ? "+" : "−"}₹{Math.abs(Math.round(allStratData.winner.net_pnl_inr)).toLocaleString("en-IN")})
                          </Badge>
                        )}
                      </div>
                      <div className="overflow-x-auto">
                        <table className="w-full text-[11px]">
                          <thead className="bg-muted/40 text-muted-foreground uppercase text-[10px]">
                            <tr>
                              <th className="px-2 py-1.5 text-left">#</th>
                              <th className="px-2 py-1.5 text-left">Strategy</th>
                              <th className="px-2 py-1.5 text-right">Trades</th>
                              <th className="px-2 py-1.5 text-right">Win %</th>
                              <th className="px-2 py-1.5 text-right">PF</th>
                              <th className="px-2 py-1.5 text-right">Profit ₹</th>
                              <th className="px-2 py-1.5 text-right">Loss ₹</th>
                              <th className="px-2 py-1.5 text-right">Cost ₹</th>
                              <th className="px-2 py-1.5 text-right">Net P&amp;L ₹</th>
                              <th className="px-2 py-1.5 text-right">ROI %</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-border/40 font-mono">
                            {allStratData.leaderboard.map((row) => (
                              <tr
                                key={row.strategy_key}
                                className={`cursor-pointer hover:bg-muted/30 ${row.rank === 1 ? "bg-emerald-950/25" : ""}`}
                                onClick={() => {
                                  setBuilderStratKey(row.strategy_key);
                                  loadBuilderTrades({ strat: row.strategy_key });
                                }}
                              >
                                <td className="px-2 py-1.5 font-bold">{row.rank}</td>
                                <td className="px-2 py-1.5 font-sans font-semibold">
                                  {row.strategy_name}
                                  {row.rank === 1 && <span className="ml-1.5 text-[9px] text-emerald-400">BEST</span>}
                                </td>
                                <td className="px-2 py-1.5 text-right">{row.total_trades}</td>
                                <td className="px-2 py-1.5 text-right">{row.win_rate_pct}%</td>
                                <td className="px-2 py-1.5 text-right font-bold">{row.profit_factor.toFixed(2)}</td>
                                <td className="px-2 py-1.5 text-right text-emerald-400">+₹{Math.round(row.total_profit_inr).toLocaleString("en-IN")}</td>
                                <td className="px-2 py-1.5 text-right text-rose-400">−₹{Math.round(row.total_loss_inr).toLocaleString("en-IN")}</td>
                                <td className="px-2 py-1.5 text-right text-amber-300">₹{Math.round(row.total_cost_inr).toLocaleString("en-IN")}</td>
                                <td className={`px-2 py-1.5 text-right font-bold ${row.net_pnl_inr >= 0 ? "text-emerald-300" : "text-rose-300"}`}>
                                  {row.net_pnl_inr >= 0 ? "+" : "−"}₹{Math.abs(Math.round(row.net_pnl_inr)).toLocaleString("en-IN")}
                                </td>
                                <td className={`px-2 py-1.5 text-right ${row.simple_roi_pct >= 0 ? "text-emerald-300" : "text-rose-300"}`}>
                                  {row.simple_roi_pct >= 0 ? "+" : ""}{row.simple_roi_pct.toFixed(1)}%
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  )}

                  {builderTrades && (
                    <div className="grid grid-cols-2 sm:grid-cols-5 gap-2 text-center font-mono">
                      <div className="rounded border border-border/60 bg-background/60 p-2">
                        <div className="text-[9px] uppercase text-muted-foreground font-sans">Trades</div>
                        <div className="text-sm font-bold">{builderTradesTotals.count}</div>
                        <div className="text-[9px] text-muted-foreground">{builderTradesTotals.wins}W / {builderTradesTotals.losses}L</div>
                      </div>
                      <div className="rounded border border-emerald-500/30 bg-emerald-950/20 p-2">
                        <div className="text-[9px] uppercase text-emerald-400 font-sans">Total Profit</div>
                        <div className="text-sm font-bold text-emerald-300">+₹{Math.round(builderTradesTotals.profit).toLocaleString("en-IN")}</div>
                      </div>
                      <div className="rounded border border-rose-500/30 bg-rose-950/20 p-2">
                        <div className="text-[9px] uppercase text-rose-400 font-sans">Total Loss</div>
                        <div className="text-sm font-bold text-rose-300">−₹{Math.round(builderTradesTotals.loss).toLocaleString("en-IN")}</div>
                      </div>
                      <div className="rounded border border-amber-500/30 bg-amber-950/15 p-2">
                        <div className="text-[9px] uppercase text-amber-300 font-sans">NSE Costs</div>
                        <div className="text-sm font-bold text-amber-300">₹{Math.round(builderTradesTotals.cost).toLocaleString("en-IN")}</div>
                      </div>
                      <div className={`rounded border p-2 ${builderTradesTotals.net >= 0 ? "border-emerald-500/40 bg-emerald-950/30" : "border-rose-500/40 bg-rose-950/30"}`}>
                        <div className="text-[9px] uppercase text-muted-foreground font-sans">Net P&amp;L</div>
                        <div className={`text-sm font-bold ${builderTradesTotals.net >= 0 ? "text-emerald-300" : "text-rose-300"}`}>
                          {builderTradesTotals.net >= 0 ? "+" : "−"}₹{Math.abs(Math.round(builderTradesTotals.net)).toLocaleString("en-IN")}
                        </div>
                      </div>
                    </div>
                  )}

                  {!builderTrades && !builderTradesLoading && (
                    <div className="py-6 text-center text-xs text-muted-foreground border border-dashed border-border/60 rounded-lg">
                      Click <strong>Trades</strong> on any stock above (or <strong>Load Individual Trades</strong>) to see exact Buy Date, Buy Rate, Sell Date, Sell Rate, Qty, Cost, and Net P&amp;L ₹.
                    </div>
                  )}

                  {builderTrades && filteredBuilderTrades.length === 0 && (
                    <div className="py-6 text-center text-xs text-muted-foreground border border-dashed border-border/60 rounded-lg">
                      {builderTradesSym
                        ? `${builderTradesSym} was not selected by ${builderStratKey} in past rebalances — try another strategy dropdown above or click Show All Symbols.`
                        : "No trades matched the current filters."}
                    </div>
                  )}

                  {builderTrades && filteredBuilderTrades.length > 0 && (
                    <div className="overflow-x-auto border border-border/50 rounded-lg">
                      <table className="w-full text-[11px]">
                        <thead className="bg-muted/40 text-muted-foreground uppercase text-[10px]">
                          <tr>
                            <th className="px-2 py-2 text-left">Symbol</th>
                            <th className="px-2 py-2 text-left">Buy Date</th>
                            <th className="px-2 py-2 text-right">Buy Rate</th>
                            <th className="px-2 py-2 text-left">Sell Date</th>
                            <th className="px-2 py-2 text-right">Sell Rate</th>
                            <th className="px-2 py-2 text-right">Qty</th>
                            <th className="px-2 py-2 text-right">Invested ₹</th>
                            <th className="px-2 py-2 text-right">Cost ₹</th>
                            <th className="px-2 py-2 text-right">Net P&amp;L ₹</th>
                            <th className="px-2 py-2 text-right">Net %</th>
                            <th className="px-2 py-2 text-center">Status</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-border/40 font-mono">
                          {filteredBuilderTrades.slice(0, 100).map((tr) => (
                            <tr key={tr.id} className="hover:bg-muted/20">
                              <td className="px-2 py-1.5 font-sans font-bold">{tr.symbol}</td>
                              <td className="px-2 py-1.5 text-muted-foreground">{tr.buy_date}</td>
                              <td className="px-2 py-1.5 text-right">₹{tr.buy_price.toFixed(2)}</td>
                              <td className="px-2 py-1.5 text-muted-foreground">{tr.sell_date}</td>
                              <td className="px-2 py-1.5 text-right">₹{tr.sell_price.toFixed(2)}</td>
                              <td className="px-2 py-1.5 text-right">{tr.qty}</td>
                              <td className="px-2 py-1.5 text-right">₹{Math.round(tr.invested_inr).toLocaleString("en-IN")}</td>
                              <td className="px-2 py-1.5 text-right text-amber-300">₹{tr.cost_inr.toFixed(0)}</td>
                              <td className={`px-2 py-1.5 text-right font-bold ${tr.net_pnl_inr >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                                {tr.net_pnl_inr >= 0 ? "+" : "−"}₹{Math.abs(Math.round(tr.net_pnl_inr)).toLocaleString("en-IN")}
                              </td>
                              <td className={`px-2 py-1.5 text-right ${tr.net_pnl_pct >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                                {tr.net_pnl_pct >= 0 ? "+" : ""}{tr.net_pnl_pct.toFixed(2)}%
                              </td>
                              <td className="px-2 py-1.5 text-center font-sans">
                                <Badge variant="outline" className={`text-[9px] ${tr.status === "OPEN" ? "text-sky-300 border-sky-500/40" : "text-muted-foreground"}`}>
                                  {tr.status}
                                </Badge>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                  {builderTrades && filteredBuilderTrades.length > 100 && (
                    <div className="text-center text-[11px] text-muted-foreground">
                      Showing first 100 of {filteredBuilderTrades.length} trades — click <strong>Export CSV ({filteredBuilderTrades.length})</strong> to download every trade.
                    </div>
                  )}
                </CardContent>
              </Card>
            </>
          )}
        </div>
      )}

      {pageTab === "arena" && loading && (
        <div className="flex flex-col items-center justify-center py-20 gap-3 text-muted-foreground">
          <Loader2 className="h-7 w-7 animate-spin text-emerald-400" />
          <p className="text-sm">Running 14 institutional strategies across cached 5Y NSE history…</p>
        </div>
      )}

      {pageTab === "arena" && !loading && error && (
        <Card className="border-rose-500/40 bg-rose-500/5">
          <CardContent className="p-4 text-sm text-rose-300">{error}</CardContent>
        </Card>
      )}

      {pageTab === "arena" && !loading && data?.ok && (
        <>
          {/* NSE Institutional Radar */}
          <section className="space-y-3">
            <div className="flex items-center gap-2">
              <Radar className="h-4 w-4 text-emerald-400" />
              <h2 className="text-sm font-semibold uppercase tracking-wider text-muted-foreground">
                NSE Institutional Data Radar (Replaces US 13F / CFTC Bots)
              </h2>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
              {data.radar.map((item) => (
                <Card key={item.id} className="border-border/60 bg-card/60">
                  <CardContent className="p-3.5 space-y-1.5">
                    <div className="flex items-start justify-between gap-2">
                      <span className="text-xs font-semibold text-foreground">{item.name}</span>
                      <Badge
                        variant="outline"
                        className={`text-[10px] shrink-0 ${
                          item.status === "SKIPPED"
                            ? "text-muted-foreground border-border"
                            : item.signal === "BULLISH"
                            ? "text-emerald-300 border-emerald-500/40 bg-emerald-500/10"
                            : item.signal === "BEARISH"
                            ? "text-rose-300 border-rose-500/40 bg-rose-500/10"
                            : "text-sky-300 border-sky-500/30 bg-sky-500/10"
                        }`}
                      >
                        {item.status === "SKIPPED" ? "SKIPPED" : item.signal}
                      </Badge>
                    </div>
                    <div className="text-sm font-bold text-foreground">{item.headline}</div>
                    <p className="text-[11px] text-muted-foreground leading-snug">{item.detail}</p>
                    <div className="text-[10px] text-muted-foreground/70 pt-1 border-t border-border/40">
                      Replaces: {item.replaces}
                    </div>
                  </CardContent>
                </Card>
              ))}
            </div>
          </section>

          {/* 14 Fund Strategy Cards */}
          <section className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Sparkles className="h-4 w-4 text-emerald-400" />
                <h2 className="text-sm font-semibold uppercase tracking-wider text-muted-foreground">
                  14 Published Fund Strategies ({data.date_range?.start} → {data.date_range?.end})
                </h2>
              </div>
              <div className="flex items-center gap-1.5">
                {(["ALL", "LIVE_CNC", "NON_LIVE"] as const).map((f) => (
                  <Button
                    key={f}
                    size="sm"
                    variant={statusFilter === f ? "default" : "outline"}
                    onClick={() => setStatusFilter(f)}
                    className="h-7 text-xs"
                  >
                    {f === "ALL" ? "All (14)" : f === "LIVE_CNC" ? "Live CNC" : "Tool / Research / Skipped"}
                  </Button>
                ))}
              </div>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
              {filteredStrategies.map((st) => {
                const isSelected = selectedStrat?.key === st.key;
                const beatNifty = st.status === "LIVE_CNC" && st.sharpe > (data.benchmark?.sharpe || 0);
                return (
                  <Card
                    key={st.key}
                    onClick={() => setSelectedStrat(st)}
                    className={`cursor-pointer transition-[border-color,box-shadow] rounded-[8px] border bg-card hover:border-border-strong card-hover ${
                      isSelected ? "border-primary ring-1 ring-primary/30" : "border-border"
                    }`}
                  >
                    <CardHeader className="p-4 pb-2 space-y-1.5">
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-1.5">
                          <Badge variant="outline" className="text-[10px] font-mono border-border/80">
                            {st.firm}
                          </Badge>
                          <StatusChip status={st.status} />
                          {beatNifty && (
                            <Badge className="bg-emerald-500/15 text-emerald-300 border-emerald-500/30 text-[10px]">
                              <CheckCircle2 className="h-2.5 w-2.5 mr-0.5" /> Beats Nifty
                            </Badge>
                          )}
                        </div>
                        <span className="text-[10px] text-muted-foreground">{st.rebalance}</span>
                      </div>
                      <CardTitle className="text-base leading-snug">{st.name}</CardTitle>
                      <p className="text-[11px] text-muted-foreground">{st.citation}</p>
                    </CardHeader>
                    <CardContent className="p-4 pt-2 space-y-3">
                      <p className="text-xs text-muted-foreground leading-relaxed line-clamp-2">{st.description}</p>
                      <MiniCurve curve={st.curve} benchmark={st.status === "LIVE_CNC" ? benchCurve : undefined} />
                      {st.status === "LIVE_CNC" ? (
                        <div className="grid grid-cols-4 gap-2 pt-1 border-t border-border/50 text-center">
                          <div>
                            <div className="text-[10px] text-muted-foreground">CAGR</div>
                            <div className={`text-xs font-bold ${st.net_cagr_pct >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                              {st.net_cagr_pct.toFixed(1)}%
                            </div>
                          </div>
                          <div>
                            <div className="text-[10px] text-muted-foreground">Sharpe</div>
                            <div className="text-xs font-bold text-foreground">{st.sharpe.toFixed(2)}</div>
                          </div>
                          <div>
                            <div className="text-[10px] text-muted-foreground">Max DD</div>
                            <div className="text-xs font-bold text-rose-400">{st.max_dd_pct.toFixed(1)}%</div>
                          </div>
                          <div>
                            <div className="text-[10px] text-muted-foreground">SB / B</div>
                            <div className="text-xs font-bold text-emerald-300">
                              {st.strong_buy_count} / {st.buy_count}
                            </div>
                          </div>
                        </div>
                      ) : st.kelly_meta ? (
                        <div className="grid grid-cols-3 gap-2 pt-1 border-t border-border/50 text-center text-xs">
                          <div>
                            <div className="text-[10px] text-muted-foreground">Win Rate</div>
                            <div className="font-bold">{st.kelly_meta.win_rate_pct}%</div>
                          </div>
                          <div>
                            <div className="text-[10px] text-muted-foreground">Payoff</div>
                            <div className="font-bold">{st.kelly_meta.payoff_ratio}×</div>
                          </div>
                          <div>
                            <div className="text-[10px] text-muted-foreground">0.25× Kelly Cap</div>
                            <div className="font-bold text-amber-300">{st.kelly_meta.quarter_kelly_cap_pct}%</div>
                          </div>
                        </div>
                      ) : st.pairs_preview && st.pairs_preview.length > 0 ? (
                        <div className="pt-1 border-t border-border/50 text-[11px] text-violet-300">
                          {st.pairs_preview.length} live NSE sector pairs · click card to inspect z-scores
                        </div>
                      ) : (
                        <div className="pt-1 border-t border-border/50 text-[11px] text-muted-foreground">
                          Research only (short leg requires F&amp;O/MIS).
                        </div>
                      )}
                    </CardContent>
                  </Card>
                );
              })}
            </div>
          </section>

          {/* Selected Strategy Historical Drivers Drawer */}
          {selectedStrat && selectedStrat.attribution && (
            <Card className="border-emerald-500/35 bg-card/90">
              <CardHeader className="pb-2 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <CardTitle className="text-base flex items-center gap-2">
                      <TrendingUp className="h-4 w-4 text-emerald-400" />
                      Historical Symbols That Generated {selectedStrat.name} ({selectedStrat.net_cagr_pct.toFixed(1)}% CAGR)
                    </CardTitle>
                    <p className="text-[11px] text-muted-foreground mt-0.5">
                      {selectedStrat.attribution.unique_symbols} unique NSE stocks across{" "}
                      {selectedStrat.attribution.total_legs} historical rebalance legs ·{" "}
                      <span className="text-amber-300">
                        Backtest uses current surviving sector CSVs (expect lower live CAGR; always check{" "}
                        <Link href="/quant-desk" className="underline hover:text-amber-200">
                          Quant Desk OOS / DSR
                        </Link>
                        ).
                      </span>
                    </p>
                  </div>
                  <div className="flex items-center gap-1.5">
                    {(
                      [
                        ["ledger", "Every Trade (₹ Fixed)"],
                        ["symbols", "Top Symbols"],
                        ["trades", "Best / Worst"],
                        ["rebal", "Rebalance Log"],
                      ] as const
                    ).map(([k, lbl]) => (
                      <Button
                        key={k}
                        size="sm"
                        variant={attrTab === k ? "default" : "outline"}
                        onClick={() => setAttrTab(k)}
                        className="h-7 text-xs"
                      >
                        {lbl}
                      </Button>
                    ))}
                  </div>
                </div>
              </CardHeader>
              <CardContent className="pt-0">
                {attrTab === "ledger" && (
                  <div className="space-y-3">
                    {/* Controls: Fixed ₹ Slot + Search + Status + CSV */}
                    <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border/50 bg-muted/20 p-2.5">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="text-[11px] font-medium text-muted-foreground mr-1">Static ₹ per Buy:</span>
                        {[20000, 30000, 50000, 100000].map((amt) => (
                          <Button
                            key={amt}
                            size="sm"
                            variant={slotInr === amt ? "default" : "outline"}
                            className={`h-7 px-2.5 text-[11px] font-mono ${slotInr === amt ? "bg-emerald-600 text-white hover:bg-emerald-500" : ""}`}
                            onClick={() => setSlotInr(amt)}
                          >
                            ₹{amt >= 100000 ? "1L" : `${amt / 1000}K`}
                          </Button>
                        ))}
                      </div>
                      <div className="flex flex-wrap items-center gap-1.5">
                        <input
                          value={ledgerQuery}
                          onChange={(e) => {
                            setLedgerQuery(e.target.value);
                            setLedgerPage(1);
                          }}
                          spellCheck={false}
                          autoComplete="off"
                          placeholder="Filter symbol…"
                          className="h-7 w-32 rounded-[4px] border border-border bg-background px-2 text-xs focus-visible:outline-2 focus-visible:outline-ring"
                        />
                        {(["ALL", "WIN", "LOSS", "OPEN"] as const).map((f) => (
                          <Button
                            key={f}
                            size="sm"
                            variant={ledgerFilter === f ? "default" : "outline"}
                            className="h-7 px-2 text-[10px]"
                            onClick={() => {
                              setLedgerFilter(f);
                              setLedgerPage(1);
                            }}
                          >
                            {f}
                          </Button>
                        ))}
                        <Button size="sm" variant="outline" className="h-7 px-2 text-[10px]" onClick={exportLedgerCsv}>
                          <Download className="h-3 w-3 mr-1" /> CSV
                        </Button>
                      </div>
                    </div>

                    {ledgerLoading && (
                      <div className="flex items-center justify-center py-8 text-xs text-muted-foreground gap-2">
                        <Loader2 className="h-4 w-4 animate-spin text-emerald-400" />
                        Replaying every trade at OPEN(t+1) with ₹{slotInr.toLocaleString("en-IN")} static slot…
                      </div>
                    )}

                    {!ledgerLoading && ledger?.ok && (
                      <>
                        {/* Exact ₹ Summary Strip */}
                        <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-7 gap-2 text-center font-mono">
                          <div className="rounded border border-border/60 bg-background/60 p-2">
                            <div className="text-[9px] uppercase text-muted-foreground font-sans">Trades</div>
                            <div className="text-sm font-bold">{ledger.summary.total_trades}</div>
                            <div className="text-[9px] text-muted-foreground">{ledger.summary.wins}W / {ledger.summary.losses}L</div>
                          </div>
                          <div className="rounded border border-border/60 bg-background/60 p-2">
                            <div className="text-[9px] uppercase text-muted-foreground font-sans">Win Rate</div>
                            <div className="text-sm font-bold">{ledger.summary.win_rate_pct}%</div>
                            <div className="text-[9px] text-muted-foreground">{ledger.summary.open_trades} open</div>
                          </div>
                          <div className="rounded border border-emerald-500/30 bg-emerald-950/20 p-2">
                            <div className="text-[9px] uppercase text-emerald-400 font-sans">Total Profit</div>
                            <div className="text-sm font-bold text-emerald-300">+₹{Math.round(ledger.summary.total_profit_inr).toLocaleString("en-IN")}</div>
                          </div>
                          <div className="rounded border border-rose-500/30 bg-rose-950/20 p-2">
                            <div className="text-[9px] uppercase text-rose-400 font-sans">Total Loss</div>
                            <div className="text-sm font-bold text-rose-300">−₹{Math.round(ledger.summary.total_loss_inr).toLocaleString("en-IN")}</div>
                          </div>
                          <div className="rounded border border-amber-500/30 bg-amber-950/15 p-2">
                            <div className="text-[9px] uppercase text-amber-300 font-sans">NSE Costs</div>
                            <div className="text-sm font-bold text-amber-300">₹{Math.round(ledger.summary.total_cost_inr).toLocaleString("en-IN")}</div>
                          </div>
                          <div className={`rounded border p-2 ${ledger.summary.net_pnl_inr >= 0 ? "border-emerald-500/40 bg-emerald-950/30" : "border-rose-500/40 bg-rose-950/30"}`}>
                            <div className="text-[9px] uppercase text-muted-foreground font-sans">Net P&amp;L</div>
                            <div className={`text-sm font-bold ${ledger.summary.net_pnl_inr >= 0 ? "text-emerald-300" : "text-rose-300"}`}>
                              {ledger.summary.net_pnl_inr >= 0 ? "+" : "−"}₹{Math.abs(Math.round(ledger.summary.net_pnl_inr)).toLocaleString("en-IN")}
                            </div>
                          </div>
                          <div className="rounded border border-sky-500/30 bg-sky-950/20 p-2">
                            <div className="text-[9px] uppercase text-sky-300 font-sans">Peak Capital</div>
                            <div className="text-sm font-bold text-sky-200">₹{Math.round(ledger.summary.peak_capital_inr).toLocaleString("en-IN")}</div>
                            <div className="text-[9px] text-sky-400">ROI {ledger.summary.simple_roi_pct >= 0 ? "+" : ""}{ledger.summary.simple_roi_pct}%</div>
                          </div>
                        </div>
                        <p className="text-[10px] text-muted-foreground">
                          Non-forward-looking execution: <span className="text-foreground">{ledger.execution_model}</span> · Static ₹{slotInr.toLocaleString("en-IN")} per buy (no compounding).
                        </p>

                        {/* Every-Trade Table */}
                        <div className="overflow-x-auto border border-border/50 rounded-lg">
                          <table className="w-full text-[11px]">
                            <thead className="bg-muted/40 text-muted-foreground uppercase text-[10px]">
                              <tr>
                                <th className="px-2 py-2 text-left">#</th>
                                <th className="px-2 py-2 text-left">Symbol</th>
                                <th className="px-2 py-2 text-left">Buy Date</th>
                                <th className="px-2 py-2 text-right">Buy Rate</th>
                                <th className="px-2 py-2 text-left">Sell Date</th>
                                <th className="px-2 py-2 text-right">Sell Rate</th>
                                <th className="px-2 py-2 text-right">Qty</th>
                                <th className="px-2 py-2 text-right">Invested ₹</th>
                                <th className="px-2 py-2 text-right">Cost ₹</th>
                                <th className="px-2 py-2 text-right">Net P&amp;L ₹</th>
                                <th className="px-2 py-2 text-right">Net %</th>
                                <th className="px-2 py-2 text-center">Status</th>
                              </tr>
                            </thead>
                            <tbody className="divide-y divide-border/40 font-mono">
                              {filteredLedger
                                .slice((ledgerPage - 1) * 50, ledgerPage * 50)
                                .map((tr) => (
                                  <tr key={tr.id} className="hover:bg-muted/20">
                                    <td className="px-2 py-1.5 text-muted-foreground">{tr.id}</td>
                                    <td className="px-2 py-1.5 font-sans font-bold">
                                      <Link href={`/footprint?symbol=${tr.symbol}`} className="hover:text-emerald-400">
                                        {tr.symbol}
                                      </Link>
                                    </td>
                                    <td className="px-2 py-1.5 text-muted-foreground">{tr.buy_date}</td>
                                    <td className="px-2 py-1.5 text-right">₹{tr.buy_price.toFixed(2)}</td>
                                    <td className="px-2 py-1.5 text-muted-foreground">{tr.sell_date}</td>
                                    <td className="px-2 py-1.5 text-right">₹{tr.sell_price.toFixed(2)}</td>
                                    <td className="px-2 py-1.5 text-right">{tr.qty}</td>
                                    <td className="px-2 py-1.5 text-right">₹{Math.round(tr.invested_inr).toLocaleString("en-IN")}</td>
                                    <td className="px-2 py-1.5 text-right text-amber-300">₹{tr.cost_inr.toFixed(0)}</td>
                                    <td className={`px-2 py-1.5 text-right font-bold ${tr.net_pnl_inr >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                                      {tr.net_pnl_inr >= 0 ? "+" : "−"}₹{Math.abs(Math.round(tr.net_pnl_inr)).toLocaleString("en-IN")}
                                    </td>
                                    <td className={`px-2 py-1.5 text-right ${tr.net_pnl_pct >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                                      {tr.net_pnl_pct >= 0 ? "+" : ""}{tr.net_pnl_pct.toFixed(2)}%
                                    </td>
                                    <td className="px-2 py-1.5 text-center font-sans">
                                      <Badge variant="outline" className={`text-[9px] ${tr.status === "OPEN" ? "text-sky-300 border-sky-500/40" : "text-muted-foreground"}`}>
                                        {tr.status}
                                      </Badge>
                                    </td>
                                  </tr>
                                ))}
                            </tbody>
                          </table>
                        </div>
                        {/* Pagination */}
                        <div className="flex items-center justify-between text-[11px] text-muted-foreground">
                          <span>
                            Showing {filteredLedger.length === 0 ? 0 : (ledgerPage - 1) * 50 + 1}–
                            {Math.min(ledgerPage * 50, filteredLedger.length)} of {filteredLedger.length} trades
                          </span>
                          <div className="flex items-center gap-1.5">
                            <Button
                              size="sm"
                              variant="outline"
                              className="h-7 px-2 text-[11px]"
                              disabled={ledgerPage <= 1}
                              onClick={() => setLedgerPage((p) => Math.max(1, p - 1))}
                            >
                              Prev
                            </Button>
                            <span className="font-mono px-1">
                              {ledgerPage} / {Math.max(1, Math.ceil(filteredLedger.length / 50))}
                            </span>
                            <Button
                              size="sm"
                              variant="outline"
                              className="h-7 px-2 text-[11px]"
                              disabled={ledgerPage >= Math.ceil(filteredLedger.length / 50)}
                              onClick={() => setLedgerPage((p) => p + 1)}
                            >
                              Next
                            </Button>
                          </div>
                        </div>
                      </>
                    )}
                  </div>
                )}

                {attrTab === "symbols" && (
                  <div className="overflow-x-auto">
                    <table className="w-full text-xs">
                      <thead className="bg-muted/40 text-muted-foreground uppercase text-[10px]">
                        <tr>
                          <th className="px-3 py-2 text-left">Symbol</th>
                          <th className="px-3 py-2 text-right">Periods Held</th>
                          <th className="px-3 py-2 text-right">Avg Period Ret</th>
                          <th className="px-3 py-2 text-right">Win Rate</th>
                          <th className="px-3 py-2 text-right">Total Port. Contrib.</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-border/40">
                        {selectedStrat.attribution.top_symbols.map((row) => (
                          <tr key={row.symbol} className="hover:bg-muted/20">
                            <td className="px-3 py-2 font-bold">
                              <Link href={`/footprint?symbol=${row.symbol}`} className="hover:text-emerald-400">
                                {row.symbol}
                              </Link>
                            </td>
                            <td className="px-3 py-2 text-right font-mono">{row.periods}</td>
                            <td className={`px-3 py-2 text-right font-mono ${row.avg_ret_pct >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                              {row.avg_ret_pct >= 0 ? "+" : ""}{row.avg_ret_pct.toFixed(1)}%
                            </td>
                            <td className="px-3 py-2 text-right font-mono">{row.win_rate_pct.toFixed(0)}%</td>
                            <td className="px-3 py-2 text-right font-mono font-bold text-emerald-300">
                              +{row.total_contrib_pct.toFixed(2)}%
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}

                {attrTab === "trades" && (
                  <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                    <div>
                      <div className="text-[11px] font-semibold text-emerald-400 uppercase mb-1.5">Top Winning Legs</div>
                      <div className="overflow-x-auto border border-border/50 rounded-lg">
                        <table className="w-full text-[11px]">
                          <thead className="bg-muted/40 text-muted-foreground">
                            <tr>
                              <th className="px-2 py-1.5 text-left">Symbol</th>
                              <th className="px-2 py-1.5 text-left">Period</th>
                              <th className="px-2 py-1.5 text-right">Entry→Exit</th>
                              <th className="px-2 py-1.5 text-right">Ret %</th>
                              <th className="px-2 py-1.5 text-right">Contrib</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-border/40 font-mono">
                            {selectedStrat.attribution.top_trades.map((tr, i) => (
                              <tr key={`${tr.symbol}-${tr.entry_date}-${i}`}>
                                <td className="px-2 py-1.5 font-bold font-sans">{tr.symbol}</td>
                                <td className="px-2 py-1.5 text-muted-foreground">{tr.entry_date.slice(2)}→{tr.exit_date.slice(2)}</td>
                                <td className="px-2 py-1.5 text-right">₹{tr.entry_price}→{tr.exit_price}</td>
                                <td className="px-2 py-1.5 text-right text-emerald-400">+{tr.hold_ret_pct}%</td>
                                <td className="px-2 py-1.5 text-right text-emerald-300">+{tr.contrib_pct}%</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </div>
                    <div>
                      <div className="text-[11px] font-semibold text-rose-400 uppercase mb-1.5">Worst Losing Legs</div>
                      <div className="overflow-x-auto border border-border/50 rounded-lg">
                        <table className="w-full text-[11px]">
                          <thead className="bg-muted/40 text-muted-foreground">
                            <tr>
                              <th className="px-2 py-1.5 text-left">Symbol</th>
                              <th className="px-2 py-1.5 text-left">Period</th>
                              <th className="px-2 py-1.5 text-right">Entry→Exit</th>
                              <th className="px-2 py-1.5 text-right">Ret %</th>
                              <th className="px-2 py-1.5 text-right">Contrib</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-border/40 font-mono">
                            {selectedStrat.attribution.worst_trades.map((tr, i) => (
                              <tr key={`${tr.symbol}-${tr.entry_date}-${i}`}>
                                <td className="px-2 py-1.5 font-bold font-sans">{tr.symbol}</td>
                                <td className="px-2 py-1.5 text-muted-foreground">{tr.entry_date.slice(2)}→{tr.exit_date.slice(2)}</td>
                                <td className="px-2 py-1.5 text-right">₹{tr.entry_price}→{tr.exit_price}</td>
                                <td className="px-2 py-1.5 text-right text-rose-400">{tr.hold_ret_pct}%</td>
                                <td className="px-2 py-1.5 text-right text-rose-300">{tr.contrib_pct}%</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  </div>
                )}

                {attrTab === "rebal" && (
                  <div className="overflow-x-auto">
                    <table className="w-full text-xs">
                      <thead className="bg-muted/40 text-muted-foreground uppercase text-[10px]">
                        <tr>
                          <th className="px-3 py-2 text-left">Period</th>
                          <th className="px-3 py-2 text-right">Return</th>
                          <th className="px-3 py-2 text-left">Top Held Symbols</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-border/40">
                        {selectedStrat.attribution.rebalance_log.map((rb) => (
                          <tr key={rb.entry_date}>
                            <td className="px-3 py-2 font-mono whitespace-nowrap">
                              {rb.entry_date} → {rb.exit_date}
                            </td>
                            <td className={`px-3 py-2 text-right font-mono font-bold ${rb.period_ret_pct >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                              {rb.period_ret_pct >= 0 ? "+" : ""}{rb.period_ret_pct.toFixed(2)}%
                            </td>
                            <td className="px-3 py-2 text-[11px] text-muted-foreground">
                              {rb.symbols.join(", ")}
                              {rb.count > rb.symbols.length ? ` +${rb.count - rb.symbols.length} more` : ""}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </CardContent>
            </Card>
          )}

          {/* Thorp Kelly Table Drawer */}
          {selectedStrat && selectedStrat.kelly_meta?.table && selectedStrat.kelly_meta.table.length > 0 && (
            <Card className="border-amber-500/35 bg-amber-950/15">
              <CardHeader className="pb-2">
                <CardTitle className="text-sm">
                  Ed Thorp 0.25× Fractional Kelly Sizing Table (on ₹2,00,000 paper capital)
                </CardTitle>
              </CardHeader>
              <CardContent className="overflow-x-auto pt-0">
                <table className="w-full text-xs">
                  <thead className="bg-muted/40 text-muted-foreground uppercase text-[10px]">
                    <tr>
                      <th className="px-3 py-2 text-left">Strategy</th>
                      <th className="px-3 py-2 text-right">Win %</th>
                      <th className="px-3 py-2 text-right">Payoff</th>
                      <th className="px-3 py-2 text-right">Full Kelly</th>
                      <th className="px-3 py-2 text-right">Safe 0.25× Cap</th>
                      <th className="px-3 py-2 text-right">Max ₹ / Trade</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border/40 font-mono">
                    {selectedStrat.kelly_meta.table.map((k) => (
                      <tr key={k.strategy_key}>
                        <td className="px-3 py-2 font-sans font-medium">{k.strategy_name}</td>
                        <td className="px-3 py-2 text-right">{k.win_rate_pct}%</td>
                        <td className="px-3 py-2 text-right">{k.payoff_ratio}×</td>
                        <td className="px-3 py-2 text-right text-muted-foreground">{k.full_kelly_pct}%</td>
                        <td className="px-3 py-2 text-right text-amber-300 font-bold">{k.quarter_kelly_pct}%</td>
                        <td className="px-3 py-2 text-right font-bold">₹{k.slot_inr_on_2l.toLocaleString("en-IN")}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </CardContent>
            </Card>
          )}

          {/* Gatev Pairs Drawer */}
          {selectedStrat && selectedStrat.pairs_preview && selectedStrat.pairs_preview.length > 0 && (
            <Card className="border-violet-500/35 bg-violet-950/15">
              <CardHeader className="pb-2">
                <CardTitle className="text-sm">
                  Gatev Cointegrated NSE Pairs (Research Only — Short Leg Needs F&amp;O/MIS)
                </CardTitle>
              </CardHeader>
              <CardContent className="overflow-x-auto pt-0">
                <table className="w-full text-xs">
                  <thead className="bg-muted/40 text-muted-foreground uppercase text-[10px]">
                    <tr>
                      <th className="px-3 py-2 text-left">Pair</th>
                      <th className="px-3 py-2 text-left">Sector</th>
                      <th className="px-3 py-2 text-right">Z-Score</th>
                      <th className="px-3 py-2 text-right">Corr</th>
                      <th className="px-3 py-2 text-right">Half-Life (d)</th>
                      <th className="px-3 py-2 text-left">Status</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border/40 font-mono">
                    {selectedStrat.pairs_preview.map((p) => (
                      <tr key={p.pair}>
                        <td className="px-3 py-2 font-sans font-bold">{p.pair}</td>
                        <td className="px-3 py-2 font-sans text-muted-foreground">{p.sector}</td>
                        <td className="px-3 py-2 text-right">{p.z_score}</td>
                        <td className="px-3 py-2 text-right">{p.corr}</td>
                        <td className="px-3 py-2 text-right">{p.half_life}</td>
                        <td className="px-3 py-2 font-sans">{p.signal}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </CardContent>
            </Card>
          )}

          {/* Selected Strategy Detail Drawer */}
          {selectedStrat && selectedStrat.weights && selectedStrat.weights.length > 0 && (
            <Card className="border-emerald-500/30 bg-emerald-950/15">
              <CardHeader className="pb-2">
                <CardTitle className="text-sm flex items-center gap-2">
                  <TrendingUp className="h-4 w-4 text-emerald-400" />
                  Bridgewater All Weather — Current Inverse-Vol NSE ETF Weights
                </CardTitle>
              </CardHeader>
              <CardContent className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-5 gap-3">
                {selectedStrat.weights.map((w) => (
                  <div key={w.symbol} className="rounded-lg border border-border/60 bg-background/60 p-3">
                    <div className="font-bold text-sm">{w.symbol}</div>
                    <div className="text-xl font-bold text-emerald-400">{w.weight_pct}%</div>
                    <div className="text-[11px] text-muted-foreground">₹{w.price} · Vol {w.ann_vol_pct}%</div>
                  </div>
                ))}
              </CardContent>
            </Card>
          )}

          {/* Consolidated Strategy-Tagged Live Signal Board */}
          <section className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <FlaskConical className="h-4 w-4 text-emerald-400" />
                <h2 className="text-sm font-semibold uppercase tracking-wider text-muted-foreground">
                  Live Strategy-Tagged Signals (1-Click ₹20,000 Paper CNC Order)
                </h2>
              </div>
              <div className="flex items-center gap-1.5">
                {(["ALL", "STRONG BUY", "BUY"] as const).map((f) => (
                  <Button
                    key={f}
                    size="sm"
                    variant={sigFilter === f ? "default" : "outline"}
                    onClick={() => setSigFilter(f)}
                    className="h-7 text-xs"
                  >
                    {f === "ALL" ? `All (${data.signals.length})` : f}
                  </Button>
                ))}
              </div>
            </div>

            <Card className="border-border/60 overflow-hidden">
              <div className="overflow-x-auto">
                <table className="w-full text-xs">
                  <thead className="bg-muted/40 text-muted-foreground uppercase text-[10px] tracking-wider">
                    <tr>
                      <th className="px-3 py-2.5 text-left">Symbol</th>
                      <th className="px-3 py-2.5 text-left">Signal</th>
                      <th className="px-3 py-2.5 text-left">Strategy &amp; Firm</th>
                      <th className="px-3 py-2.5 text-right">Price</th>
                      <th className="px-3 py-2.5 text-right">SL / Target</th>
                      <th className="px-3 py-2.5 text-right">Score</th>
                      <th className="px-3 py-2.5 text-right">5D</th>
                      <th className="px-3 py-2.5 text-left">Why Triggered</th>
                      <th className="px-3 py-2.5 text-right">Paper</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border/40">
                    {filteredSignals.map((sig) => {
                      const rk = `${sig.strategy_key}:${sig.symbol}`;
                      const canBuy = sig.signal === "STRONG BUY" || sig.signal === "BUY";
                      return (
                        <tr key={rk} className="hover:bg-muted/20">
                          <td className="px-3 py-2.5">
                            <Link href={`/footprint?symbol=${sig.symbol}`} className="font-bold text-foreground hover:text-emerald-400">
                              {sig.symbol}
                            </Link>
                            <div className="text-[10px] text-muted-foreground">{sig.sector || "NSE"}</div>
                          </td>
                          <td className="px-3 py-2.5">
                            <SignalPill signal={sig.signal} />
                          </td>
                          <td className="px-3 py-2.5">
                            <div className="font-medium text-foreground">{sig.strategy_name}</div>
                            <Badge variant="outline" className="text-[9px] mt-0.5">{sig.firm}</Badge>
                          </td>
                          <td className="px-3 py-2.5 text-right font-mono">₹{sig.price.toFixed(2)}</td>
                          <td className="px-3 py-2.5 text-right font-mono text-[11px]">
                            <span className="text-rose-400">₹{sig.stop_loss}</span>
                            <span className="text-muted-foreground"> / </span>
                            <span className="text-emerald-400">₹{sig.target_1}</span>
                          </td>
                          <td className="px-3 py-2.5 text-right font-mono font-semibold">{sig.score}/100</td>
                          <td className={`px-3 py-2.5 text-right font-mono ${sig.ret_5d_pct >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                            {sig.ret_5d_pct >= 0 ? "+" : ""}{sig.ret_5d_pct.toFixed(1)}%
                          </td>
                          <td className="px-3 py-2.5 text-[11px] text-muted-foreground max-w-xs">{sig.reason}</td>
                          <td className="px-3 py-2.5 text-right">
                            {canBuy ? (
                              <Button
                                size="sm"
                                className="h-7 px-2.5 text-[11px] bg-emerald-600 hover:bg-emerald-500 text-white"
                                disabled={buyingKey === rk}
                                onClick={() => handlePaperBuy(sig)}
                              >
                                {buyingKey === rk ? <Loader2 className="h-3 w-3 animate-spin" /> : "Paper Buy"}
                              </Button>
                            ) : (
                              <span className="text-[10px] text-muted-foreground">CNC only</span>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </Card>
          </section>
        </>
      )}
    </div>
  );
}
